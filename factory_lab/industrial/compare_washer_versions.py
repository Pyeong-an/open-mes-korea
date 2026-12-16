"""Check whether the earlier CSEM-MISD washer archive adds any independent views."""

import argparse
from collections import Counter
from hashlib import md5, sha256
from pathlib import Path
import re
import tarfile


OLD = "9097ae81e3ef62b778470b79902552f8"
NEW = "fb7149e17d4a7f723bc34858fef683bc"
VIEW = re.compile(r"Washer/(Train|Test)/(\d{3})/washer_\2_([1-9](?:0[1-9]|1[0-2]))\.png")


def inventory(path, expected):
    check = md5(usedforsecurity=False)
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1 << 20), b""):
            check.update(chunk)
    if check.hexdigest() != expected:
        raise ValueError(f"Archive does not match publisher checksum {expected}")
    views = {}
    with tarfile.open(path, "r|gz", bufsize=1 << 20) as archive:
        for item in archive:
            match = VIEW.fullmatch(item.name)
            if not match or not item.isfile():
                continue
            key = match.groups()
            if key in views:
                raise ValueError("Duplicate view")
            with archive.extractfile(item) as source:
                views[key] = sha256(source.read()).digest()
    return views


def compare(old, new):
    counts = Counter(key[:2] for key in new)
    if (old.keys() != new.keys() or set(counts.values()) != {108} or
            Counter(split for split, _ in counts) != {"Train": 32, "Test": 18}):
        raise ValueError("Unexpected part or view inventory")

    def per_part(views):
        return Counter((split, part, digest) for (split, part, _), digest in views.items())

    train = {v for k, v in new.items() if k[0] == "Train"}
    test = {v for k, v in new.items() if k[0] == "Test"}
    print("Parts: 32 train, 18 test, 108 light directions per part")
    print("Distinct photos in train, test, shared between splits:", len(train), len(test), len(train & test))
    print("Unmatched earlier views within each part:", sum((per_part(old) - per_part(new)).values()))
    print("Different photos under the same light ID:", sum(old[k] != new[k] for k in old))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("v01", type=Path)
    parser.add_argument("v02", type=Path)
    args = parser.parse_args()
    compare(inventory(args.v01, OLD), inventory(args.v02, NEW))
