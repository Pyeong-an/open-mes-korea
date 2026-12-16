"""A pixel-only washer inspection experiment with a synthetic overhead camera.

The camera, training pairs and test pairs use disjoint random seeds. The model
assumes a centred part of a known size and looks only for radial surface cracks.
"""

import base64
import json
import math
import random
import struct
import zlib
from functools import lru_cache
from statistics import fmean


SIZE = 96
CENTER = (SIZE - 1) / 2
DEMO_CRACKS = frozenset({17, 52, 88})
TRAIN = range(16)
HOLDOUT = range(32)


def render_washer(seed, cracked=False):
    """Simulate an 8-bit overhead camera, including machining marks and lighting."""
    rng = random.Random(seed)
    dx, dy = (CENTER + rng.uniform(-1.3, 1.3) for _ in range(2))
    inner, outer = rng.uniform(14, 15.5), rng.uniform(38, 39.5)
    angle = rng.uniform(0, math.tau)
    ux, uy = math.cos(angle), math.sin(angle)
    angle = rng.uniform(0, math.tau)
    lx, ly = math.cos(angle), math.sin(angle)
    exposure = rng.uniform(0.9, 1.08)
    width = rng.uniform(0.8, 1.4)
    path = [0.8 * math.sin(i * 0.67) + rng.uniform(-0.5, 0.5) for i in range(SIZE)]
    rings = [rng.uniform(-10, 10) for _ in range(2 * SIZE)]
    pixels = bytearray(SIZE * SIZE)
    noise = rng.uniform
    for i in range(SIZE * SIZE):
        x, y = i % SIZE - dx, i // SIZE - dy
        r = math.hypot(x, y)
        if inner <= r <= outer:
            light = (lx * x + ly * y) / r
            sheen = 2 * light ** 2 - 1
            grey = 155 + 32 * sheen + 37 * sheen ** 4 + 18 * light + rings[int(2 * r)]
            rim = min(outer - r, r - inner)
            if rim < 2.2:
                grey = 130 + 90 * (light if r > 27 else -light)
            elif rim < 2.8:
                grey += 39
            if cracked and x * ux + y * uy > 0:
                offset = y * ux - x * uy - path[int(r)]
                if abs(offset) < width:
                    grey *= 0.14
                elif width < offset < width + 1:
                    grey += 45
        else:
            grey = 48 + (i // SIZE % 3) * 2 - r / 4
            if inner <= math.hypot(x - 1, y - 3) <= outer:
                grey *= 0.45
        value = int(grey * exposure + noise(-6, 6))
        pixels[i] = value if 0 <= value <= 255 else (255 if value > 255 else 0)
    return bytes(pixels)


def _point(angle, radius):
    return (round(CENTER + radius * math.cos(angle)),
            round(CENTER + radius * math.sin(angle)))


# The 144 radial scan lines stay inside the face, away from both bevels.
_ANGLES = tuple(i * math.tau / 144 for i in range(144))
_RAYS = tuple(tuple(y * SIZE + x for x, y in (_point(a, r) for r in range(20, 34)))
              for a in _ANGLES)


def _features(pixels):
    """Locate a dark radial trace by comparing it to neighbouring surface strips."""
    if len(pixels) != SIZE * SIZE:
        raise ValueError("expected a 96 x 96 grayscale frame")
    means = [(sum(pixels[j] for j in ray[:7]) / 7, sum(pixels[j] for j in ray[7:]) / 7)
             for ray in _RAYS]
    candidates = []
    for i, centre in enumerate(means):
        left, right = means[i - 4], means[(i + 4) % len(means)]
        # A continuous crack is darker on both the inner and outer tracks.
        a, b = ((lo + hi) / 2 - mid for lo, hi, mid in zip(left, right, centre))
        candidates.append(((a + b) / 2, min(a, b), _ANGLES[i]))
    strength, continuity, angle = max(candidates)
    return (strength, continuity), angle


@lru_cache(maxsize=1)
def _centroids():
    """Fit both classes from labelled pairs with identical sensor conditions."""
    def fit(cracked):
        rows = [_features(render_washer(f"train/{i}", cracked))[0] for i in TRAIN]
        return tuple(map(fmean, zip(*rows)))

    return fit(False), fit(True)


def classify(pixels):
    """Accept only grayscale pixels. The score is a relative distance, not a probability."""
    vector, angle = _features(pixels)
    good, bad = (math.dist(vector, centre) for centre in _centroids())
    score = round(100 * good / (good + bad))
    rejected = score >= 50
    box = None
    if rejected:
        x1, y1 = _point(angle, 14)
        x2, y2 = _point(angle, 40)
        box = [min(x1, x2) - 5, min(y1, y2) - 5, abs(x2 - x1) + 11, abs(y2 - y1) + 11]
    return dict(score=score, rejected=rejected, box=box,
                reason="방사형 균열 감지" if rejected else "균열 미검출")


_LEVELS = bytes(v // 4 for v in range(256))


def _thumbnail(pixels, box):
    """Small indexed PNG with a red inspection overlay applied only after inference."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    palette = bytes(v for v in range(0, 256, 4) for _ in range(3)) + bytes([247, 53, 32])
    image = bytearray(pixels.translate(_LEVELS))
    if box:
        x, y, w, h = box
        for row in range(h):
            for col in range(w):
                if min(row, col, h - 1 - row, w - 1 - col) < 2:
                    image[(y + row) * SIZE + x + col] = 64
    rows = b"".join(b"\0" + image[y:y + SIZE] for y in range(0, len(image), SIZE))
    header = struct.pack(">IIBBBBB", SIZE, SIZE, 8, 3, 0, 0, 0)
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"PLTE", palette)
           + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))
    return png


def inspect_piece(index: int, *, binary=False):
    """The demo schedule affects image generation only."""
    if type(index) is not int or index < 1:
        raise ValueError("piece indices start at 1")
    pixels = render_washer(f"line/{index}", index in DEMO_CRACKS)
    result = classify(pixels)
    png = _thumbnail(pixels, result["box"])
    image = png if binary else "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    return dict(index=index, **result, image=image)


def evaluate_vision():
    """Paired holdout from the same synthetic renderer. No physical camera data."""
    true_positives = false_positives = 0
    for i in HOLDOUT:
        true_positives += classify(render_washer(f"test/{i}", True))["rejected"]
        false_positives += classify(render_washer(f"test/{i}", False))["rejected"]
    return dict(synthetic=True, training_samples=2 * len(TRAIN),
                held_out_samples=2 * len(HOLDOUT), true_positives=true_positives,
                false_positives=false_positives, true_negatives=len(HOLDOUT) - false_positives,
                false_negatives=len(HOLDOUT) - true_positives)


if __name__ == "__main__":
    print(json.dumps(evaluate_vision(), indent=2))
