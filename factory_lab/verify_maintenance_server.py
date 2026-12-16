"""Race two approvals in the HTTP server and recover two streams on the local Docker MES."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import http.client
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time

from trial import END
from verify_maintenance import client, history


LINE = "/api/maintenance"
STUDIO = "/api/studio"
CARE = "/api/studio-care"


def child():
    """Stub the transport in the first private process only. The second sends real HTTP."""
    from server import FactoryServer
    import maintenance_store

    path, port, mode = sys.argv[1:]
    if mode == "offline":
        maintenance_store.confirm_event = lambda *_: "offline simulation"
    with FactoryServer(0, 42, client(port), path) as server:
        print(server.server_port, flush=True)
        server.serve_forever()


@contextmanager
def serving(path, port, mode):
    cmd = [sys.executable, "-B", "-X", "utf8", "-c", "from verify_maintenance_server import child; child()",
           str(path), str(port), mode]
    with subprocess.Popen(cmd, cwd=Path(__file__).resolve().parent, stdout=subprocess.PIPE, text=True) as proc:
        try:
            local_port = int(proc.stdout.readline().strip())

            def api(route=LINE, *, status_only=False, **body):
                conn = http.client.HTTPConnection("127.0.0.1", local_port, timeout=10)
                try:
                    content = json.dumps(body) if body else None
                    conn.request("POST" if body else "GET", route, content, {"Content-Type": "application/json"})
                    response = conn.getresponse()
                    result = json.loads(response.read())
                    if status_only:
                        return response.status
                    if response.status != 200:
                        raise RuntimeError(f"{route}: HTTP {response.status}, {result!r}")
                    return result
                finally:
                    conn.close()

            yield api
        finally:
            # Only the test's private child. Do not call the normal graceful shutdown.
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=10)


def fields(event):
    return {k: event[k] for k in ("equipment_id", "lane", "event_id", "revision")}


def prepare(api):
    view = api(action="start", mode="guide", version=0)
    view = api(action="advance", seconds=END, version=view["version"])
    event, = view["experiment"]["active"]
    view = api(action="ack", version=view["version"], **fields(event))
    event, = view["experiment"]["active"]
    approval = dict(action="approve", version=view["version"], **fields(event))
    gate = threading.Barrier(2)

    def race(_):
        gate.wait(5)
        return api(status_only=True, **approval)

    with ThreadPoolExecutor(2) as pool:
        if sorted(pool.map(race, range(2))) != [200, 400]:
            raise RuntimeError("Expected exactly one successful approval")
    order = api()["experiment"]
    if order["active"][0]["status"] != "queued":
        raise RuntimeError("Expected one queued job")

    view = api(STUDIO)
    cfg = dict(view["presets"][0], ops=dict(camera=True, parallel={"s2": 2}))
    view = api(STUDIO, action="start", rev=view["rev"], config=cfg)
    api(STUDIO, action="advance", rev=view["rev"], seconds=42)
    care = api(CARE)
    care = api(CARE, action="propose", equipment_id="s2", lane=2, rev=care["rev"])
    if care["active"][0]["evidence"]["risk"] != "unknown":
        raise RuntimeError("Cycle samples must not produce 1 Hz forecasts")
    for action in ("ack", "approve"):
        care = api(CARE, action=action, rev=care["rev"], **fields(care["active"][0]))
    delivery = api()["delivery"]
    if care["active"][0]["status"] != "queued" or delivery["pending"] != 8 or delivery["accepted"]:
        raise RuntimeError(f"Expected two queued approvals and 8 pending revisions, got {delivery!r}")
    return order, approval, care


def wait_for(ready):
    deadline = time.monotonic() + 15
    while not ready():
        if time.monotonic() >= deadline:
            raise TimeoutError("Maintenance outbox did not drain")
        time.sleep(0.1)


def verify(path, port):
    with serving(path, port, "offline") as api:
        order, approval, care = prepare(api)

    mes = client(port)
    runs = (order["run_id"], care["run_id"])
    print(f"Interrupted with 8 revisions pending, runs {runs}", flush=True)
    with serving(path, port, "online") as api:
        # No visit to the local UI should be required to resume pending delivery.
        wait_for(lambda: all(len(history(mes, run)) == 4 for run in runs))
        restored, active = api(), api(CARE)
        if restored["experiment"] != order or active["active"] != care["active"]:
            raise RuntimeError("Restored order or studio queue differs")
        if api(status_only=True, **approval) != 400:
            raise RuntimeError("Stale approval succeeded after restart")
        final = api(action="advance", version=restored["version"], seconds=END)["experiment"]
        if not final["done"] or final["summary"]["approved"] != 1:
            raise RuntimeError("Duplicate or unfinished repair")
        api(STUDIO, action="advance", seconds=600, rev=active["rev"])
        if api(CARE)["active"]:
            raise RuntimeError("Studio request did not close")
        wait_for(lambda: not api()["delivery"]["pending"])
        result = api()
        if result["delivery"]["accepted"] != 14:
            raise RuntimeError(result["delivery"])
        for run in runs:
            remote = history(mes, run)
            if remote != [e for e in result["history"] if e["run_id"] == run]:
                raise RuntimeError(f"Local/MES difference for {run}")
            if [e["status"] for e in remote] != [
                "open", "acknowledged", "approved", "queued", "repairing", "recovered", "closed"
            ]:
                raise RuntimeError(f"Unexpected maintenance transitions for {run}")
    print("PASS simultaneous approvals, crash, two recovered queues, 14 identical MES revisions")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=4100)
    with TemporaryDirectory() as folder:
        verify(Path(folder) / "test.sqlite3", parser.parse_args().port)
