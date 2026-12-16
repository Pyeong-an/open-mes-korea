"""Fixed synthetic study design. Generate a new test split before retuning a published model."""

from engine import STATIONS


KINDS = ("slow", "fast", "intermittent", "sudden")
SID = tuple(STATIONS)
# (first seed, independent histories per kind, 1-hour healthy blocks).
# The healthy blocks add extra idle periods, preserving at least an hour of active time.
SPLITS = {
    "fit": (1_000_000, 72, 3),
    "calibrate": (2_000_000, 60, 24),
    "test": (3_000_000, 120, 102),
}
MIN_LEAD = 10
MAX_FALSE_STARTS = 0
# 4/5 uptime, e.g. blocked conveyors. Other histories include short, irregularly
# positioned stops for material availability. The detector receives neither flag.
BLOCK_SECONDS = 4500
CALIBRATION_STEPS = 128


def cases(split):
    start, size, _ = SPLITS[split]
    for i, kind in enumerate(KINDS):
        for trial in range(size):
            yield start + i * 1000 + trial, SID[trial % len(SID)], kind


def blocks(split):
    start, _, count = SPLITS[split]
    for i in range(count):
        yield start + 10_000 + i, SID[i % len(SID)], "normal"


def active(seed, kind, tick):
    if kind == "normal":
        return (tick + seed) % 100 < 80
    return seed % 2 == 0 or (tick + seed) % 37 < 31
