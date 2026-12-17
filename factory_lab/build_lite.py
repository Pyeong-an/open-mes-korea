"""Build the portable Factory Lab zipapp. Optional tools run only at build time."""

import argparse
import json
import struct
import sys
import tempfile
import zipfile
import zlib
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
    "advisory.py", "wear.py", "trial.py", "health.py", "health_model.py",
    "maintenance.py", "maintenance_store.py", "studio_care.py", "industrial/evidence.json",
    "static/maintenance.html", "static/maintenance.css", "static/maintenance.js",
    "benchmarks/policies.json",
)
ENTRY = b"from server import main\nmain()\n"
TWIN_SOURCES = ("twin.py", "static/twin.css", "static/twin.js", "static/twin-models.js",
                "static/twin-gl.js", "static/twin-studio.js", "static/twin-export.js")


def _compact(name, data, esbuild):
    if name.endswith(".py"):
        from compact_python import compact
        return compact(name, data)
    if name.startswith("static/"):
        from compact_web import compact
        return compact(name, data, esbuild=esbuild)
    if name.endswith(".json"):
        return json.dumps(json.loads(data), ensure_ascii=False, allow_nan=False,
                          separators=(",", ":")).encode()
    return data


def _small_zip(path, files):
    """Use Zopfli to produce ordinary raw DEFLATE streams for zipimport.

    zipfile has no public writer for precompressed members. The build manifest
    fits classic ZIP32, with fixed ASCII names and no extras or data descriptors.
    Verify the completed archive with the standard reader before publishing it.
    """
    try:
        from zopfli.zlib import compress
    except ImportError as exc:
        raise ValueError("--zopfli requires the optional zopfli build package") from exc

    directory = bytearray()
    with path.open("wb") as out:
        for name, data in sorted(files.items()):
            key = name.encode("ascii")
            offset = out.tell()
            # Remove the two-byte zlib header and four-byte Adler checksum.
            payload = min(zlib.compress(data, 9)[2:-4],
                          compress(data, numiterations=50)[2:-4], key=len)
            # Version 2.0, no flags, method 8, midnight on 1980-01-01.
            fields = (20, 0, zipfile.ZIP_DEFLATED, 0, 33, zlib.crc32(data),
                      len(payload), len(data), len(key), 0)
            out.write(struct.pack("<4s5H3I2H", b"PK\x03\x04", *fields))
            out.write(key)
            out.write(payload)
            directory.extend(struct.pack("<4s6H3I5H2I", b"PK\x01\x02", 20, *fields,
                                         0, 0, 0, 0o100644 << 16, offset))
            directory.extend(key)
        start = out.tell()
        out.write(directory)
        out.write(struct.pack("<4s4H2IH", b"PK\x05\x06", 0, 0, len(files), len(files),
                              len(directory), start, 0))


def _standard_zip(path, files):
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in sorted(files.items()):
            entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def _pack_web(contents):
    """Share DEFLATE history between similar assets, keeping HTTP URLs independent."""
    index = {}
    # Keep a cold lookup bounded. A request never extracts the full web app.
    limit = 80 * 1024
    number = 0
    for ext in (".css", ".html", ".js", ".json"):
        block = bytearray()
        for name in sorted(contents):
            if not name.endswith(ext) or (ext != ".json" and not name.startswith("static/")):
                continue
            data = contents.pop(name)
            if block and len(block) + len(data) > limit:
                contents[f"static/{number}"] = bytes(block)
                number += 1
                block.clear()
            index[name] = (number, len(block), len(block) + len(data))
            block.extend(data)
        if block:
            contents[f"static/{number}"] = bytes(block)
            number += 1
    contents["static/index"] = json.dumps(index, separators=(",", ":")).encode()


def build(output, *, source=False, esbuild=None, zopfli=False, twin=False, pack_web=False):
    """Package just the runtime, assets, evaluation summary and license."""
    files = {name: ROOT / name for name in SOURCES}
    if twin:
        files.update({name: ROOT / name for name in TWIN_SOURCES})
    files["LICENSE"] = ROOT.parent / "LICENSE"

    output = Path(output)
    if source and pack_web:
        raise ValueError("--source must keep separate web files")
    if source and esbuild is not None:
        raise ValueError("--source cannot be used with --esbuild")
    if output.resolve() in files.values() or output.resolve() in {ROOT / name for name in TWIN_SOURCES} or output.resolve() in (
        Path(__file__).resolve(), ROOT / "compact_python.py", ROOT / "compact_web.py",
    ) or (esbuild is not None and output.resolve() == Path(esbuild).resolve()):
        raise ValueError("Output would overwrite a packaged source file")
    contents = {"__main__.py": ENTRY}
    for name, path in files.items():
        original = path.read_bytes().replace(b"\r\n", b"\n")
        contents[name] = original if source else _compact(name, original, esbuild)
    if pack_web:
        _pack_web(contents)
    output.parent.mkdir(parents=True, exist_ok=True)
    # Replace only after the archive closes successfully, including on Windows.
    with tempfile.TemporaryDirectory(dir=output.parent) as directory:
        temporary = Path(directory) / "factory-lab.pyz"
        writer = _small_zip if zopfli else _standard_zip
        writer(temporary, contents)
        with zipfile.ZipFile(temporary) as archive:
            if archive.namelist() != sorted(contents) or any(
                archive.read(name) != data for name, data in contents.items()
            ):
                raise ValueError("Archive did not match the build inputs")
        temporary.replace(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="Destination .pyz file")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--source", action="store_true", help="Keep original LF sources for debugging")
    mode.add_argument("--esbuild", type=Path, help="Trusted local esbuild 0.25.12 executable")
    parser.add_argument("--zopfli", action="store_true", help="Spend more build time on DEFLATE")
    parser.add_argument("--pack-web", action="store_true", help="Compress nearby web files in shared ZIP blocks")
    parser.add_argument("--twin", action="store_true", help="Include the offline 3D renderer and replay")
    args = parser.parse_args()
    try:
        build(args.output, source=args.source, esbuild=args.esbuild, zopfli=args.zopfli,
              twin=args.twin, pack_web=args.pack_web)
    except ValueError as exc:
        parser.error(str(exc))
    print(f"{args.output} ({args.output.stat().st_size:,} bytes)")


if __name__ == "__main__":
    # An isolated (-I) build does not put the builder's directory on sys.path.
    sys.path.insert(0, str(ROOT))
    main()
