"""End-to-end acceptance test against the dedicated lab compose stack."""

import os
from pathlib import Path
import subprocess
import time
from uuid import uuid4

from engine import Factory
from telemetry import measurements, MesClient


def main():
    run = uuid4().hex
    ticks = 60
    client = MesClient("http://127.0.0.1:4100",
                       os.environ.get("INGEST_DEVICE_TOKENS", "dev-device-token").split(",")[0])
    plant = Factory(seed=42)
    print(f"Test run {run}", flush=True)
    for tick in range(1, ticks + 1):
        if tick == 16:
            plant.inject("PRESS-02")
        if tick == 48:
            plant.repair("PRESS-02")
        rows = measurements(plant.step(), run)
        accepted, error = client.send(rows)
        if error or accepted != 15:
            raise SystemExit(f"Tick {tick}: accepted={accepted}/15 {error}")
    print(f"EXT-1 accepted {ticks * 15} values. Checking PostgreSQL...", flush=True)
    compose = Path(__file__).resolve().parent / "mes" / "compose.yaml"
    cmd = ["docker", "compose", "-f", str(compose), "exec", "-T", "db",
           "psql", "-X", "-U", "lab", "-d", "lab", "-v", f"run_id={run}",
           "-v", f"ticks={ticks}", "-f", "/verify.sql"]
    # A 202 response acknowledges queueing only. Never resend on a slow flush.
    for _ in range(10):
        time.sleep(1)
        check = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=15)
        if check.returncode != 3:
            break
    print(check.stdout, check.stderr)
    raise SystemExit(check.returncode)


if __name__ == "__main__":
    main()
