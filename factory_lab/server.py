"""Local digital twin. Run with Python 3.10+; no external packages needed."""

import csv
import gzip
import hashlib
import io
import json
import os
import sqlite3
import struct
import sys
import threading
import time
import uuid
from array import array
from codecs import BOM_UTF8
from collections import deque
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
import zlib

from engine import Factory, METRICS, STATIONS
from journal import Journal, ReliableSender, encode, write_json_block
from orders import Order, OrderGateway, ReceiptError
from studio import Studio, twin
from telemetry import MesClient, Sender, wire_json

STATIC = Path(__file__).with_name("static")
ARCHIVE = getattr(__loader__, "archive", None)
FILES = {"/": ("index.html", "text/html"), "/styles.css": ("styles.css", "text/css"),
         "/performance.js": ("performance.js", "text/javascript"),
         "/studio": ("studio.html", "text/html"), "/studio.js": ("studio.js", "text/javascript"),
         "/studio.css": ("studio.css", "text/css"), "/floor.js": ("floor.js", "text/javascript"),
         "/study.js": ("study.js", "text/javascript"),
         "/order.js": ("order.js", "text/javascript"), "/order.css": ("order.css", "text/css"),
         "/scene.js": ("scene.js", "text/javascript"), "/app.js": ("app.js", "text/javascript")}
SAMPLES = (*METRICS, "score")
TWIN_FILES = {"/twin.css": ("twin.css", "text/css")}
for stem in ("twin", "twin-models", "twin-gl", "twin-studio", "twin-export"):
    TWIN_FILES[f"/{stem}.js"] = (f"{stem}.js", "text/javascript")
FILES["/maintenance"] = ("maintenance.html", "text/html")
for tool in ("planner", "replay", "ops", "maintenance"):
    for ext, content_type in (("js","text/javascript"), ("css","text/css")):
        asset_name = f"{tool}.{ext}"
        FILES["/" + asset_name] = (asset_name, content_type)

LIMITS = {"/api/studio": 65536, "/api/control": 512, "/api/plan": 65536, "/api/replay": 1048576}
LIMITS.update({"/api/maintenance": 2048, "/api/studio-care": 2048})
STATES = {"normal": "정상 범위 복귀", "warning": "이상 징후 감지", "critical": "위험 기준 도달"}
STATUS_NAMES = tuple(STATES)
STATUS_CODE = {name: i for i, name in enumerate(STATUS_NAMES)}
# Keep only CSV fields for historical frames, using the original float precision.
ROW = struct.Struct(f"<{len(SAMPLES)}dB??i")
_HEADER = struct.Struct("<qq")
_ROWS_SIZE = ROW.size * len(STATIONS)
_FRAME = struct.Struct(f"<qq{_ROWS_SIZE}s")
_EMPTY = bytes(_FRAME.size)


class History:
    """Grow to 600 samples, then overwrite the oldest slot in place.

    Keep the exact SQLite sample layout and double precision. All readers
    run under the line lock and only materialize the requested time window.
    """

    __slots__ = ("data", "cursor")
    maxlen = 600

    def __init__(self, saved=()):
        self.data = bytearray()
        self.cursor = 0
        for tick, produced, rows in saved:
            if len(rows) != _ROWS_SIZE:
                raise ValueError("저장된 센서 기록의 크기가 맞지 않습니다.")
            _FRAME.pack_into(self.data, self._slot(), tick, produced, rows)

    def _slot(self):
        offset = self.cursor
        if offset == len(self.data):
            self.data.extend(_EMPTY)
        self.cursor = (offset + _FRAME.size) % (_FRAME.size * self.maxlen)
        return offset

    def record(self, frame):
        offset = self._slot()
        _HEADER.pack_into(self.data, offset, frame["tick"], frame["produced"])
        offset += _HEADER.size
        for s in frame["stations"]:
            ROW.pack_into(self.data, offset, s["temp"], s["vibration"], s["noise"],
                          s["power"], s["score"], STATUS_CODE[s["status"]], s["fault"],
                          s["running"], -1 if s["eta"] is None else s["eta"])
            offset += ROW.size

    def latest(self):
        return _FRAME.unpack_from(self.data, self.cursor - _FRAME.size)

    def recent(self, count):
        start = self.cursor - min(count, len(self)) * _FRAME.size
        view = memoryview(self.data)
        if start < 0:
            yield from _FRAME.iter_unpack(view[start:])
            start = 0
        yield from _FRAME.iter_unpack(view[start:self.cursor])

    def __iter__(self):
        return self.recent(self.maxlen)

    def __len__(self):
        return len(self.data) // _FRAME.size

    def __eq__(self, other):
        if not isinstance(other, History):
            return NotImplemented
        return len(self) == len(other) and all(a == b for a, b in zip(self, other))

    def __sizeof__(self):
        return object.__sizeof__(self) + sys.getsizeof(self.data) + sys.getsizeof(self.cursor)


def _csv_stream():
    # Let the native UTF-8 writer handle rows directly after the Excel BOM.
    buffer = io.BytesIO()
    buffer.write(BOM_UTF8)
    return io.TextIOWrapper(buffer, encoding="utf-8", newline="")


@lru_cache(maxsize=1)
def _web_index():
    try:
        return json.loads(__loader__.get_data("static/index"))
    except OSError:  # Separate files in a normal or debug zipapp.
        return {}


def resource(name):
    if ARCHIVE:
        if entry := _web_index().get(name):
            number, start, end = entry
            return __loader__.get_data(f"static/{number}")[start:end]
        return __loader__.get_data(name)
    return (STATIC.parent / name).read_bytes()


@lru_cache(maxsize=(len(FILES) + len(TWIN_FILES)) * 2)
def asset(filename, compressed, modified):
    data = resource("static/" + filename)
    if twin is not None and filename.endswith(".html"):
        include = b'<link rel="stylesheet" href="/twin.css"><script defer src="/twin.js"></script>'
        if filename == "studio.html":
            include += b'<script defer src="/twin-studio.js"></script>'
        data = data.replace(b"<!--TWIN-->", include)
    if compressed:
        data = gzip.compress(data, compresslevel=6, mtime=0)
    return data, '"' + hashlib.blake2s(data, digest_size=16).hexdigest() + '"'


def encode_report(report, compressed):
    """Write large report arrays in bounded batches, preserving wire order.

    Keep only the finished (usually compressed) response for Content-Length.
    Accept concrete data or a producer that writes JSON bytes into the stream.
    """
    stream = io.BytesIO()
    compressor = zlib.compressobj(level=1, wbits=31) if compressed else None

    def write(data):
        stream.write(compressor.compress(data) if compressor else data)

    if callable(report):
        report(write)
    else:
        write_json_block(report, write)
    if compressor:
        stream.write(compressor.flush())
    return stream.getvalue()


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

    def __init__(self, sender=None, seed=42, gateway=None, studio=None, journal=None):
        self.sender = sender
        self.seed = seed
        self.gateway = gateway
        self.studio = studio or Studio(gateway, journal)
        self.journal = journal
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.version = uuid.uuid4().int
        self.storage_error = ""
        self.restored = bool(journal and journal.restore_line(self))
        if not self.restored:
            self.reset()

    def checkpoint(self, send=False):
        if self.journal:
            try:
                self.journal.save_line(self, send and self.sender is not None)
            except sqlite3.Error:
                self.journal.restore_line(self)
                self.paused = True
                self.version += 1
                self.storage_error = "저장 공간 또는 MES 전송 대기를 확인한 뒤 다시 시작하세요."
                raise
            self.storage_error = ""
        elif send and self.sender:
            self.sender.submit(self.frame)

    def restore_history(self, samples):
        self.history = History(samples)
        self.motion = array("Q")
        self.motion_cursor = 0

    def reset(self, order=None):
        self.restored = False
        self.engine = Factory(self.seed)
        self.order = order
        self.run_id = order.run_id if order else uuid.uuid4().hex
        self.restore_history(())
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
        else:
            self.log("MES 실적 확인 완료" if order.receipt else "모의 작업 완료", "normal")
        self.checkpoint(send=order.phase == "running")

    def log(self, message, kind, station=None):
        self.events.appendleft(dict(tick=self.frame["tick"], kind=kind,
                                    station=station, message=message))

    def step(self):
        prev = self.frame
        if prev and self.order and self.order.phase != "running":
            return
        self.frame = self.engine.step()
        if not prev and not self.order:
            self.log("가상 라인 가동", "system")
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
        self.history.record(self.frame)
        if twin:
            pose = twin.motion(self.frame)
            if len(self.motion) < History.maxlen:
                self.motion.append(pose)
            else:
                self.motion[self.motion_cursor] = pose
                self.motion_cursor = (self.motion_cursor + 1) % History.maxlen
        if self.order and prev and self.frame["produced"] > prev["produced"]:
            from vision import inspect_piece
            index = self.frame["produced"]
            piece = inspect_piece(index, binary=True, preview=index <= self.order.preview_until)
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
        # Persist intent before an MES request. If its reply is lost the same
        # run ID is recovered. The frame and its outbox row commit together.
        self.checkpoint(send=not self.order or prev is not None)
        if self.order and self.order.phase == "closing":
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
                    try:
                        self.step()
                    except sqlite3.Error:
                        self.paused = True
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
        if ("run_id" in command or action in ("start_order", "retry_order")) and command.get("run_id") != self.run_id:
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
        self.restored = False
        if action in ("speed","pause"):
            self.checkpoint()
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
        return f'{self.run_id}-{self.frame["tick"]}-{self.version}-{int(self.restored)}-{digest}'

    def snapshot(self, after=None, delivery=None):
        self.view()
        tick = self.frame["tick"]
        delta = after is not None and 0 < after <= tick and tick - after < 120
        series = {sid: [] for sid in STATIONS}
        for _, _, rows in self.history.recent(tick - after if delta else 120):
            for sid, row in zip(STATIONS, ROW.iter_unpack(rows)):
                series[sid].append(list(row[:len(SAMPLES)]))
        result = dict(**self.frame, run_id=self.run_id, paused=self.paused, speed=self.speed,
                    order=self.order.snapshot() if self.order else None,
                    durable=bool(self.journal), restored=self.restored, storage_error=self.storage_error,
                    series=series, keys=SAMPLES, events=list(self.events),
                    trials={sid: trial.copy() for sid, trial in self.trials.items()},
                    mes=delivery if delivery is not None else self.delivery())
        if delta:
            result["series_from"] = after
        return result

    def inspection_csv(self):
        stream = _csv_stream()
        writer = csv.writer(stream)
        writer.writerow(["run_id", "work_order_no", "index", "tick", "decision", "score", "reason"])
        receipt = self.order.receipt or {}
        for piece in self.order.pieces:
            writer.writerow([self.run_id, receipt.get("work_order_no", ""), piece["index"],
                             piece["tick"], "NG" if piece["rejected"] else "OK",
                             piece["score"], piece["reason"]])
        stream.flush()
        return stream.buffer.getvalue()

    def export(self):
        stream = _csv_stream()
        writer = csv.writer(stream)
        writer.writerow(["run_id", "tick", "produced", "equipment_id", *SAMPLES,
                         "status", "injected_fault", "running", "eta_seconds"])
        for tick, produced, rows in self.history:
            for sid, row in zip(STATIONS, ROW.iter_unpack(rows)):
                temp, vibration, noise, power, score, status, fault, running, eta = row
                writer.writerow((self.run_id, tick, produced, sid, temp, vibration, noise,
                                 power, score, STATUS_NAMES[status], fault, running,
                                 None if eta == -1 else eta))
        stream.flush()
        return stream.buffer.getvalue()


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
        if mime == "application/json" and not isinstance(content, bytes):
            content = encode(content).encode()
        if not compressed and not etag and not mime.startswith("image/") and len(content) >= 1024 and self.accepts_gzip():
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
        if query == "device=1":
            # Device polling needs a consistent latest sample, never the trend,
            # order, audit trail or the status of the delivery worker.
            with lab.lock:
                lab.view()
                frame = lab.frame
                result = dict(run_id=lab.run_id, tick=frame["tick"], produced=frame["produced"],
                              paused=lab.paused, stations=[{k: row[k] for k in ("id", "running", *SAMPLES)}
                                                           for row in frame["stations"]])
            return self.reply(result)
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
        if path in FILES or (twin is not None and path in TWIN_FILES):
            filename, mime = FILES.get(path) or TWIN_FILES[path]
            compressed = self.accepts_gzip()
            stamp = None if ARCHIVE else (STATIC / filename).stat().st_mtime_ns
            data, etag = asset(filename, compressed, stamp)
            self.reply(data, mime, compressed=compressed, etag=etag)
        elif path == "/api/twin" and twin:
            try:
                compressed = self.accepts_gzip()
                result = encode_report(lambda write: twin.replay(self.server, url.query, ROW, STATUS_NAMES, write),
                                       compressed)
            except ValueError as error:
                return self.reply(dict(error=str(error)), status=400)
            self.reply(result, compressed=compressed)
        elif path == "/api/maintenance":
            self.maintenance(self.server.desk.load(history=url.query != "history=0"))
        elif path == "/api/studio-care":
            self.reply(self.server.cycle_care())
        elif path == "/api/evidence":
            self.reply(resource("industrial/evidence.json"))
        elif path == "/api/studio":
            self.reply(self.studio().load())
        elif path == "/api/industrial":
            try:
                data = json.loads(resource("industrial/results.json"))
            except (FileNotFoundError, KeyError):
                data = {}
            for study in ("metro", "washers", "multilight"):
                try:
                    data[study] = json.loads(resource(f"industrial/{study}.json"))
                except (FileNotFoundError, KeyError):
                    continue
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
                    order = lab.order
                    piece = order.pieces[int(name[:-4]) - 1]
                    if piece["index"] == len(order.pieces):
                        order.preview_until = piece["index"] + 3
                    result = piece.get("image")
                else:
                    return self.send_error(404)
            if name == "results.csv":
                self.reply(result, "text/csv", "inspection.csv")
            else:
                if result is None:
                    from vision import inspection_image
                    result = inspection_image(piece)
                    with lab.lock:
                        if lab.order is order and (piece["rejected"] or piece["index"] > len(order.pieces) - 3):
                            piece["image"] = result
                self.reply(result, "image/png")
        else:
            self.send_error(404)

    def maintenance(self, result):
        run = result["experiment"]
        if run and run["report"]:
            run["report"] = dict(run["report"], batch=json.loads(resource("benchmarks/policies.json")))
        self.reply(result)

    def do_POST(self):
        if not self.local():
            return
        if self.path not in LIMITS:
            return self.send_error(400)
        studio = self.path == "/api/studio"
        try:
            lengths = self.headers.get_all("Content-Length", [])
            if (len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit()
                    or "Transfer-Encoding" in self.headers):
                raise ValueError("요청 본문 길이를 확인하세요.")
            n = int(lengths[0])
            if not 0 < n <= LIMITS[self.path] or self.headers.get_content_type() != "application/json":
                # A Windows socket closed with a small unread POST can reset
                # the connection before the peer receives its 400 response.
                if 0 < n <= 2048:
                    self.connection.settimeout(.25)
                    try:
                        self.rfile.read(n)
                    except TimeoutError:
                        pass
                raise ValueError()
            raw = self.rfile.read(n)
            if len(raw) != n:
                raise ValueError("요청 본문이 잘렸습니다.")
            command = wire_json(raw)
            del raw
            if not isinstance(command, dict):
                raise ValueError()
            if self.path == "/api/maintenance":
                return self.maintenance(self.server.desk.control(command))
            if self.path == "/api/studio-care":
                return self.reply(self.server.cycle_care(command))
            if self.path == "/api/plan":
                from planner import execute
                return self.reply(execute(command))
            if self.path == "/api/replay":
                from replay import execute
                result = execute(command, stream=True, consume_csv=True)
                if not isinstance(result["events"], list):
                    compressed = self.accepts_gzip()
                    return self.reply(encode_report(result, compressed), compressed=compressed)
                return self.reply(result)
            if studio:
                if command.get("action") == "trace":
                    compressed = self.accepts_gzip()
                    result = self.studio().control(command, encode_trace=lambda data: encode_report(data, compressed))
                    return self.reply(result, compressed=compressed and isinstance(result, bytes))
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
        except sqlite3.Error:
            return self.reply({"error": "로컬 저장에 실패해 진행을 중지했습니다. 저장 공간을 확인하세요."}, status=503)
        except (ValueError, RecursionError, OverflowError) as error:
            if self.path != "/api/control":
                return self.reply({"error": str(error) or "요청 형식을 확인하세요."}, status=400)
            return self.send_error(400)
        self.reply(result, revision=revision)


class FactoryServer(ThreadingHTTPServer):
    """Studio-only sessions never start the sensor model, clock or MES sender."""

    def __init__(self, port, seed, client, state_path=None):
        self.client = client
        self.seed = seed
        self._lab = None
        self._desk = self._store = None
        self.journal = self.sender = None
        self.stop = threading.Event()
        self.start_lock = threading.Lock()
        super().__init__(("127.0.0.1", port), Handler)
        try:
            if state_path:
                path = state_path if state_path != "auto" else default_storage(self.server_port, client)
                self.journal = Journal(path, client.port if client else None)
            self.studio = Studio(OrderGateway(client) if client else None, self.journal)
            if self.journal and self.journal.db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='maintenance_state'"
            ).fetchone():
                self._open_store()
            if client and self.journal and self.journal.next_frame():
                self.sender = ReliableSender(client, self.journal)
        except Exception:
            self.server_close()
            raise

    def _open_store(self):
        if self._store is None:
            from maintenance_store import MaintenanceStore
            from studio_care import StudioCare
            self._store = MaintenanceStore(self.journal, self.client)
            self.studio.care = StudioCare(self._store)

    @property
    def desk(self):
        with self.start_lock:
            if self._desk is None:
                from maintenance import Desk
                with self.studio.lock:
                    self._open_store()
                self._desk = Desk(self._store, self.seed)
            return self._desk

    def cycle_care(self, command=None):
        if not self._store:
            with self.start_lock, self.studio.lock:
                self._open_store()
        with self.studio.lock:
            care = self.studio.care
            return care.snapshot(self.studio) if command is None else care.control(self.studio, command)

    @property
    def lab(self):
        with self.start_lock:
            if self._lab is None:
                if self.stop.is_set():
                    raise ConnectionAbortedError()
                if self.client and not self.sender:
                    self.sender = ReliableSender(self.client, self.journal) if self.journal else Sender(self.client)
                self._lab = Lab(self.sender, self.seed, self.studio.gateway, self.studio, self.journal)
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
                self._lab = None
            if self.sender:
                self.sender.close()
                self.sender = None
            if self._store:
                self._store.close()
                self._store = self._desk = None
            if self.journal:
                self.journal.close()
                self.journal = None


def default_storage(port, client):
    root = Path(os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_STATE_HOME")
                or Path.home() / ".local" / "state")
    mode = f"mes-{client.port}" if client else "offline"
    return root / "FactoryLab" / f"factory-{port}-{mode}.sqlite3"


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--seed", type=int, default=42)
    state = parser.add_mutually_exclusive_group()
    state.add_argument("--state", type=Path, help="SQLite file for crash recovery")
    state.add_argument("--ephemeral", action="store_true", help="In-memory only, no recovery")
    parser.add_argument("--mes", nargs="?", const="http://127.0.0.1:4100", help="Local EXT-1 URL")
    parser.add_argument("--start-mes", action="store_true", help="Build and start the isolated Docker lab")
    args = parser.parse_args()
    if args.start_mes:
        import subprocess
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
    with FactoryServer(args.port, args.seed, client, None if args.ephemeral else args.state or "auto") as server:
        print(f"Factory Lab http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
