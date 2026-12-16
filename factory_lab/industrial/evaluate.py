"""Offline, image-level transfer check on the original fine-label KolektorSDD ZIP."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from zipfile import ZipFile

import cv2
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import vision


SOURCE = "https://www.vicos.si/resources/kolektorsdd/"
SHA256 = "65dc621693418585de9c4467d1340ea7958a6181816f0dc2883a1e8b61f9d4dc"
NAME = re.compile(r"kos(\d{2})/Part\d+\.jpg")


def verify_archive(path):
    checksum = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(block)
    if checksum.hexdigest() != SHA256:
        raise ValueError("Expected the published fine-annotation KolektorSDD.zip. See README.")


def decode(archive, name):
    raw = np.frombuffer(archive.read(name), np.uint8)
    pixels = cv2.imdecode(raw, cv2.IMREAD_GRAYSCALE)
    if pixels is None:
        raise ValueError(f"Cannot decode {name}")
    return pixels


def frames(path):
    verify_archive(path)
    with ZipFile(path) as archive:
        for name in sorted(archive.namelist()):
            match = NAME.fullmatch(name)
            if not match:
                continue
            pixels = decode(archive, name)
            mask = decode(archive, name[:-4] + "_label.bmp")
            if pixels.shape != mask.shape:
                raise ValueError(f"Mismatched frame and mask for {name}")
            # A defect may be visible in only one of an item's eight views.
            yield int(match[1]), pixels, bool(mask.any())


def washer_prediction(image):
    resized = cv2.resize(image, (vision.SIZE, vision.SIZE), interpolation=cv2.INTER_AREA)
    return vision.classify(resized.tobytes())["rejected"]


def surface_features(image):
    """Detect long, thin dark ridges on this flat product. No filenames or masks."""
    half = cv2.resize(image, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
    plane = cv2.GaussianBlur(half, (3, 3), 0.7).astype(np.float32)[:, 5:-5]
    features = []
    for offset in (3, 6):
        # Require contrast against *both* sides to suppress steps in brightness.
        upper, lower = plane[:-2 * offset], plane[2 * offset:]
        ridge = np.maximum(0, np.minimum(upper, lower) - plane[offset:-offset])
        # Allow a curved crack to drift across rows as it crosses the view.
        for width, height in ((12, 5), (32, 11), (56, 21)):
            strip = cv2.dilate(ridge, np.ones((height, 1), np.uint8))
            response = cv2.blur(strip, (width, 1))[:, width // 2:-width // 2]
            peak = float(response.max())
            features.extend((peak, (peak - response.mean()) / (response.std() + 1)))
    return features


def folds(items):
    """Ten physical items per fold. All views of an item travel together."""
    for start in range(1, 51, 10):
        test = (items >= start) & (items < start + 10)
        yield ~test, test


def cross_validate(features, labels, items):
    predictions = np.empty(len(labels), dtype=bool)
    for train, test in folds(items):
        model = make_pipeline(
            StandardScaler(),
            LogisticRegression(C=0.25, class_weight="balanced", solver="liblinear", random_state=7),
        )
        model.fit(features[train], labels[train])
        predictions[test] = model.predict(features[test])
    return predictions


def metrics(truth, prediction):
    def ratio(n, d):
        return round(n / d, 4) if d else None

    tp, fp, tn, fn = [int(x.sum()) for x in
                      (truth & prediction, ~truth & prediction,
                       ~truth & ~prediction, truth & ~prediction)]
    return dict(tp=tp, fp=fp, tn=tn, fn=fn, precision=ratio(tp, tp + fp),
                recall=ratio(tp, tp + fn), f1=ratio(2 * tp, 2 * tp + fp + fn))


def evaluate(path):
    cv2.setNumThreads(1)
    data = [(item, label, washer_prediction(image), surface_features(image))
            for item, image, label in frames(path)]
    items, truth, washer, features = map(np.asarray, zip(*data))
    if len(data) != 399 or truth.sum() != 52 or set(items) != set(range(1, 51)):
        raise ValueError("Unexpected image, mask or product counts")
    surface = cross_validate(features, truth, items)

    def summary(selection):
        labels = truth[selection]
        return dict(items=len(set(items[selection])), images=len(labels),
                    positive=int(labels.sum()), negative=int((~labels).sum()),
                    models={"washer": metrics(labels, washer[selection]),
                            "surface": metrics(labels, surface[selection])})

    return dict(dataset="KolektorSDD", source=SOURCE, sha256=SHA256,
                license="CC BY-NC-SA 4.0", paper="https://doi.org/10.1007/s10845-019-01476-x",
                unit="image", folds=5, **summary(items > 0),
                # Only items 1–10 were examined when choosing features. Exclude
                # those from this second summary, even though fits are group-aware.
                unseen_at_design=summary(items > 10))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--output", type=Path, help="Write aggregate JSON without images or model weights")
    args = parser.parse_args()
    report = json.dumps(evaluate(args.archive), indent=2) + "\n"
    if args.output:
        args.output.write_text(report, encoding="utf-8")
    print(report, end="")
