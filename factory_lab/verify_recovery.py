"""Interrupt our own temporary lab process mid-order, resume it and check the lab DB."""

from contextlib import contextmanager
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.request import build_opener, ProxyHandler, Request

from verify_order import check

ROOT = Path(__file__).resolve().parent
HTTP = build_opener(ProxyHandler({}))


@contextmanager
def server(path):
    with subprocess.Popen([sys.executable, "-B", "-X", "utf8", str(ROOT / "server.py"),
                           "--state", str(path), "--port", "0", "--mes"],
                          stdout=subprocess.PIPE, encoding="utf-8") as process:
        try:
            url = process.stdout.readline().strip().removeprefix("Factory Lab ")
            if not url.startswith("http://127.0.0.1:"):
                raise RuntimeError("Local server failed to start")

            def api(endpoint="/api/state", **body):
                content = json.dumps(body).encode() if body else None
                request = Request(url + endpoint, content, {"Content-Type": "application/json"})
                with HTTP.open(request, timeout=12) as response:
                    return json.load(response)

            yield api
        finally:
            # Terminate only the private child of this test, without a graceful flush.
            if process.poll() is None:
                process.kill()
            process.wait(timeout=10)


def wait_for(api, ready):
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        state = api()
        if state["order"]["error"] or state["storage_error"]:
            raise RuntimeError(state["order"]["error"] or state["storage_error"])
        if ready(state):
            return state
        time.sleep(0.2)
    raise TimeoutError(state["mes"])


def run(path):
    with server(path) as api:
        studio = api("/api/studio")
        started = api("/api/studio", action="start", config=dict(studio["presets"][0], ops={}),
                      rev=studio["rev"])
        before = api("/api/studio", action="advance", seconds=60, rev=started["rev"])
        production = before["plant"]
        if (production["started"], production["good"], production["rejected"]) != (13, 4, 0):
            raise RuntimeError("Unexpected sample plant")
        order = api("/api/control", action="start_order", run_id=api()["run_id"])
        run_id = order["run_id"]
        cut = wait_for(api, lambda row: row["tick"] >= 150)
        print(f"Interrupting {run_id} at tick >= {cut['tick']}", flush=True)

    with server(path) as api:
        restored = api("/api/studio")
        if (restored["plant"] != production or restored["run_id"] != before["run_id"]
                or restored["rev"] == before["rev"] or not restored["restored"]):
            raise RuntimeError("Studio recovery failed")
        restored = api()
        if (not restored["paused"] or not restored["restored"] or restored["run_id"] != run_id
                or not cut["tick"] <= restored["tick"] < 410):
            raise RuntimeError("Inspection recovery failed")
        print(f"Recovered 9 in progress and paused the inspection at tick {restored['tick']}", flush=True)
        api("/api/control", action="pause", value=False)
        done = wait_for(api, lambda row: row["order"]["phase"] == "completed"
                        and row["mes"]["backlog"] == 0)
        if (done["tick"] != 410 or done["mes"]["accepted"] != 6150
                or done["order"]["defects"] != [17, 52, 88] or done["run_id"] != run_id):
            raise RuntimeError("Unexpected measurements or inspection results")
    return run_id


def main():
    with TemporaryDirectory() as folder:
        run_id = run(Path(folder) / "interrupted.sqlite3")
    check(run_id)
    query = """
    SELECT count(*),count(DISTINCT m.work_order_id), count(DISTINCT f.tick)
    FROM equipment_measurements m
    JOIN factory_lab_frames f ON f.run_id=m.meta->>'run_id' AND f.tick=(m.meta->>'tick')::bigint
    JOIN work_orders w ON w.id=m.work_order_id
    WHERE f.run_id=:'run_id' AND w.work_order_no='LAB-' || :'run_id';
    """
    command = ["docker", "compose", "-f", str(ROOT / "mes" / "compose.yaml"), "exec", "-T",
               "db", "psql", "-X", "-U", "lab", "-d", "lab", "-v", f"run_id={run_id}",
               "-v", "ticks=410", "-v", "ON_ERROR_STOP=1"]
    subprocess.run(command + ["-f", "/verify.sql"], check=True, timeout=30)
    rows = subprocess.check_output(command + ["-At"], input=query, text=True, timeout=30)
    if rows.strip() != "6150|1|410":
        raise RuntimeError(f"Unexpected DB counts {rows}")
    print("PASS: 410 committed frames, 6,150 unique values tied to one order.")


if __name__ == "__main__":
    main()
