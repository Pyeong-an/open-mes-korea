"""Evaluate a local good/ and crack/ folder. Return aggregate counts only."""

from hashlib import sha256
import json
from pathlib import Path
import sys
import zlib

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import vision


def linked(path):
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def read_frame(path):
    if linked(path) or not path.is_file() or path.suffix.lower() != ".png":
        raise ValueError("Expected PNG files only")
    raw = path.read_bytes()
    # OpenCV can silently accept a renamed JPEG, an incomplete PNG or the first
    # frame of an animation. Check the container and original colour type first.
    if (not raw.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
            or raw[24:26] != b"\x08\x00" or raw[16:20] != raw[20:24]
            or int.from_bytes(raw[16:20], "big") < vision.SIZE):
        raise ValueError("Expected a square grayscale 8-bit PNG of at least 96 pixels")
    offset = 8
    view = memoryview(raw)
    while offset < len(raw):
        size = int.from_bytes(raw[offset:offset + 4], "big")
        chunk = raw[offset + 4:offset + 8]
        end = offset + 8 + size
        if (end + 4 > len(raw) or chunk in (b"acTL", b"tRNS")
                or zlib.crc32(view[offset + 4:end]) != int.from_bytes(raw[end:end + 4], "big")):
            raise ValueError("Expected one complete, opaque PNG")
        offset = end + 4
        if chunk == b"IEND":
            if size or offset != len(raw):
                raise ValueError("Invalid or concatenated PNG")
            break
    else:
        raise ValueError("Incomplete PNG")
    frame = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_UNCHANGED)
    if (frame is None or frame.dtype != np.uint8 or frame.ndim != 2
            or frame.shape[0] != frame.shape[1] or frame.shape[0] < vision.SIZE):
        raise ValueError("Expected a square frame of at least 96 pixels")
    return frame


def evaluate(folder):
    if (folder.drive.startswith("\\\\") or linked(folder) or not folder.is_dir()
            or {entry.name for entry in folder.iterdir()} != {"good", "crack"}):
        raise ValueError("Expected only good/ and crack/")
    counts = dict(good=0, crack=0, tp=0, tn=0, fp=0, fn=0)
    seen = set()
    for label, reject, accept in (("good", "fp", "tn"), ("crack", "tp", "fn")):
        directory = folder / label
        if linked(directory) or not directory.is_dir():
            raise ValueError("Expected local directories")
        for path in directory.iterdir():
            frame = read_frame(path)
            digest = sha256(frame).digest()
            if digest in seen:
                raise ValueError("Repeated pixels")
            seen.add(digest)
            resized = cv2.resize(frame, (vision.SIZE, vision.SIZE), interpolation=cv2.INTER_AREA)
            rejected = vision.classify(resized.tobytes())["rejected"]
            counts[reject if rejected else accept] += 1
            counts[label] += 1
        if not counts[label]:
            raise ValueError("Both classes need samples")
    return counts


def main(args):
    if len(args) != 1:
        print("python local_washers.py <folder>", file=sys.stderr)
        return 2
    try:
        counts = evaluate(Path(args[0]))
    except (OSError, ValueError, cv2.error):
        print("Invalid input. Check both folders, PNG format and duplicates.", file=sys.stderr)
        return 1
    print(json.dumps(counts))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
