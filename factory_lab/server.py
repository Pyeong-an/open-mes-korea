"""Local digital twin. Run with Python 3.10+; no external packages needed."""

import argparse
import csv
import gzip
import hashlib
import io
import json
import os
import struct
import subprocess
import threading
import time
import uuid
from collections import deque
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import islice
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from zipfile import ZipFile

from engine import Factory, METRICS, STATIONS
from orders import Order, OrderGateway, ReceiptError
from studio import Studio
from telemetry import MesClient, Sender
from vision import inspect_piece

STATIC = Path(__file__).with_name("static")
ARCHIVE = getattr(__loader__, "archive", None)
FILES = {"/": ("index.html", "text/html"), "/styles.css": ("styles.css", "text/css"),
         "/performance.js": ("performance.js", "text/javascript"),
         "/studio": ("studio.html", "text/html"), "/studio.js": ("studio.js", "text/javascript"),
         "/studio.css": ("studio.css", "text/css"), "/floor.js": ("floor.js", "text/javascript"),
         "/order.js": ("order.js", "text/javascript"), "/order.css": ("order.css", "text/css"),
         "/scene.js": ("scene.js", "text/javascript"), "/app.js": ("app.js", "text/javascript")}
SAMPLES = (*METRICS, "score")
STATES = {"normal": "정상 범위 복귀", "warning": "이상 징후 감지", "critical": "위험 기준 도달"}
STATUS_NAMES = tuple(STATES)
STATUS_CODE = {name: i for i, name in enumerate(STATUS_NAMES)}
# Keep only CSV fields for historical frames, using the original float precision.
ROW = struct.Struct(f"<{len(SAMPLES)}dB??i")


def resource(name):
    if ARCHIVE:
        with ZipFile(ARCHIVE) as package:
            return package.read(name)
    return (STATIC.parent / name).read_bytes()


@lru_cache(maxsize=len(FILES) * 2)
def asset(filename, compressed, modified):
    data = resource("static/" + filename)
    if compressed:
        data = gzip.compress(data, compresslevel=6, mtime=0)
    return data, '"' + hashlib.blake2s(data, digest_size=16).hexdigest() + '"'


def compact_plant(result):
    # Only the fresh snapshot rows are mutable here, never plant.config.
    config = result.pop("config")
    for key in ("materials", "stations"):
        for row, base in zip(result["plant"][key], config[key]):
            for name, value in base.items():
                if row.get(name) == value:
                    row.pop(name)
    result["compact"] = True


class Lab:
    """One shared line per process. Clock advances only while a viewer is active."""

    def __init__(self, sender=None, seed=42, gateway=None, studio=None):
        self.sender = sender
        self.seed = seed
        self.gateway = gateway
        self.studio = studio or Studio(gateway)
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.version = 0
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
        rows = b"".join(ROW.pack(*(s[k] for k in SAMPLES), STATUS_CODE[s["status"]],
                                 s["fault"], s["running"], -1 if s["eta"] is None else s["eta"])
                        for s in self.frame["stations"])
        self.history.append((self.frame["tick"], self.frame["produced"], rows))
        if self.sender and (not self.order or prev):
            self.sender.submit(self.frame)
        if self.order and prev and self.frame["produced"] > prev["produced"]:
            piece = inspect_piece(self.frame["produced"], binary=True)
            self.order.record(piece, self.frame["tick"])
            # Older synthetic OK images are exactly reproducible from their index.
            if len(self.order.pieces) > 3:
                previous = self.order.pieces[-4]
                if not previous["rejected"]:
                    previous.pop("image", None)
            if piece["rejected"]:
                self.log(f'#{piece["index"]:03} 균열 · 분리 완료', "critical")
            if piece["index"] == self.order.target and self.order.rejected:
                self.log(f"양품 {self.order.good}개 · {self.order.rejected}개 추가 생산", "warning")
            if self.order.phase == "closing":
                self.log("양품 목표 달성", "normal")
                self.sync_order()

    def clock(self, stop):
        while True:
            with self.lock:
                self.wake.clear()
                if stop.is_set():
                    return
                now = time.monotonic()
                if not self.paused and now - self.last_view < 30 and now >= self.next_step:
                    self.step()
                    self.next_step += 1 / self.speed
                    if self.next_step <= now:
                        # Resume after an idle viewer without replaying missed time.
                        self.next_step = now + 1 / self.speed
                active = not self.paused and now - self.last_view < 30
                delay = max(0, self.next_step - time.monotonic()) if active else None
            self.wake.wait(delay)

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
        self.version += 1
        self.wake.set()

    def view(self):
        now = time.monotonic()
        if now - self.last_view >= 30:
            self.next_step = now + 1 / self.speed
            self.wake.set()
        self.last_view = now

    def delivery(self):
        return self.sender.status() if self.sender else {"enabled": False}

    def revision(self, delivery):
        # Delivery receipts may change between simulation ticks.
        digest = hashlib.blake2s(repr(delivery).encode(), digest_size=12).hexdigest()
        return f'{self.run_id}-{self.frame["tick"]}-{self.version}-{digest}'

    def snapshot(self, after=None, delivery=None):
        self.view()
        tick = self.frame["tick"]
        delta = after is not None and 0 < after <= tick and tick - after < 120
        history = list(islice(reversed(self.history), tick - after if delta else 120))
        series = {sid: [] for sid in STATIONS}
        for _, _, rows in reversed(history):
            for sid, row in zip(STATIONS, ROW.iter_unpack(rows)):
                series[sid].append(list(row[:len(SAMPLES)]))
        result = dict(**self.frame, run_id=self.run_id, paused=self.paused, speed=self.speed,
                    order=self.order.snapshot() if self.order else None,
                    series=series, keys=SAMPLES, events=list(self.events),
                    trials={sid: trial.copy() for sid, trial in self.trials.items()},
                    mes=delivery if delivery is not None else self.delivery())
        if delta:
            result["series_from"] = after
        return result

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
        for tick, produced, rows in self.history:
            for sid, row in zip(STATIONS, ROW.iter_unpack(rows)):
                *values, status, fault, running, eta = row
                writer.writerow([self.run_id, tick, produced, sid, *values,
                                 STATUS_NAMES[status], fault, running, None if eta == -1 else eta])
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

    def accepts_gzip(self):
        for item in self.headers.get("Accept-Encoding", "").lower().split(","):
            name, _, params = item.strip().partition(";")
            if name.strip() == "gzip":
                try:
                    return not params or 0 < float(params.strip().removeprefix("q=")) <= 1
                except ValueError:
                    return False
        return False

    def reply(self, content, mime="application/json", filename="factory-lab.csv", status=200,
              *, revision=None, etag=None, compressed=False):
        if mime == "application/json":
            content = json.dumps(content, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
        if not etag and not mime.startswith("image/") and len(content) >= 1024 and self.accepts_gzip():
            content = gzip.compress(content, compresslevel=1)
            compressed = True
        if etag and self.headers.get("If-None-Match") == etag:
            status = 304
        self.send_response(status)
        self.send_header("Content-Type", mime if mime.startswith("image/") else mime + "; charset=utf-8")
        self.send_header("Cache-Control", "private, no-cache" if etag else "no-store")
        self.send_header("Vary", "Accept-Encoding")
        if etag:
            self.send_header("ETag", etag)
        if revision:
            self.send_header("X-Lab-Revision", revision)
        if compressed:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        if status not in (204, 304):
            self.send_header("Content-Length", str(len(content)))
        if mime == "text/csv":
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        try:
            if status not in (204, 304):
                self.wfile.write(content)
        except ConnectionError:
            pass

    def studio(self):
        return getattr(self.server, "studio", None) or self.server.lab.studio

    def state(self, query):
        lab = self.server.lab
        args = parse_qs(query)
        cursor = args.get("after", [""])[0]
        after = int(cursor) if len(cursor) <= 16 and cursor.isascii() and cursor.isdigit() else None
        with lab.lock:
            if args.get("run") != [lab.run_id]:
                after = None
            delivery = lab.delivery()
            revision = lab.revision(delivery)
            if after == lab.frame["tick"] and self.headers.get("X-Lab-Revision") == revision:
                lab.view()
                result = None
            else:
                result = lab.snapshot(after, delivery)
        if result is None:
            return self.reply(b"", "text/plain", status=204, revision=revision)
        self.reply(result, revision=revision)

    def do_GET(self):
        if not self.local():
            return
        url = urlsplit(self.path)
        path = url.path
        if path in FILES:
            filename, mime = FILES[path]
            compressed = self.accepts_gzip()
            stamp = None if ARCHIVE else (STATIC / filename).stat().st_mtime_ns
            data, etag = asset(filename, compressed, stamp)
            self.reply(data, mime, compressed=compressed, etag=etag)
        elif path == "/api/studio":
            self.reply(self.studio().load())
        elif path == "/api/industrial":
            try:
                data = json.loads(resource("industrial/results.json"))
            except (FileNotFoundError, KeyError):
                data = {}
            self.reply(data)
        elif path == "/api/state":
            self.state(url.query)
        elif path == "/data.csv":
            lab = self.server.lab
            with lab.lock:
                result = lab.export()
            self.reply(result, "text/csv")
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
                    result = piece.get("image")
                else:
                    return self.send_error(404)
            if name == "results.csv":
                self.reply(result, "text/csv", "inspection.csv")
            else:
                if result is None:
                    result = inspect_piece(piece["index"], binary=True)["image"]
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
            if studio:
                result = self.studio().control(command)
                if command["action"] == "advance" and command.get("compact") is True:
                    compact_plant(result)
                return self.reply(result)
            lab = self.server.lab
            with lab.lock:
                lab.control(command)
                result = lab.snapshot()
                revision = lab.revision(result["mes"])
        except ReceiptError as error:
            return self.reply({"error": str(error)}, status=502)
        except (ValueError, RecursionError) as error:
            if studio:
                return self.reply({"error": str(error) or "요청 형식을 확인하세요."}, status=400)
            return self.send_error(400)
        self.reply(result, revision=revision)


class FactoryServer(ThreadingHTTPServer):
    """Studio-only sessions never start the sensor model, clock or MES sender."""

    def __init__(self, port, seed, client):
        self.client = client
        self.seed = seed
        self.studio = Studio(OrderGateway(client) if client else None)
        self._lab = None
        self.stop = threading.Event()
        self.start_lock = threading.Lock()
        super().__init__(("127.0.0.1", port), Handler)

    @property
    def lab(self):
        with self.start_lock:
            if self._lab is None:
                if self.stop.is_set():
                    raise ConnectionAbortedError()
                sender = Sender(self.client) if self.client else None
                self._lab = Lab(sender, self.seed, self.studio.gateway, self.studio)
                self.clock = threading.Thread(target=self._lab.clock, args=(self.stop,), daemon=True)
                self.clock.start()
            return self._lab

    def server_close(self):
        super().server_close()
        with self.start_lock:
            self.stop.set()
            if self._lab:
                self._lab.wake.set()
                self.clock.join()
                if self._lab.sender:
                    self._lab.sender.close()
                self._lab = None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--mes", nargs="?", const="http://127.0.0.1:4100", help="Local EXT-1 URL")
    parser.add_argument("--start-mes", action="store_true", help="Build and start the isolated Docker lab")
    args = parser.parse_args()
    if args.start_mes:
        if ARCHIVE:
            parser.error("Use the source checkout for --start-mes or connect to a running lab with --mes.")
        if args.mes:
            parser.error("choose --start-mes or --mes")
        compose = Path(__file__).resolve().parent / "mes" / "compose.yaml"
        subprocess.run(["docker", "compose", "-f", str(compose), "up", "-d", "--build", "--wait"],
                       check=True)
        args.mes = "http://127.0.0.1:4100"
    client = None
    if args.mes:
        token = os.environ.get("INGEST_DEVICE_TOKENS", "dev-device-token").split(",")[0]
        client = MesClient(args.mes, token)
    with FactoryServer(args.port, args.seed, client) as server:
        print(f"Factory Lab http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
