"""Build the portable Factory Lab zipapp with the Python standard library."""

import argparse
import tempfile
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent
SOURCES = (
    "server.py", "studio.py", "vision.py", "telemetry.py", "plant.py", "engine.py", "orders.py",
    "journal.py", "plant_ops.py", "planner.py", "replay.py", "camera.py",
    "static/ops.js", "static/ops.css", "static/planner.js", "static/planner.css",
    "static/replay.js", "static/replay.css",
    "static/index.html", "static/app.js", "static/scene.js", "static/styles.css",
    "static/order.js", "static/order.css", "static/studio.html", "static/studio.js",
    "static/studio.css", "static/floor.js", "static/performance.js", "static/study.js",
    "industrial/results.json", "industrial/metro.json", "industrial/washers.json",
    "industrial/multilight.json",
)
ENTRY = b"from server import main\nmain()\n"


def build(output):
    """Package just the runtime, assets, evaluation summary and license."""
    files = {name: ROOT / name for name in SOURCES}
    files["LICENSE"] = ROOT.parent / "LICENSE"

    output = Path(output)
    if output.resolve() in files.values():
        raise ValueError("Output would overwrite a packaged source file")
    output.parent.mkdir(parents=True, exist_ok=True)
    # Replace only after the archive closes successfully, including on Windows.
    with tempfile.TemporaryDirectory(dir=output.parent) as directory:
        temporary = Path(directory) / "factory-lab.pyz"
        with zipfile.ZipFile(temporary, "w") as archive:
            for name in sorted([*files, "__main__.py"]):
                data = ENTRY if name == "__main__.py" else files[name].read_bytes()
                # All bundled sources are text. Git may check them out with CRLF.
                data = data.replace(b"\r\n", b"\n")
                entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                entry.create_system = 3
                entry.external_attr = 0o100644 << 16
                archive.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
        temporary.replace(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="Destination .pyz file")
    args = parser.parse_args()
    build(args.output)
    print(f"{args.output} ({args.output.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
