"""Offline response of the unchanged synthetic washer model on CSEM-MISD Test."""

import argparse
from hashlib import md5
import json
from pathlib import Path
import re
import sys
import tarfile

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import vision


SOURCE = "https://zenodo.org/records/7410513"
MD5 = "fb7149e17d4a7f723bc34858fef683bc"
IMAGE = re.compile(r"Washer/Test/(\d{3})/washer_\1_([1-9](?:0[1-9]|1[0-2]))\.png")
LIGHTS = tuple(f"{e}{a:02d}" for e in range(1, 10) for a in range(1, 13))


def verify_archive(path):
    # Compare the publisher's checksum before decoding any untrusted image data.
    digest = md5(usedforsecurity=False)
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    if digest.hexdigest() != MD5:
        raise ValueError("Expected CSEM-MISD v0.2.0 washer.tar.gz. See WASHERS.md.")


def predictions(archive):
    by_part = {}
    for member in archive:
        match = IMAGE.fullmatch(member.name)
        if not match or not member.isfile():
            continue
        part, light = match.groups()
        views = by_part.setdefault(part, {})
        if light in views:
            raise ValueError(f"Duplicate view {member.name}")
        with archive.extractfile(member) as stream:
            frame = cv2.imdecode(np.frombuffer(stream.read(), np.uint8), cv2.IMREAD_UNCHANGED)
        if frame is None or frame.shape != (512, 512) or frame.dtype != np.uint8:
            raise ValueError(f"Invalid camera frame {member.name}")
        side = vision.SIZE
        pixels = cv2.resize(frame, (side, side), interpolation=cv2.INTER_AREA)
        views[light] = vision.classify(pixels.tobytes())["rejected"]
    return by_part


def summarize(by_part):
    expected = set(LIGHTS)
    if len(by_part) != 38 or any(views.keys() != expected for views in by_part.values()):
        raise ValueError("Expected 38 test washers with 108 distinct lights each")
    parts = list(by_part.values())
    rejected = {light: sum(part[light] for part in parts) for light in LIGHTS}
    counts = [sum(part.values()) for part in parts]
    return dict(dataset="CSEM-MISD v0.2.0", source=SOURCE, md5=MD5,
                license="CC BY-NC-ND 4.0", split="Test", unit="washer",
                defective_parts=len(parts), intact_parts=0, views_per_part=len(LIGHTS),
                rejected_at_501=rejected["501"], never_rejected=counts.count(0),
                always_rejected=counts.count(len(LIGHTS)),
                decision_changes=sum(0 < n < len(LIGHTS) for n in counts),
                rejected_parts_per_light=rejected)


def evaluate(path):
    verify_archive(path)
    cv2.setNumThreads(1)
    with tarfile.open(path, "r|gz", bufsize=1 << 20) as archive:
        return summarize(predictions(archive))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = json.dumps(evaluate(args.archive), indent=2) + "\n"
    if args.output:
        args.output.write_text(report, encoding="utf-8")
    print(report, end="")
