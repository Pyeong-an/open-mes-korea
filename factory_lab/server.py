"""Local digital twin. Run with Python 3.10+; no external packages needed."""

import argparse
import base64
import csv
import io
import json
import os
import subprocess
import threading
import time
import uuid
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from engine import Factory, METRICS, STATIONS
from orders import Order, OrderGateway, ReceiptError
from studio import Studio
from telemetry import MesClient, Sender
from vision import inspect_piece

STATIC = Path(__file__).with_name("static")
FILES = {"/": ("index.html", "text/html"), "/styles.css": ("styles.css", "text/css"),
         "/studio": ("studio.html", "text/html"), "/studio.js": ("studio.js", "text/javascript"),
         "/studio.css": ("studio.css", "text/css"), "/floor.js": ("floor.js", "text/javascript"),
         "/order.js": ("order.js", "text/javascript"), "/order.css": ("order.css", "text/css"),
         "/scene.js": ("scene.js", "text/javascript"), "/app.js": ("app.js", "text/javascript")}
SAMPLES = (*METRICS, "score")
STATES = {"normal": "정상 범위 복귀", "warning": "이상 징후 감지", "critical": "위험 기준 도달"}


class Lab:
    """One shared line per process. Clock advances only while a viewer is active."""

    def __init__(self, sender=None, seed=42, gateway=None):
        self.sender = sender
        self.seed = seed
        self.gateway = gateway
        self.studio = Studio(gateway)
        self.lock = threading.Lock()
        self.reset()

    def reset(self, order=None):
        self.engine = Factory(self.seed)
        self.order = order
        self.run_id = order.run_id if order else uuid.uuid4().hex
        self.history = deque(maxlen=600)
        self.events = deque(maxlen=50)
        self.trials = {}
        self.paused = False
        self.speed = 16 if order else 1
        self.frame = None
        if self.sender:
            self.sender.start_run(self.run_id)
        self.step()
        if order:
            self.sync_order()
        else:
            self.log("가상 라인 가동", "system")
        self.last_view = time.monotonic()
        self.next_step = self.last_view + 1 / self.speed

    def sync_order(self):
        order = self.order
        order.sync()
        self.paused = order.phase != "running"
        if order.error:
            self.log("MES 확인 대기 · 재시도 필요", "warning")
        elif order.phase == "running":
            self.log("작업지시 시작 · 양품 100개", "system")
            if self.sender:
                self.sender.submit(self.frame)
        else:
            self.log("MES 실적 확인 완료" if order.receipt else "모의 작업 완료", "normal")

    def log(self, message, kind, station=None):
        self.events.appendleft(dict(tick=self.frame["tick"], kind=kind,
                                    station=station, message=message))

    def step(self):
        prev = self.frame
        if prev and self.order and self.order.phase != "running":
            return
        self.frame = self.engine.step()
        if prev:
            for old, new in zip(prev["stations"], self.frame["stations"]):
                trial = self.trials.get(new["id"])
                if trial and new["fault"]:
                    delay = self.frame["tick"] - trial["onset"]
                    if new["status"] != "normal" and trial["detected"] is None:
                        trial["detected"] = delay
                    if new["status"] == "critical" and trial["critical"] is None:
                        trial["critical"] = delay
                if old["status"] != new["status"]:
                    self.log(STATES[new["status"]], new["status"], new["id"])
                if old["running"] != new["running"]:
                    self.log("공정 재개" if new["running"] else "공정 대기", "system", new["id"])
        self.history.append(self.frame)
        if self.sender and (not self.order or prev):
            self.sender.submit(self.frame)
        if self.order and prev and self.frame["produced"] > prev["produced"]:
            piece = inspect_piece(self.frame["produced"])
            self.order.record(piece, self.frame["tick"])
            if piece["rejected"]:
                self.log(f'#{piece["index"]:03} 균열 · 분리 완료', "critical")
            if piece["index"] == self.order.target and self.order.rejected:
                self.log(f"양품 {self.order.good}개 · {self.order.rejected}개 추가 생산", "warning")
            if self.order.phase == "closing":
                self.log("양품 목표 달성", "normal")
                self.sync_order()

    def clock(self, stop):
        while not stop.wait(0.015):
            with self.lock:
                now = time.monotonic()
                if not self.paused and now - self.last_view < 30 and now >= self.next_step:
                    self.step()
                    self.next_step += 1 / self.speed
                    if self.next_step <= now:
                        # Resume after an idle viewer without replaying missed time.
                        self.next_step = now + 1 / self.speed

    def control(self, command):
        action = command.get("action")
        station = command.get("station")
        if action in ("start_order", "retry_order") and command.get("run_id") != self.run_id:
            raise ValueError("stale browser")
        if action in ("start_order", "reset") and self.order and self.order.phase != "completed":
            raise ValueError("active order")
        if action == "start_order":
            self.reset(Order(uuid.uuid4().hex, self.gateway))
        elif action == "reset":
            self.reset()
        elif action == "retry_order" and self.order and self.order.error:
            self.sync_order()
        elif self.order and self.order.phase != "running":
            raise ValueError("line locked")
        elif action == "pause" and type(command.get("value")) is bool:
            self.paused = command["value"]
        elif action == "speed" and type(command.get("value")) is int and command["value"] in (1, 2, 4, 16):
            self.speed = command["value"]
        elif action in ("inject", "repair") and isinstance(station, str) and station in STATIONS:
            fault = next(s["fault"] for s in self.frame["stations"] if s["id"] == station)
            if fault == (action == "inject"):
                return
            if action == "inject":
                self.engine.inject(station)
                self.trials[station] = dict(onset=self.frame["tick"], detected=None,
                                            critical=None, repaired=None)
                self.log("베어링 마모 시작", "fault", station)
            else:
                self.engine.repair(station)
                self.trials[station]["repaired"] = self.frame["tick"]
                self.log("가상 정비 완료", "repair", station)
            self.step()
        else:
            raise ValueError("invalid control")
        self.next_step = time.monotonic() + 1 / self.speed

    def snapshot(self):
        self.last_view = time.monotonic()
        history = list(self.history)[-120:]
        series = {sid: [[frame["stations"][i][k] for k in SAMPLES] for frame in history]
                  for i, sid in enumerate(STATIONS)}
        return dict(**self.frame, run_id=self.run_id, paused=self.paused, speed=self.speed,
                    order=self.order.snapshot() if self.order else None,
                    series=series, keys=SAMPLES, events=list(self.events),
                    trials={sid: trial.copy() for sid, trial in self.trials.items()},
                    mes=self.sender.status() if self.sender else {"enabled": False})

    def inspection_csv(self):
        stream = io.StringIO(newline="")
        writer = csv.writer(stream)
        writer.writerow(["run_id", "work_order_no", "index", "tick", "decision", "score", "reason"])
        receipt = self.order.receipt or {}
        for piece in self.order.pieces:
            writer.writerow([self.run_id, receipt.get("work_order_no", ""), piece["index"],
                             piece["tick"], "NG" if piece["rejected"] else "OK",
                             piece["score"], piece["reason"]])
        return stream.getvalue().encode("utf-8-sig")

    def export(self):
        stream = io.StringIO(newline="")
        writer = csv.writer(stream)
        writer.writerow(["run_id", "tick", "produced", "equipment_id", *SAMPLES,
                         "status", "injected_fault", "running", "eta_seconds"])
        for frame in self.history:
            for s in frame["stations"]:
                writer.writerow([self.run_id, frame["tick"], frame["produced"], s["id"],
                                 *[s[k] for k in SAMPLES], s["status"], s["fault"],
                                 s["running"], s["eta"]])
        return stream.getvalue().encode("utf-8-sig")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def local(self):
        hosts = {f"{host}:{self.server.server_port}" for host in ("127.0.0.1", "localhost")}
        host = self.headers.get("Host")
        if host not in hosts or self.headers.get("Origin") not in (None, "http://" + host):
            self.send_error(403)
            return False
        return True

    def reply(self, content, mime="application/json", filename="factory-lab.csv", status=200):
        if mime == "application/json":
            content = json.dumps(content, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime if mime.startswith("image/") else mime + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        self.send_header("Content-Length", str(len(content)))
        if mime == "text/csv":
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        try:
            self.wfile.write(content)
        except ConnectionError:
            pass

    def do_GET(self):
        if not self.local():
            return
        path = urlsplit(self.path).path
        if path in FILES:
            filename, mime = FILES[path]
            self.reply((STATIC / filename).read_bytes(), mime)
        elif path == "/api/studio":
            self.reply(self.server.lab.studio.load())
        elif path == "/api/industrial":
            data = STATIC.parent / "industrial" / "results.json"
            self.reply(json.loads(data.read_text(encoding="utf-8")) if data.is_file() else {})
        elif path in ("/api/state", "/data.csv"):
            lab = self.server.lab
            with lab.lock:
                result = lab.export() if path == "/data.csv" else lab.snapshot()
            self.reply(result, "text/csv" if path == "/data.csv" else "application/json")
        elif path.startswith("/inspection/"):
            lab = self.server.lab
            with lab.lock:
                prefix = "/inspection/" + lab.run_id + "/"
                if not lab.order or not path.startswith(prefix):
                    return self.send_error(404)
                name = path[len(prefix):]
                if name == "results.csv":
                    result = lab.inspection_csv()
                elif (name.endswith(".png") and name[:-4].isascii() and name[:-4].isdigit()
                      and len(name) <= 8 and 1 <= int(name[:-4]) <= len(lab.order.pieces)):
                    piece = lab.order.pieces[int(name[:-4]) - 1]
                    result = base64.b64decode(piece["image"].split(",", 1)[1])
                else:
                    return self.send_error(404)
            if name == "results.csv":
                self.reply(result, "text/csv", "inspection.csv")
            else:
                self.reply(result, "image/png")
        else:
            self.send_error(404)

    def do_POST(self):
        if not self.local():
            return
        if self.path not in ("/api/control", "/api/studio") or self.headers.get_content_type() != "application/json":
            return self.send_error(400)
        studio = self.path == "/api/studio"
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if not 0 < n <= (32768 if studio else 512):
                raise ValueError()
            command = json.loads(self.rfile.read(n))
            if not isinstance(command, dict):
                raise ValueError()
            lab = self.server.lab
            if studio:
                return self.reply(lab.studio.control(command))
            with lab.lock:
                lab.control(command)
                result = lab.snapshot()
        except ReceiptError as error:
            return self.reply({"error": str(error)}, status=502)
        except (ValueError, RecursionError) as error:
            if studio:
                return self.reply({"error": str(error) or "요청 형식을 확인하세요."}, status=400)
            return self.send_error(400)
        self.reply(result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--mes", nargs="?", const="http://127.0.0.1:4100", help="Local EXT-1 URL")
    parser.add_argument("--start-mes", action="store_true", help="Build and start the isolated Docker lab")
    args = parser.parse_args()
    if args.start_mes:
        if args.mes:
            parser.error("choose --start-mes or --mes")
        compose = Path(__file__).resolve().parent / "mes" / "compose.yaml"
        subprocess.run(["docker", "compose", "-f", str(compose), "up", "-d", "--build", "--wait"],
                       check=True)
        args.mes = "http://127.0.0.1:4100"
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        sender = None
        if args.mes:
            token = os.environ.get("INGEST_DEVICE_TOKENS", "dev-device-token").split(",")[0]
            sender = Sender(MesClient(args.mes, token))
        server.lab = Lab(sender, args.seed, OrderGateway(sender.client) if sender else None)
        stop = threading.Event()
        clock = threading.Thread(target=server.lab.clock, args=(stop,), daemon=True)
        clock.start()
        print(f"Factory Lab http://127.0.0.1:{server.server_port}  run={server.lab.run_id}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
            clock.join()
            if sender:
                sender.close()


if __name__ == "__main__":
    main()
