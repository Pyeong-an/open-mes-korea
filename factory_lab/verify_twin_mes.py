"""Check a source or packaged twin against the dedicated, running Docker MES."""

import argparse
from contextlib import contextmanager, closing
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
from urllib.request import Request

from verify_order import check
from verify_recovery import HTTP, ROOT, wait_for

CUT = 80
DEFECTS = [17, 52, 88]


class Relay(BaseHTTPRequestHandler):
    """Drop a committed receipt and hold subsequent requests until recovery."""

    def log_message(self, *args):
        pass

    def do_POST(self):
        if not re.fullmatch(r"/(?:lab/(?:measurements|orders(?:/[0-9a-f]{32}(?:/complete)?)?)"
                            r"|api/work_orders/[0-9a-f-]{36})", self.path):
            return self.send_error(404)
        size = int(self.headers.get("Content-Length", 0))
        if not 0 <= size <= 65536:
            return self.send_error(413)
        body = self.rfile.read(size) if size else None
        if self.server.offline.is_set():
            return self.send_error(503)
        headers = {k: self.headers[k] for k in ("Content-Type", "Authorization")}
        with closing(HTTPConnection("127.0.0.1", self.server.mes_port, timeout=4)) as mes:
            self.server.forwarded += 1
            mes.request(self.command, self.path, body, headers)
            res = mes.getresponse()
            data = res.read()
        if self.path == "/lab/measurements" and res.status == 200:
            receipt = json.loads(data)
            if receipt["tick"] == CUT:
                if self.server.lost is None:
                    self.server.lost = receipt
                    self.server.offline.set()
                    return  # Close without delivering the committed response.
                self.server.retried = receipt
        self.send_response(res.status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST


@contextmanager
def server(entry, cwd, relay):
    cmd = [sys.executable, "-B", "-X", "utf8", str(entry.resolve()), "--state", "twin.sqlite3",
           "--port", "0", "--mes", f"http://127.0.0.1:{relay.server_port}"]
    with subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, encoding="utf-8",
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
        try:
            url = proc.stdout.readline().strip().removeprefix("Factory Lab ")
            if not re.fullmatch(r"http://127\.0\.0\.1:\d+", url):
                raise RuntimeError("Local server failed to start")

            def api(endpoint="/api/state", **body):
                content = json.dumps(body).encode() if body else None
                request = Request(url + endpoint, content, {"Content-Type": "application/json"})
                with HTTP.open(request, timeout=12) as response:
                    return json.load(response)

            yield api
        finally:
            if proc.poll() is None:
                proc.kill()  # Only this test's private process, without flushing.
            proc.wait(timeout=10)


def exercise(entry, cwd, relay):
    with server(entry, cwd, relay) as api:
        order = api("/api/control", action="start_order", run_id=api()["run_id"])
        run = order["run_id"]
        path = "/api/twin?source=vision&run=" + run
        wait_for(api, lambda s: s["mes"]["unconfirmed"] and s["tick"] >= CUT + 4)
        cut = api("/api/control", action="pause", value=True)
        before = api(path)
        if (not relay.offline.is_set() or relay.lost["run_id"] != run or not cut["mes"]["error"]
                or cut["mes"]["accepted"] != (CUT - 1) * 15 or before["last"] != cut["tick"]):
            raise RuntimeError("Expected a lost receipt and a buffered tail")
        print(f"LAB-{run}: lost receipt {CUT}, interrupting at tick {cut['tick']}", flush=True)

    with server(entry, cwd, relay) as api:
        restored = api()
        if (not restored["paused"] or not restored["restored"] or restored["run_id"] != run
                or restored["tick"] != cut["tick"] or restored["order"] != cut["order"]
                or restored["mes"]["backlog"] != cut["mes"]["backlog"] or api(path) != before):
            raise RuntimeError("Order, queue or twin changed across restart")
        relay.offline.clear()
        api("/api/control", action="pause", value=False)
        done = wait_for(api, lambda s: s["order"]["phase"] == "completed" and not s["mes"]["backlog"])
        order = done["order"]
        if (done["run_id"] != run or done["tick"] != 410 or done["mes"]["accepted"] != 6150
                or done["mes"]["error"] or relay.retried != relay.lost or not done["paused"]
                or order["good"] != 100 or order["checked"] != 103 or order["defects"] != DEFECTS):
            raise RuntimeError("Unexpected delivery or production counts")
        sent = relay.forwarded
        history = api(path)
        if api(path) != history or api() != done or relay.forwarded != sent:
            raise RuntimeError("Viewing history changed the completed run or contacted MES")
        frames = history["frames"]
        rejected = [frames[e["tick"] - 1]["order"]["latest"]["index"]
                    for e in history["events"] if e["kind"] == "reject"]
        if (rejected != DEFECTS or [f["tick"] for f in frames] != list(range(1, 411))
                or frames[:cut["tick"]] != before["frames"] or frames[-1]["order"]["good"] != 100):
            raise RuntimeError("Twin replay disagrees with the inspection order")
        return run, frames


def database(run, frames):
    check(run)  # Includes the one-order, one-result, defect, audit and outbox checks.
    cmd = ["docker", "compose", "-f", str(ROOT / "mes" / "compose.yaml"), "exec", "-T", "db",
           "psql", "-X", "-U", "lab", "-d", "lab", "-v", f"run_id={run}", "-v", "ticks=410",
           "-v", "ON_ERROR_STOP=1"]
    subprocess.run(cmd + ["-f", "/verify.sql"], check=True, timeout=30)
    sql = """
    SELECT f.tick,m.equipment_id,m.metric_key,m.value
    FROM equipment_measurements m
    JOIN factory_lab_frames f ON f.run_id=m.meta->>'run_id' AND f.tick=(m.meta->>'tick')::bigint
    JOIN work_orders w ON w.id=m.work_order_id
    WHERE f.run_id=:'run_id' AND w.work_order_no='LAB-' || :'run_id';
    """
    rows = subprocess.check_output(cmd + ["-At"], input=sql, text=True, timeout=30)
    expected = {(f["tick"], s["id"], key): s[key] for f in frames for s in f["stations"]
                for key in ("temp", "vibration", "noise", "power", "score")}
    for line in rows.splitlines():
        tick, station, key, value = line.split("|")
        point = (int(tick), station, "score" if key == "anomaly_score" else key)
        if expected.pop(point, None) != float(value):
            raise RuntimeError(f"Unexpected MES sample {point}")
    if expected:
        raise RuntimeError(f"{len(expected)} twin values absent from the MES order")


def verify(entry, port):
    with TemporaryDirectory() as cwd, HTTPServer(("127.0.0.1", 0), Relay) as relay:
        relay.mes_port = port
        relay.offline = Event()
        relay.lost = relay.retried = None
        relay.forwarded = 0
        worker = Thread(target=relay.serve_forever, daemon=True)
        worker.start()
        try:
            run, frames = exercise(entry, cwd, relay)
        finally:
            relay.shutdown()
            worker.join()
    database(run, frames)
    print(f"PASS {entry.name}: lost receipt recovered, 410 read-only frames, "
          "100 good, NG 17/52/88, 6,150 matching values, one order.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--entry", type=Path, default=ROOT / "server.py")
    parser.add_argument("--port", type=int, default=4100)
    args = parser.parse_args()
    verify(args.entry, args.port)
