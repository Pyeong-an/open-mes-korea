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
from operator import itemgetter
from statistics import fmean


SIZE = 96
CENTER = (SIZE - 1) / 2
DEMO_CRACKS = frozenset({17, 52, 88})
TRAIN = range(16)
HOLDOUT = range(32)


def render_washer(seed, cracked=False, *, _scan_only=False):
    """Simulate an 8-bit overhead camera, including machining marks and lighting.

    Internal classification can request only the exact pixels read by _features.
    Always use the full frame (the default) for display or export.
    """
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
    draw, hypot = rng.random, math.hypot
    columns = [(x, lx * x, ux * x, uy * x) for x in (j - dx for j in range(SIZE))]
    # The shadow centre is offset by (1, 3). By the triangle inequality,
    # only pixels within sqrt(10) of a rim can cross it. The opposite rim
    # is always too far away, so only one bound needs to be tested.
    shadow_inner, shadow_outer = inner - 3.17, outer + 3.17
    rows = _SCAN_ROWS if _scan_only else _FULL_ROWS
    for row, indices in enumerate(rows):
        if not indices:
            for _ in range(SIZE):
                draw()
            continue
        y = row - dy
        ly_y, ux_y, uy_y = ly * y, ux * y, uy * y
        background = 48.0 + row % 3 * 2
        base = row * SIZE
        # Consume even the skipped noise draws to preserve the exact row-major stream.
        draws = [draw() for _ in range(SIZE)] if _scan_only else None
        for col in indices:
            x, lx_x, ux_x, uy_x = columns[col]
            r = hypot(x, y)
            if r < inner:
                grey = background - r * 0.25
                if r > shadow_inner and hypot(x - 1.0, y - 3.0) >= inner:
                    grey *= 0.45
            elif r > outer:
                grey = background - r * 0.25
                if r < shadow_outer and hypot(x - 1.0, y - 3.0) <= outer:
                    grey *= 0.45
            else:
                light = (lx_x + ly_y) / r
                # Only the nearest 2.8 pixels of either rim need special shading.
                rim = outer - r if r > 27 else r - inner
                if rim < 2.2:
                    grey = 130.0 + 90.0 * (light if r > 27 else -light)
                else:
                    sheen = 2.0 * (light * light) - 1.0
                    square = sheen * sheen
                    grey = 155.0 + 32.0 * sheen + 37.0 * (square * square) + 18.0 * light + rings[int(2.0 * r)]
                    if rim < 2.8:
                        grey += 39.0
                if cracked and ux_x + uy_y > 0.0:
                    offset = ux_y - uy_x - path[int(r)]
                    if abs(offset) < width:
                        grey *= 0.14
                    elif width < offset < width + 1.0:
                        grey += 45.0
            noise = draws[col] if _scan_only else draw()
            value = int(grey * exposure + (-6.0 + 12.0 * noise))
            pixels[base + col] = 255 if value > 255 else (0 if value < 0 else value)
    return bytes(pixels)


def _point(angle, radius):
    return (round(CENTER + radius * math.cos(angle)),
            round(CENTER + radius * math.sin(angle)))


# The 144 radial scan lines stay inside the face, away from both bevels.
_ANGLES = tuple(i * math.tau / 144 for i in range(144))
_FULL_ROWS = (range(SIZE),) * SIZE


class _Rays:
    """Regenerate radial coordinates on demand, without a second index table."""

    __slots__ = ()

    def __len__(self):
        return len(_ANGLES)

    def __getitem__(self, i):
        if isinstance(i, slice):
            return tuple(self)[i]
        angle = _ANGLES[i]
        return tuple(y * SIZE + x for x, y in (_point(angle, r) for r in range(20, 34)))


_RAYS = _Rays()


def _scan_tables():
    # A 180-degree rotation of row-major pixels is a byte reversal. Keep
    # getters for half the circle, plus exact exceptions for rounding ties.
    reverse = range(SIZE * SIZE - 1, -1, -1)
    half = len(_RAYS) // 2
    strips, corrections = [], []
    rows = [bytearray(SIZE) for _ in range(SIZE)]
    for i, ray in enumerate(_RAYS):
        for index in ray:
            row, col = divmod(index, SIZE)
            rows[row][col] = 1
        if i < half:
            strips.append((itemgetter(*ray[:7]), itemgetter(*ray[7:])))
        else:
            inner, outer = strips[i - half]
            if inner(reverse) + outer(reverse) != ray:
                corrections.append((i, itemgetter(*ray[:7]), itemgetter(*ray[7:])))
    columns = tuple(bytes(i for i, present in enumerate(row) if present) for row in rows)
    return columns, tuple(strips), tuple(corrections)


_SCAN_ROWS, _STRIPS, _CORRECTIONS = _scan_tables()


def _features(pixels):
    """Locate a dark radial trace by comparing it to neighbouring surface strips."""
    if not isinstance(pixels, (bytes, bytearray)):
        if isinstance(pixels, (list, tuple)):
            if len(pixels) != SIZE * SIZE or not all(type(v) is int and 0 <= v <= 255 for v in pixels):
                raise ValueError("expected 8-bit grayscale pixels")
        else:
            try:
                pixels = memoryview(pixels)
            except TypeError:
                raise ValueError("expected 8-bit grayscale pixels") from None
            if pixels.ndim != 1 or pixels.format != "B":
                raise ValueError("expected 8-bit grayscale pixels")
    if len(pixels) != SIZE * SIZE:
        raise ValueError("expected a 96 x 96 grayscale frame")
    means = [(sum(inner(frame)) / 7, sum(outer(frame)) / 7)
             for frame in (pixels, pixels[::-1]) for inner, outer in _STRIPS]
    for i, inner, outer in _CORRECTIONS:
        means[i] = (sum(inner(pixels)) / 7, sum(outer(pixels)) / 7)
    # A continuous crack is darker on both the inner and outer tracks.
    best = (-math.inf, -math.inf, 0.0)
    count = len(means)
    for i, angle in enumerate(_ANGLES):
        left, right = means[i - 4], means[i + 4 - count]
        a = (left[0] + right[0]) / 2 - means[i][0]
        b = (left[1] + right[1]) / 2 - means[i][1]
        strength = (a + b) / 2
        if strength >= best[0]:
            candidate = (strength, min(a, b), angle)
            if candidate > best:
                best = candidate
    strength, continuity, angle = best
    return (strength, continuity), angle


@lru_cache(maxsize=1)
def _centroids():
    """Fit both classes from labelled pairs with identical sensor conditions."""
    def fit(cracked):
        rows = [_features(render_washer(f"train/{i}", cracked, _scan_only=True))[0]
                for i in TRAIN]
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


def _chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


_PALETTE = bytes(v for v in range(0, 256, 4) for _ in range(3)) + bytes([247, 53, 32])
_HEADER = struct.pack(">IIBBBBB", SIZE, SIZE, 8, 3, 0, 0, 0)
_PNG_START = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", _HEADER) + _chunk(b"PLTE", _PALETTE)
_PNG_END = _chunk(b"IEND", b"")


def _thumbnail(pixels, box):
    """Small indexed PNG with a red inspection overlay applied only after inference."""
    stride = SIZE + 1
    # Each scanline starts with a zero filter byte. Draw in this buffer directly.
    image = bytearray(stride * SIZE)
    for i in range(SIZE):
        image[i * stride + 1:(i + 1) * stride] = pixels[i * SIZE:(i + 1) * SIZE].translate(_LEVELS)
    if box:
        x, y, w, h = box
        stripe = bytes([64]) * w
        for row in range(h):
            start = (y + row) * stride + x + 1
            if w <= 4 or row < 2 or row >= h - 2:
                image[start:start + w] = stripe
            else:
                image[start:start + 2] = image[start + w - 2:start + w] = stripe[:2]
    # A 2 KiB history covers 21 nearby rows of this small camera image.
    encoder = zlib.compressobj(wbits=11, memLevel=5)
    return _PNG_START + _chunk(b"IDAT", encoder.compress(image) + encoder.flush()) + _PNG_END


def inspection_image(piece):
    """Rebuild a synthetic image with the original inspection overlay."""
    index = piece["index"]
    pixels = render_washer(f"line/{index}", index in DEMO_CRACKS)
    return _thumbnail(pixels, piece["box"] if "box" in piece else classify(pixels)["box"])


def inspect_piece(index: int, *, binary=False, preview=True):
    """The demo schedule affects image generation only."""
    if type(index) is not int or index < 1:
        raise ValueError("piece indices start at 1")
    pixels = render_washer(f"line/{index}", index in DEMO_CRACKS, _scan_only=not preview)
    piece = dict(index=index, **classify(pixels))
    if not preview and not piece["rejected"]:
        return piece
    png = _thumbnail(pixels, piece["box"]) if preview else inspection_image(piece)
    image = png if binary else "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    piece["image"] = image
    return piece


def evaluate_vision():
    """Paired holdout from the same synthetic renderer. No physical camera data."""
    true_positives = false_positives = 0
    for i in HOLDOUT:
        true_positives += classify(render_washer(f"test/{i}", True, _scan_only=True))["rejected"]
        false_positives += classify(render_washer(f"test/{i}", False, _scan_only=True))["rejected"]
    return dict(synthetic=True, training_samples=2 * len(TRAIN),
                held_out_samples=2 * len(HOLDOUT), true_positives=true_positives,
                false_positives=false_positives, true_negatives=len(HOLDOUT) - false_positives,
                false_negatives=len(HOLDOUT) - true_positives)


if __name__ == "__main__":
    print(json.dumps(evaluate_vision(), indent=2))
