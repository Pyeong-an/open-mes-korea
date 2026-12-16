"""Exercise duplicate telemetry and split LOT shipments in the local Docker lab."""

import argparse
import hashlib
import json
import os
import subprocess
from pathlib import Path
from uuid import UUID, uuid4

from engine import Factory
from orders import OrderGateway
from plant import Plant, presets
from telemetry import MesClient, measurements


def experiment():
    config = presets()[0]
    config["materials"][0]["stock"] = 10
    config["ops"] = {}
    plant = Plant(config)
    plant.advance(55)
    plant.ship(2)
    plant.advance(600)
    plant.receive(0, 25)
    plant.advance(600)
    return config["name"], plant.target, plant.rejected, plant.lot_report()


def publish(run, rows, order):
    token = os.environ.get("INGEST_DEVICE_TOKENS", "dev-device-token").split(",")[0]
    client = MesClient("http://127.0.0.1:4100", token)
    body = json.dumps(rows, allow_nan=False).encode()
    # confirm validates run, tick, count and SHA-256 against the original bytes.
    for _ in range(2):
        error = client.confirm(run, 1, body)
        if error:
            raise SystemExit(error)
    altered = [dict(rows[0], value=rows[0]["value"] + 1), *rows[1:]]
    error = client.confirm(run, 1, json.dumps(altered, allow_nan=False).encode())
    if not error.startswith("HTTP 409 "):
        raise SystemExit(f"Expected HTTP 409 on changed sample, got {error!r}")

    gateway = OrderGateway(client)
    name, target, rejected, trace = order
    receipt = gateway.save_experiment(run, name, target, rejected, trace=trace)
    if receipt != gateway.save_experiment(run, name, target, rejected, trace=trace):
        raise SystemExit("Order replay changed the receipt")
    print(
        "PASS frame and LOT receipt replay, changed sample rejected (409)", flush=True
    )
    return hashlib.sha256(body).hexdigest(), receipt["result_id"]


# Follow both directions through the actual MES tables, independently of the
# lab's JSON report. Keep duplicates in the aggregates to catch extra writes.
SQL = """
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
WITH wo AS (
    SELECT * FROM work_orders WHERE work_order_no = 'LAB-' || :'run'
), ops AS (
    SELECT * FROM operations WHERE work_order_id = (SELECT id FROM wo)
), lots AS (
    SELECT *, substr(lot_no, length('LAB-' || :'run' || '-') + 1) AS code
    FROM material_lots WHERE lot_no LIKE 'LAB-' || :'run' || '-%'
), raw AS (
    SELECT * FROM lots WHERE lot_type = 'raw'
), products AS (
    SELECT * FROM lots WHERE lot_type = 'product'
)
SELECT json_build_object(
    'frame', (SELECT sha256 FROM factory_lab_frames WHERE run_id = :'run' AND tick = 1),
    'sample_count', (SELECT count(*) FROM equipment_measurements WHERE meta->>'run_id' = :'run'),
    'samples', (SELECT json_agg(json_build_array(meta->>'tick', equipment_id, metric_key, value)
                                ORDER BY equipment_id, metric_key)
                FROM equipment_measurements WHERE meta->>'run_id' = :'run'),
    'order', (SELECT json_build_array(status, planned_quantity) FROM wo),
    'operations', (SELECT json_agg(json_build_array(sequence, status) ORDER BY sequence) FROM ops),
    'results', (SELECT json_agg(json_build_array(o.sequence, r.good_quantity, r.defect_quantity))
                FROM production_results r JOIN ops o ON o.id = r.operation_id),
    'result_id', (SELECT r.id FROM production_results r JOIN ops o ON o.id = r.operation_id),
    'trace', (SELECT report FROM factory_lab_traces WHERE run_id = :'run'),
    'digest', (SELECT sha256 FROM factory_lab_traces WHERE run_id = :'run'),
    'packing_ids', (SELECT operations::text[] = ARRAY(SELECT id::text FROM ops WHERE sequence > 1 ORDER BY sequence)
                    FROM factory_lab_traces WHERE run_id = :'run'),
    'inventory', (SELECT json_agg(json_build_array(code, status, quantity) ORDER BY code) FROM lots),
    'usage', (SELECT json_agg(json_build_array(code, used, quantity + used) ORDER BY code)
              FROM (SELECT m.code, m.quantity, sum(c.quantity) AS used
                    FROM raw m JOIN lot_consumptions c ON c.input_lot_id = m.id
                    GROUP BY m.code, m.quantity) AS balances),
    'forward', (SELECT json_agg(json_build_array(m.code, p.code, c.quantity) ORDER BY m.code, p.code)
                FROM raw m JOIN lot_consumptions c ON c.input_lot_id = m.id
                LEFT JOIN products p ON p.source_operation_id = c.operation_id
                WHERE c.operation_id NOT IN (SELECT id FROM ops WHERE sequence = 1)),
    'reverse', (SELECT json_agg(json_build_array(p.code, o.sequence, m.code, c.quantity)
                                ORDER BY p.code, m.code)
                FROM products p JOIN ops o ON o.id = p.source_operation_id
                JOIN lot_consumptions c ON c.operation_id = o.id
                LEFT JOIN raw m ON m.id = c.input_lot_id),
    'scrap', (SELECT json_agg(json_build_array(m.code, c.quantity) ORDER BY m.code)
              FROM ops o JOIN lot_consumptions c ON c.operation_id = o.id
              LEFT JOIN raw m ON m.id = c.input_lot_id WHERE o.sequence = 1)
);
COMMIT;
"""


def check(run, rows, trace, receipts=None):
    compose = Path(__file__).resolve().parent / "mes" / "compose.yaml"
    result = subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            str(compose),
            "exec",
            "-T",
            "db",
            "psql",
            "-XqAt",
            "-U",
            "lab",
            "-d",
            "lab",
            "-v",
            "ON_ERROR_STOP=1",
            "-v",
            f"run={run}",
        ],
        input=SQL,
        text=True,
        encoding="utf-8",
        stdout=subprocess.PIPE,
        check=True,
        timeout=30,
    )
    stored = json.loads(result.stdout)
    encoded = json.dumps(
        trace, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()
    expected = {
        "sample_count": 15,
        "samples": sorted(
            ["1", r["equipment_id"], r["metric_key"], r["value"]] for r in rows
        ),
        "order": ["completed", 20],
        "operations": [[i, "completed"] for i in range(1, 4)],
        "results": [[1, 20, 1]],
        "trace": trace,
        "digest": hashlib.sha256(encoded).hexdigest(),
        "packing_ids": True,
        "usage": [["M1-1", 10, 10], ["M1-2", 11, 25], ["M2-1", 21, 25]],
        "inventory": [
            ["F1", "produced", 2],
            ["F2", "produced", 18],
            ["M1-1", "consumed", 0],
            ["M1-2", "available", 14],
            ["M2-1", "available", 4],
        ],
        "forward": [
            ["M1-1", "F1", 2],
            ["M1-1", "F2", 7],
            ["M1-2", "F2", 11],
            ["M2-1", "F1", 2],
            ["M2-1", "F2", 18],
        ],
        "reverse": [
            ["F1", 2, "M1-1", 2],
            ["F1", 2, "M2-1", 2],
            ["F2", 3, "M1-1", 7],
            ["F2", 3, "M1-2", 11],
            ["F2", 3, "M2-1", 18],
        ],
        "scrap": [["M1-1", 1], ["M2-1", 1]],
    }
    if receipts:
        expected["frame"], expected["result_id"] = receipts
    elif not stored["frame"] or not stored["result_id"]:
        raise SystemExit("Missing stored receipt")
    for key, value in expected.items():
        if stored[key] != value:
            raise SystemExit(f"Unexpected {key}: {stored[key]!r}, expected {value!r}")
    print(
        f"PASS SQL {run}: 15 samples, 1 result ({stored['result_id']}), 20 OK, 1 NG, "
        "3 raw LOTs, 2 shipments, 5 links each way, 2 scrap inputs"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--run-id", type=UUID, help="Only recheck an existing trace in PostgreSQL"
    )
    args = parser.parse_args()
    run_id = (args.run_id or uuid4()).hex
    print(f"Order LAB-{run_id}", flush=True)
    samples = measurements(Factory().step(), run_id)
    scenario = experiment()
    ids = None if args.run_id else publish(run_id, samples, scenario)
    check(run_id, samples, scenario[3], ids)
