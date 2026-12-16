"""Measure the unchanged synthetic washer model on both CSEM-MISD archive splits."""

import argparse
from hashlib import md5
import json
from pathlib import Path
import re
import sys
import tarfile
from urllib.request import Request, urlopen

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import vision


SOURCE = "https://zenodo.org/records/7410513"
MD5 = "fb7149e17d4a7f723bc34858fef683bc"
ARCHIVE_SIZE = 888099661
IMAGE = re.compile(r"Washer/(Test|Train)/(\d{3})/washer_\2_([1-9](?:0[1-9]|1[0-2]))\.png")
LIGHTS = tuple(f"{e}{a:02d}" for e in range(1, 10) for a in range(1, 13))
EXPECTED = {"Test": 18, "Train": 32}  # Counts in the MD5-pinned file, not the catalog.


def verify_archive(path):
    # Compare the publisher's checksum before decoding any untrusted image data.
    digest = md5(usedforsecurity=False)
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    if digest.hexdigest() != MD5:
        raise ValueError("Expected CSEM-MISD v0.2.0 washer.tar.gz. See WASHERS.md.")


def fetch(path):
    """Resume the single official research archive without extracting any images."""
    if path.exists():
        return  # evaluate() always checks the digest, even for an existing file.
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    size = part.stat().st_size if part.exists() else 0
    while size < ARCHIVE_SIZE:
        end = min(size + (16 << 20), ARCHIVE_SIZE) - 1
        req = Request(SOURCE + "/files/washer.tar.gz?download=1",
                      headers={"Range": f"bytes={size}-{end}", "Accept-Encoding": "identity"})
        with urlopen(req, timeout=120) as response:
            if response.status != 206 or response.headers.get("Content-Range") != (
                    f"bytes {size}-{end}/{ARCHIVE_SIZE}"):
                raise ValueError("Unexpected range response. Download manually from Zenodo.")
            with part.open("ab") as dest:
                while size <= end:
                    block = response.read(min(1 << 20, end + 1 - size))
                    if not block:
                        raise ValueError("Interrupted download. Repeat the command to continue.")
                    dest.write(block)
                    size += len(block)
        print(f"{size:,} / {ARCHIVE_SIZE:,} bytes", file=sys.stderr)
    verify_archive(part)
    if path.exists():
        raise FileExistsError(path)
    part.rename(path)


def predictions(archive, *, both=False, peaks=None):
    groups = {split: {} for split in EXPECTED}
    for member in archive:
        match = IMAGE.fullmatch(member.name)
        if not match or not member.isfile():
            continue
        split, part, light = match.groups()
        if split == "Train" and not both:
            continue
        views = groups[split].setdefault(part, {})
        if light in views:
            raise ValueError(f"Duplicate view {member.name}")
        with archive.extractfile(member) as stream:
            frame = cv2.imdecode(np.frombuffer(stream.read(), np.uint8), cv2.IMREAD_UNCHANGED)
        if frame is None or frame.shape != (512, 512) or frame.dtype != np.uint8:
            raise ValueError(f"Invalid camera frame {member.name}")
        side = vision.SIZE
        pixels = cv2.resize(frame, (side, side), interpolation=cv2.INTER_AREA)
        decision = vision.classify(pixels.tobytes())
        views[light] = decision["rejected"]
        if peaks is not None:
            scores = peaks.setdefault(split, {})
            scores[light] = max(scores.get(light, 0), decision["score"])
    if groups["Test"].keys() & groups["Train"].keys():
        raise ValueError("Part appears in both splits")
    return groups if both else groups["Test"]


def summarize(by_part, split="Test"):
    expected = set(LIGHTS)
    if len(by_part) != EXPECTED[split] or any(views.keys() != expected for views in by_part.values()):
        raise ValueError(f"Expected {EXPECTED[split]} {split} washers with 108 distinct lights each")
    parts = list(by_part.values())
    rejected = {light: sum(part[light] for part in parts) for light in LIGHTS}
    counts = [sum(part.values()) for part in parts]
    return dict(dataset="CSEM-MISD v0.2.0", source=SOURCE, md5=MD5,
                license="CC BY-NC-ND 4.0", split=split, unit="washer",
                defective_parts=len(parts), intact_parts=0, views_per_part=len(LIGHTS),
                images=len(parts)*len(LIGHTS), rejected_images=sum(counts),
                rejected_at_501=rejected["501"], never_rejected=counts.count(0),
                always_rejected=counts.count(len(LIGHTS)),
                decision_changes=sum(0 < n < len(LIGHTS) for n in counts),
                rejected_parts_per_light=rejected)


def evaluate(path):
    verify_archive(path)
    cv2.setNumThreads(1)
    peaks = {}
    with tarfile.open(path, "r|gz", bufsize=1 << 20) as archive:
        groups = predictions(archive, both=True, peaks=peaks)
    result = summarize(groups["Test"])
    result["supplement"] = summarize(groups["Train"], "Train")
    for row in (result, result["supplement"]):
        row["max_score_per_light"] = {light: peaks[row["split"]][light] for light in LIGHTS}
    result["catalog_test_parts"] = 38
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--download", action="store_true", help="Resume the official archive in a .part file")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--output", type=Path)
    target.add_argument("--check", type=Path, help="Compare every result with a saved JSON report")
    args = parser.parse_args()
    if args.download:
        fetch(args.archive)
    result = evaluate(args.archive)
    if args.check:
        if result != json.loads(args.check.read_text(encoding="utf-8")):
            raise SystemExit("Result differs from saved report")
        print("PASS 18 test and 32 supplementary washers, 108 light directions, full report matched")
        raise SystemExit(0)
    report = json.dumps(result, indent=2) + "\n"
    if args.output:
        if args.output.resolve() == args.archive.resolve():
            parser.error("Select a different file for the output")
        args.output.write_text(report, encoding="utf-8")
    print(report, end="")
