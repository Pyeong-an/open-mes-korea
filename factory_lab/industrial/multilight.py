"""Offline CSEM-MISD surface candidate ranking. No image extraction or model export."""

import argparse
from hashlib import md5, sha256
import json
from pathlib import Path
import re
import tarfile

import cv2
import numpy as np


MD5 = "fb7149e17d4a7f723bc34858fef683bc"
MEMBER = re.compile(r"Washer/(Train|Test)/(\d{3})/washer_\2_(segmentation|mask|\d{3})\.png")
LIGHTS = tuple(f"{e}{a:02d}" for e in range(1, 10) for a in range(1, 13))
FIELDS = set(LIGHTS) | {"segmentation", "mask"}
SIDE = 128
BLOCK = 4
METHODS = ("single_501", "multi_108")
CONFLICT = {"062", "067"}  # Same 108 images, different annotations in the pinned archive.


def verify(path):
    digest = md5(usedforsecurity=False)
    with path.open("rb") as stream:
        for data in iter(lambda: stream.read(1 << 20), b""):
            digest.update(data)
    if digest.hexdigest() != MD5:
        raise ValueError("Expected the original CSEM-MISD v0.2.0 washer.tar.gz")


def parts(archive):
    """Read one part at a time. The pinned archive groups Train before Test."""
    last, fields, seen = None, {}, set()
    conflicts = {}
    for member in archive:
        match = MEMBER.fullmatch(member.name)
        if not match or not member.isfile():
            continue
        split, number, field = match.groups()
        if last != (split, number):
            if last is not None:
                if fields.keys() != FIELDS:
                    raise ValueError("Missing image or mask")
                yield last[0], last[1], fields
            if number in seen:
                raise ValueError("Repeated part identifier")
            seen.add(number)
            last, fields = (split, number), {}
        if field not in FIELDS or field in fields:
            raise ValueError("Unknown or duplicate image")
        with archive.extractfile(member) as source:
            raw = source.read()
            image = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_UNCHANGED)
        if image is None or image.shape != (512, 512) or image.dtype != np.uint8:
            raise ValueError("Invalid frame")
        if split == "Train" and number in CONFLICT:
            conflicts.setdefault(number, {})[field] = sha256(image >= 128 if field == "mask" else raw).digest()
        if field in LIGHTS:
            image = cv2.resize(image, (SIDE, SIDE), interpolation=cv2.INTER_AREA)
        fields[field] = image
    if fields.keys() != FIELDS:
        raise ValueError("Incomplete final part")
    check_conflict(conflicts)
    yield last[0], last[1], fields


def check_conflict(conflicts):
    if conflicts.keys() != CONFLICT:
        raise ValueError("Expected both copies of the training part")
    a, b = conflicts.values()
    if a["mask"] == b["mask"] or any(a[k] != b[k] for k in FIELDS - {"mask"}):
        raise ValueError("Duplicate training views or mismatched annotation no longer reproduced")


def counts(segmentation, mask):
    """A score covers a 4x4 tile. Retain the original ROI and positive pixel counts."""
    def total(a):
        return a.reshape(SIDE, BLOCK, SIDE, BLOCK).sum(axis=(1, 3), dtype=np.int64).ravel()

    region = segmentation >= 128
    defects = mask >= 128
    return total(region), total(region & defects), int((~region & defects).sum())


def features(fields, lights):
    """No masks enter the feature maps. Average local contrast across light directions."""
    sums = np.zeros((SIDE, SIDE, 5), dtype=np.float64)
    for key in lights:
        x = np.log1p(fields[key].astype(np.float32))
        fine = np.abs(x - cv2.GaussianBlur(x, (0, 0), 1.5))
        coarse = np.abs(x - cv2.GaussianBlur(x, (0, 0), 4.0))
        sums += np.stack((x, x*x, fine, fine*fine, coarse), axis=-1)
    means = sums / len(lights)
    context = cv2.GaussianBlur(means, (0, 0), 1.0)
    return np.concatenate((means, context), axis=-1).reshape(SIDE * SIDE, 10)


class Discriminant:
    """Equal part weight within each class. Store only first and second moments."""
    def __init__(self):
        self.parts = 0
        self.means = np.zeros((2, 10))
        self.second = np.zeros((2, 10, 10))

    def add(self, data, region, positives):
        for i, weights in enumerate((region - positives, positives)):
            if weights.sum() <= 0:
                raise ValueError("Training washer must contain both background and defect pixels")
            weighted = data * (weights / weights.sum())[:, None]
            self.means[i] += weighted.sum(axis=0)
            self.second[i] += data.T @ weighted
        self.parts += 1

    def freeze(self):
        if not self.parts:
            raise ValueError("No training parts")
        means = self.means / self.parts
        within = (self.second.sum(axis=0) / self.parts - means.T @ means) / 2
        # Shrink correlations by 10% to stabilize the two spatial scales.
        regularized = 0.9 * within + 0.1 * np.diag(np.maximum(np.diag(within), 1e-10))
        return np.linalg.solve(regularized, means[1] - means[0])


def metrics(scores, region, positives):
    """Non-interpolated pixel AP with tied scores grouped at one threshold."""
    keep = region > 0
    order = np.flatnonzero(keep)[np.argsort(-scores[keep], kind="stable")]
    total = int(positives.sum())
    if not total or not np.isfinite(scores).all():
        raise ValueError("Missing defects or non-finite scores")
    last = np.r_[np.diff(scores[order]) != 0, True]
    pixels = region[order].cumsum()[last]
    hits = positives[order].cumsum()[last]
    precision = hits / pixels
    ap = np.diff(hits, prepend=0) @ precision / total
    k = np.searchsorted(pixels, region.sum() * 0.01)
    return dict(ap=float(ap), recall=float(hits[k]/total), precision=float(precision[k]),
                area=float(pixels[k]/pixels[-1]), prevalence=float(total/pixels[-1]))


def report(results):
    summary = {}
    for i, name in enumerate(METHODS):
        summary[name] = {key: round(float(np.mean([pair[i][key] for pair in results])), 6)
                         for key in results[0][i]}
    return dict(macro=summary, multi_ap_wins=sum(b["ap"] > a["ap"] for a, b in results),
                multi_ap_ties=sum(b["ap"] == a["ap"] for a, b in results))


def evaluate(path):
    verify(path)
    cv2.setNumThreads(1)
    models = [Discriminant(), Discriminant()]
    filtered = [Discriminant(), Discriminant()]
    weights = None
    results, sensitivity = [], []
    stats = {s: dict(parts=0, roi_pixels=0, positive_pixels=0, excluded_positive_pixels=0)
             for s in ("Train", "Test")}
    with tarfile.open(path, "r|gz", bufsize=1 << 20) as archive:
        for split, number, fields in parts(archive):
            if split == "Test" and weights is None:
                if stats["Train"]["parts"] != 32:
                    raise ValueError("Expected all 32 training parts before test")
                if any(model.parts != 30 for model in filtered):
                    raise ValueError("Unexpected training split after excluding conflicts")
                weights = [model.freeze() for model in models]
                filtered_weights = [model.freeze() for model in filtered]
            region, positives, excluded = counts(fields["segmentation"], fields["mask"])
            row = stats[split]
            row["parts"] += 1
            row["roi_pixels"] += int(region.sum())
            row["positive_pixels"] += int(positives.sum())
            row["excluded_positive_pixels"] += excluded
            pair, clean_pair = [], []
            for i, lights in enumerate((("501",), LIGHTS)):
                data = features(fields, lights)
                if split == "Train":
                    if weights is not None:
                        raise ValueError("Train data encountered after testing began")
                    models[i].add(data, region, positives)
                    if number not in CONFLICT:
                        filtered[i].add(data, region, positives)
                else:
                    pair.append(metrics(data @ weights[i], region, positives))
                    clean_pair.append(metrics(data @ filtered_weights[i], region, positives))
            if pair:
                results.append(pair)
                sensitivity.append(clean_pair)
    if len(results) != 18:
        raise ValueError("Expected 18 test parts")
    return dict(source="https://doi.org/10.5281/zenodo.7410513", md5=MD5,
                license="CC BY-NC-ND 4.0", side=SIDE, stats=stats, **report(results),
                sensitivity=dict(excluded_train=sorted(CONFLICT), train_parts=filtered[0].parts,
                                 **report(sensitivity)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--output", type=Path)
    group.add_argument("--check", type=Path)
    args = parser.parse_args()
    if args.output and args.output.resolve() == args.archive.resolve():
        parser.error("Choose a separate output")
    result = evaluate(args.archive)
    if args.check:
        if result != json.loads(args.check.read_text(encoding="utf-8")):
            raise SystemExit("Results differ from the reference")
        print("PASS: full per-part macro report matches")
    else:
        report = json.dumps(result, indent=2) + "\n"
        if args.output:
            args.output.write_text(report, encoding="utf-8", newline="\n")
        print(report, end="")
