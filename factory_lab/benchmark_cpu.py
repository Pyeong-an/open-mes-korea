"""Time complete deterministic workloads on this checkout or a trusted earlier tree."""

import argparse
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
from statistics import median
import subprocess
import sys
from time import perf_counter_ns, process_time_ns


def measure(folder, repeats, alternate=False):
    sys.path.insert(0, str(folder))
    from engine import Factory
    from plant import Plant, presets
    from planner import execute
    from server import Lab
    from vision import inspect_piece

    def line(quantity, **changes):
        cfg = dict(presets()[0], target=quantity, **changes)
        for row in cfg["materials"]:
            row["stock"] = 30000
        return cfg

    def production(cfg, duration=10_000_000):
        plant = Plant(cfg)
        plant.advance(duration)
        return plant

    def plant_state(plant):
        return plant.snapshot(), plant.lot_report(), plant.seeded.getstate()

    def sensors():
        machine = Factory(42)
        history = []
        for tick in range(1200):
            if tick == 300:
                machine.inject("PRESS-02")
            if tick == 480:
                machine.repair("PRESS-02")
            history.append(machine.step())
        return history

    def inspection():
        lab = Lab()
        lab.control(dict(action="start_order", run_id=lab.run_id))
        for _ in range(1000):
            if lab.paused:
                break
            lab.step()
        if not lab.paused or lab.order.good != 100:
            raise RuntimeError("Incomplete order")
        return lab

    def inspection_state(lab):
        return lab.order.snapshot(), hashlib.sha256(
            lab.export().replace(lab.run_id.encode(), b"run")
        ).hexdigest()

    press = line(1000)
    press["stations"][1]["cycle"] = 150
    delayed = line(20, ops=dict(shift=28800, rest=57600, paid=False,
                               receipts=[dict(at=31536000, index=0, qty=25)]))
    delayed["materials"][0]["stock"] = 0
    layouts = dict(action="compare", config=presets()[0], runs=1000, due=175)
    orders = [dict(config=presets()[i % 3], quantity=2+i, due=400-25*i, release=i % 2)
              for i in range(6)]
    schedule = dict(action="schedule", orders=orders, workers=2, setup=12)

    inputs = {
        "washer_10000": line(10000),
        "press_150s_1000": press,
        "shared_vehicle_800": line(800, ops=dict(transport="shared")),
        "parallel_1200": line(1200, ops=dict(parallel={"s2": 3, "s3": 2})),
        "camera_100": line(100, ops=dict(camera=True)),
    }
    cases = {key: (lambda cfg=cfg: production(cfg), plant_state) for key, cfg in inputs.items()}
    cases.update({
        "stockout_year": (lambda: production(delayed, 31536000), plant_state),
        "schedule_6": (lambda: execute(schedule), None),
        "layouts_1000": (lambda: execute(layouts), None),
        "sensors_1200": (sensors, None),
        "inspection_103": (inspection, inspection_state),
    })
    Factory()
    inspect_piece(1, binary=True)
    results = {}
    for name, (run, snapshot) in cases.items():
        # A Windows CPU timer may have a coarse resolution. Accumulate CPU
        # time across all runs and keep hashing outside the timed section.
        readings, cpu, hashes = [], 0, set()
        for _ in range(repeats):
            if alternate:
                print(name, flush=True)
                if not sys.stdin.readline():
                    raise SystemExit("Comparison cancelled")
            start_cpu, start = process_time_ns(), perf_counter_ns()
            value = run()
            readings.append(perf_counter_ns() - start)
            cpu += process_time_ns() - start_cpu
            value = snapshot(value) if snapshot else value
            raw = json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))
            hashes.add(hashlib.sha256(raw.encode()).hexdigest())
            del value
        if len(hashes) != 1:
            raise RuntimeError(f"Results changed between runs for {name}")
        results[name] = dict(ms=round(median(readings) / 1e6, 4),
                             cpu_total_ms=round(cpu / 1e6, 2), sha256=hashes.pop())
    return results


def paired(commands):
    """Take turns within each workload, using independent, warmed interpreters."""
    with ExitStack() as stack:
        children = [stack.enter_context(subprocess.Popen(
            [*cmd, "--alternate"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        )) for cmd in commands]
        try:
            lines = [p.stdout.readline() for p in children]
            turn = 0
            while lines[0] and not lines[0].startswith("{"):
                if lines[0] != lines[1]:
                    raise RuntimeError("Workers reached different workloads")
                # ABBA order. Wait until the hash is complete before letting
                # the other process run. No IPC inside either timed region.
                for index in (turn, 1 - turn):
                    worker = children[index]
                    worker.stdin.write("\n")
                    worker.stdin.flush()
                    lines[index] = worker.stdout.readline()
                turn = 1 - turn
            return [json.loads(line) for line in lines]
        finally:
            for proc in children:
                proc.stdin.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, help="Trusted earlier factory_lab directory or .pyz")
    parser.add_argument("--candidate", type=Path, default=Path(__file__).parent,
                        help="Trusted factory_lab directory or .pyz to measure")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--alternate", action="store_true", help="Alternate versions on each repetition")
    parser.add_argument("--child", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("Use at least one run")
    if args.child:
        print(json.dumps(measure(args.child, args.runs, args.alternate)))
        return

    def command(root):
        if not (root / "plant.py").is_file() and not (root.suffix == ".pyz" and root.is_file()):
            parser.error(f"Missing factory_lab sources in {root}")
        return [sys.executable, "-I", "-S", "-B", __file__,
                "--child", str(root.resolve()), "--runs", str(args.runs)]

    if args.alternate:
        if not args.baseline:
            parser.error("--alternate requires --baseline")
        old, current = paired([command(args.baseline), command(args.candidate)])
    else:
        old = json.loads(subprocess.check_output(command(args.baseline))) if args.baseline else None
        current = json.loads(subprocess.check_output(command(args.candidate)))
    if old:
        for key, row in current.items():
            if old[key]["sha256"] != row["sha256"]:
                raise SystemExit(f"Results differ for {key}")
            row.update(before_ms=old[key]["ms"], before_cpu_total_ms=old[key]["cpu_total_ms"])
    print(json.dumps(dict(runs=args.runs, python=sys.version.split()[0],
                          alternate=args.alternate, results=current), indent=2))


if __name__ == "__main__":
    main()
