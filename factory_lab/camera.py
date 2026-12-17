"""Synthetic washer inspections and cycle-end samples for a configured line."""

if __package__:
    from . import vision
    from .engine import METRICS, STATIONS, _Drive, _Monitor
else:
    import vision
    from engine import METRICS, STATIONS, _Drive, _Monitor


_PROFILES = {"feed": "FEED-01", "press": "PRESS-02", "pack": "PACK-03"}


class Camera:
    def __init__(self, seed: int, stations: list[dict], gate: int):
        self.seed = seed
        self.gate_id = stations[gate]["id"]
        self.entries = []
        self.samples = []
        self._sensors = {}
        for i, station in enumerate(stations):
            profile = _PROFILES.get(station["kind"])
            if profile:
                sid = station["id"]
                drive = _Drive(STATIONS[profile][1], f"studio/{seed}/{sid}/{profile}")
                self._sensors[i] = sid, drive, _Monitor(profile)

    def _frame(self, serial, cracked, recheck, *, scan_only=False):
        seed = f"studio/{self.seed}/{serial}/{int(recheck)}"
        return vision.render_washer(seed, cracked, _scan_only=scan_only)

    def inspect(self, serial: int, tick: int, cracked: bool, recheck: bool = False) -> bool:
        """Use the simulated label for rendering and subsequent error counts only."""
        result = vision.classify(self._frame(serial, cracked, recheck, scan_only=True))
        self.entries.append(dict(serial=serial, tick=tick, station=self.gate_id,
                                 cracked=cracked, recheck=recheck, score=result["score"],
                                 rejected=result["rejected"]))
        return result["rejected"]

    def sample(self, i: int, ordinal: int, tick: int) -> None:
        """Take one simulated running sample per supported cycle end, without injected wear."""
        if i not in self._sensors:
            return
        sid, drive, monitor = self._sensors[i]
        row = drive.measure(tick, running=True)
        observation = monitor.observe(row)
        self.samples.append(dict(serial=ordinal, tick=tick, station=sid, **dict(zip(METRICS, row)),
                                 score=observation["score"], status=observation["status"]))

    def report(self, *, copy=True) -> dict:
        """Return isolated records unless a synchronous reader holds the plant lock."""
        return dict(inspections=[entry.copy() for entry in self.entries] if copy else self.entries,
                    samples=[sample.copy() for sample in self.samples] if copy else self.samples,
                    false_positive=sum(e["rejected"] and not e["cracked"] for e in self.entries),
                    missed=sum(e["cracked"] and not e["rejected"] for e in self.entries))

    def image(self, index: int) -> bytes:
        """Regenerate the selected frame on demand so the journal needs no image data."""
        if type(index) is not int or not 0 <= index < len(self.entries):
            raise ValueError("unknown inspection index")
        entry = self.entries[index]
        pixels = self._frame(entry["serial"], entry["cracked"], entry["recheck"])
        box = vision.classify(pixels)["box"] if entry["rejected"] else None
        return vision._thumbnail(pixels, box)
