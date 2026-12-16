"""Test a lost maintenance receipt, concurrent retries and history on the local Docker MES."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from uuid import uuid4

from engine import Factory
from journal import Journal
from maintenance_store import MaintenanceStore, confirm_event, encode_event
from telemetry import MesClient, measurements


def client(port):
    token = os.environ.get("INGEST_DEVICE_TOKENS", "dev-device-token").split(",")[0]
    return MesClient(f"http://127.0.0.1:{port}", token)


def events(run, event):
    base = dict(run_id=run, event_id=event, equipment_id="PRESS-02", lane=1,
                model="receipt-test-v1", evidence={"vibration": 6.1, "risk": "높음"})
    rows = [
        dict(base, revision=1, tick=10, status="open"),
        dict(base, revision=2, tick=11, status="acknowledged"),
        dict(base, revision=3, tick=11, status="deferred", revisit=15),
        dict(base, revision=4, tick=15, status="open"),
        dict(base, revision=5, tick=16, status="acknowledged"),
        dict(base, revision=6, tick=17, status="approved"),
        dict(base, revision=7, tick=17, status="queued"),
        dict(base, revision=8, tick=20, status="repairing"),
        dict(base, revision=9, tick=28, status="recovered", outcome={"downtime": 8}),
        dict(base, revision=10, tick=29, status="closed"),
    ]
    # A different lane has a distinct key even with the same event ID.
    return rows + [
        dict(rows[0], lane=2),
        dict(rows[1], lane=2),
        dict(rows[2], lane=2, status="rejected", reason="센서 교체 기록 확인", revisit=None),
    ]


def pending_child():
    """Abruptly exit this private test process between remote commit and local acknowledgement."""
    path, port, run, event = sys.argv[1:]
    mes = client(port)
    journal = Journal(path, mes.port)
    store = MaintenanceStore(journal, mes)
    rows = events(run, event)
    with journal.lock:
        # Keep the retry worker behind the lock while sending the first request.
        store.save(0, {"run": run}, rows)
        if error := confirm_event(mes, encode_event(rows[0])):
            raise RuntimeError(error)
        os._exit(42)


def history(mes, run):
    page, cursor = [], 0
    while True:
        conn = http.client.HTTPConnection("127.0.0.1", mes.port, timeout=4)
        try:
            conn.request("GET", f"/lab/maintenance/{run}?limit=4&after={cursor}", headers=mes.headers)
            response = conn.getresponse()
            if response.status != 200:
                raise RuntimeError(f"History HTTP {response.status}")
            result = json.loads(response.read())
        finally:
            conn.close()
        page.extend(result["events"])
        if not result["more"]:
            return page
        if result["next"] <= cursor or len(page) > 100:
            raise RuntimeError("Invalid page cursor")
        cursor = result["next"]


def verify(port):
    run, event = uuid4().hex, uuid4().hex
    rows = events(run, event)
    mes = client(port)
    print(f"Run {run}", flush=True)
    # Keep the original 15-row frame contract independent from this stream.
    samples = measurements(Factory().step(), run)
    body = json.dumps(samples, allow_nan=False).encode()
    if error := mes.confirm(run, 1, body):
        raise RuntimeError(error)
    with TemporaryDirectory() as directory:
        path = Path(directory) / "lab.sqlite3"
        proc = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-c",
             "from verify_maintenance import pending_child; pending_child()",
             str(path), str(port), run, event],
            cwd=Path(__file__).resolve().parent, timeout=30,
        )
        if proc.returncode != 42 or history(mes, run) != rows[:1]:
            raise RuntimeError("Failed to interrupt between POST and receipt")
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: confirm_event(mes, encode_event(rows[1])), range(2)))
        if any(results) or history(mes, run) != rows[:2]:
            raise RuntimeError(f"Double retry returned {results!r}")
        changed = dict(rows[1], model="changed")
        skipped = dict(rows[3], status="approved")
        bypassed = dict(rows[2], status="repairing")
        for invalid in (changed, skipped, bypassed):
            error = confirm_event(mes, encode_event(invalid))
            if not error.startswith("HTTP 409 "):
                raise RuntimeError(f"Expected conflict, got {error!r}")
        error = confirm_event(mes, b"{}")
        if not error.startswith("HTTP 422 "):
            raise RuntimeError(f"Expected validation error, got {error!r}")
        with closing(Journal(path, mes.port)) as journal, closing(MaintenanceStore(journal, mes)) as store:
            if store.load() != (1, {"run": run}) or store.history(run) != rows:
                raise RuntimeError("Lost local state or history")
            deadline = time.monotonic() + 20
            while store.status()["pending"] and time.monotonic() < deadline:
                time.sleep(0.05)
            if store.status()["accepted"] != len(rows):
                raise RuntimeError(store.status())
        if history(mes, run) != rows:
            raise RuntimeError("Duplicate, missing or altered maintenance history")
    if error := mes.confirm(run, 1, body):
        raise RuntimeError(error)
    print(f"PASS {len(rows)} revisions, 2 lanes, interrupted ACK, simultaneous retries, "
          "409 conflict, 422 validation, paginated history and unchanged 15-row receipt")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=4100)
    verify(parser.parse_args().port)
