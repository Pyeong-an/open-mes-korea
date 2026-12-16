"""Accelerated synthetic degradation for blinded experiments. No classifier input."""

import random

from engine import STATIONS, _Drive


KINDS = ("normal", "slow", "fast", "intermittent", "sudden")
LIMIT = 1.25


class Machine:
    """Mechanics and metrology have independent random streams.

    A fault challenge starts on a fixed calendar. Replacing a damaged part
    removes the active challenge, never a later one. Calling step during an
    intervention still consumes exactly one measurement's worth of noise.
    """

    def __init__(self, seed, station, kind):
        if kind not in KINDS:
            raise ValueError("unknown challenge")
        self.drive = _Drive(STATIONS[station][1], f"meter/{station}/{seed}")
        self.kind = kind
        rng = random.Random(f"damage/{station}/{seed}")
        self.onset = rng.randint(42, 85) if kind != "normal" else None
        bounds = {"slow": (55, 76), "fast": (32, 43), "intermittent": (51, 65)}
        self.rate = LIMIT / rng.randint(*bounds.get(kind, (1, 1)))
        self.period = rng.randint(7, 12)
        self.tick = self.cleared = 0
        self.wear = 0.0
        self.failed = False

    def repair(self):
        self.cleared = self.tick
        self.wear = 0.0
        self.failed = False

    def step(self, running=True, isolated=False, metered=True, loads=None):
        self.tick += 1
        if not isolated and self.onset and self.cleared < self.onset <= self.tick and not self.failed:
            if self.kind == "sudden":
                self.wear = LIMIT
            else:
                # Load history affects damage. Bursts represent intermittent
                # contact. Neither onset nor damage is a measurement channel.
                factor = 1 + 0.42 * (self.drive.heat - 0.65) if running else 0.14
                if self.kind == "intermittent":
                    pos = (self.tick - self.onset) % (2 * self.period)
                    factor *= 0.16 if pos < self.period else 1.84
                self.wear += self.rate * factor
            self.failed = self.wear >= LIMIT
        if metered:
            return self.drive.measure(self.tick, running and not self.failed, self.wear)
        load = loads[self.tick-1] if loads is not None else self.drive.load(self.tick)
        self.drive.heat += ((load if running and not self.failed else 0.08) - self.drive.heat) / 25
