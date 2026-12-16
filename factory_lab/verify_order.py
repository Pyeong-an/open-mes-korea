"""Run a whole inspection order at CPU speed, replay the receipt, then verify SQL."""

import argparse
import os
import subprocess
from pathlib import Path
from uuid import UUID

from orders import OrderGateway, ReceiptError
from server import Lab
from telemetry import MesClient


def run_order():
    token = os.environ.get("INGEST_DEVICE_TOKENS", "dev-device-token").split(",")[0]
    gateway = OrderGateway(MesClient("http://127.0.0.1:4100", token))
    lab = Lab(gateway=gateway)
    lab.control({"action": "start_order", "run_id": lab.run_id})
    print(f"Order LAB-{lab.run_id}", flush=True)
    while lab.order.phase == "running" and lab.frame["tick"] < 600:
        lab.step()
    order = lab.order
    if order.error or order.phase != "completed":
        raise SystemExit(order.error or "Order did not finish")
    if order.good != 100 or order.defects != [17, 52, 88]:
        raise SystemExit("Unexpected inspection results")
    path = f"/lab/orders/{lab.run_id}/complete"
    replay = gateway.request(path, {"good": 100, "rejected": 3})
    if replay["result_id"] != order.receipt["result_id"]:
        raise SystemExit("Duplicate result on retry")
    try:
        gateway.request(path, {"good": 100, "rejected": 4})
    except ReceiptError as error:
        if "409" not in str(error):
            raise
    else:
        raise SystemExit("Conflicting result was accepted")
    print(f'{lab.frame["tick"]} simulated seconds, 103 inspected, 100 OK, 3 NG. '
          "Replay returned the same receipt. Conflicting payload rejected.", flush=True)
    return lab.run_id


def check(run_id):
    folder = Path(__file__).resolve().parent / "mes"
    subprocess.run(["docker", "compose", "-f", str(folder / "compose.yaml"),
                    "exec", "-T", "db", "psql", "-X", "-U", "lab", "-d", "lab",
                    "-v", f"run_id={run_id}", "-v", "target=100", "-v", "rejected=3"],
                   input=(folder / "verify_order.sql").read_text(encoding="utf-8"),
                   text=True, encoding="utf-8", check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", type=UUID, help="Only read an existing order in PostgreSQL")
    args = parser.parse_args()
    check(args.run_id.hex if args.run_id else run_order())
