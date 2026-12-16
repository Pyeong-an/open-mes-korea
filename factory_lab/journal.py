"""Crash-consistent local state. Only validated JSON and fixed-format numbers cross restarts."""
from collections import deque
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import struct
import threading
import time

from engine import Factory, STATIONS
from orders import Order
from telemetry import measurements

# CPython's MT19937 state includes a cursor after its 624 state words.
RNG = struct.Struct("<625I")
MAX_FRAMES = 10000


def encode(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def fingerprint(plant):
    digest = sha256(encode(plant.snapshot()).encode())
    if plant.ops and plant.ops.camera:
        digest.update(encode(plant.ops.camera.report()).encode())
    return digest.hexdigest()


class Journal:
    def __init__(self, path, endpoint=None):
        self.lock = threading.RLock()
        self.wake = threading.Event()
        path = Path(path).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=2, check_same_thread=False)
        try:
            self.db.executescript("""
                PRAGMA locking_mode=EXCLUSIVE;
                PRAGMA journal_mode=WAL;
                PRAGMA synchronous=FULL;
                PRAGMA wal_autocheckpoint=256;
                CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS commands (seq INTEGER PRIMARY KEY, action TEXT, data TEXT);
                CREATE TABLE IF NOT EXISTS line (id INTEGER PRIMARY KEY, data TEXT, rng BLOB);
                CREATE TABLE IF NOT EXISTS samples (tick INTEGER PRIMARY KEY, qty INTEGER, rows BLOB);
                CREATE TABLE IF NOT EXISTS outbox (
                    id INTEGER PRIMARY KEY, run TEXT, tick INTEGER, body BLOB,
                    delayed INTEGER DEFAULT 0, UNIQUE(run, tick));
                CREATE TABLE IF NOT EXISTS totals (run TEXT PRIMARY KEY, confirmed INTEGER DEFAULT 0);
            """)
            with self.db:
                mode = encode([1, endpoint])
                self.db.execute("INSERT OR IGNORE INTO meta VALUES ('version',?)", (mode,))
                if self.db.execute("SELECT value FROM meta WHERE name='version'").fetchone()[0] != mode:
                    raise ValueError("저장 파일의 버전 또는 MES 연결 대상이 다릅니다.")
        except Exception:
            self.db.close()
            raise

    def close(self):
        with self.lock:
            self.db.close()

    def save_studio(self, studio, command):
        with self.lock, self.db as db:
            self.write_studio(db, studio, command)

    @staticmethod
    def write_studio(db, studio, command):
        action = command["action"]
        if action in ("edit", "start"):
            db.execute("DELETE FROM commands")
        if action == "edit":
            db.execute("DELETE FROM meta WHERE name='studio'")
            return
        if action == "start":
            data = dict(config=studio.plant.config)
        elif action == "publish":
            data = dict(receipt=studio.receipt)
        else:
            keys = ("seconds", "index", "qty", "kind", "duration", "decision", "delay", "lane")
            data = {k: command[k] for k in keys if k in command}
        if action == "advance":
            last = db.execute("SELECT seq,action,data FROM commands ORDER BY seq DESC LIMIT 1").fetchone()
            if last and last[1] == "advance":
                previous = json.loads(last[2])["seconds"]
                if previous + data["seconds"] <= 3600:
                    db.execute("DELETE FROM commands WHERE seq=?", (last[0],))
                    data["seconds"] += previous
        db.execute("INSERT INTO commands(action,data) VALUES (?,?)", (action,encode(data)))
        db.execute("INSERT OR REPLACE INTO meta VALUES ('studio',?)",
                   (encode([studio.run_id, fingerprint(studio.plant)]),))

    def read_studio(self, apply=None):
        with self.lock:
            row = self.db.execute("SELECT value FROM meta WHERE name='studio'").fetchone()
            if row is None:
                return None
            # Keep the inspectable list API for diagnostics. During normal
            # recovery, replay each command immediately, in transaction order.
            actions = []
            consume = apply if apply is not None else actions.append
            cursor = self.db.execute("SELECT action,data FROM commands ORDER BY seq")
            previous = None
            while batch := cursor.fetchmany(64):
                for action, data in batch:
                    # Scans of identical barcodes and repeated time steps are
                    # common. These two commands contain scalar fields only.
                    if previous != (action, data):
                        command = dict(action=action, **json.loads(data))
                        previous = (action, data) if action in ("receive", "advance") else None
                    consume(command.copy() if previous else command)
            return (*json.loads(row[0]), actions)

    def save_line(self, lab, send=False):
        f = lab.engine
        states = [drive.rng.getstate() for drive in f.drives.values()]
        state = dict(seed=lab.seed, run=lab.run_id, speed=lab.speed, frame=lab.frame,
                     trials=lab.trials, events=list(lab.events), buffers=f.buffers,
                     cycles=f.cycles, phase=f.phase, faults=f.faults,
                     drives=[(d.heat, state[2]) for d,state in zip(f.drives.values(), states)],
                     monitors=[list(m.history) for m in f.monitors.values()])
        if lab.order:
            order = lab.order
            state["order"] = dict(phase=order.phase, error=order.error, receipt=order.receipt,
                                  pieces=[{k:v for k,v in item.items() if k!="image"}
                                          for item in order.pieces])
        rng = b"".join(RNG.pack(*s[1]) for s in states)
        tick = f.tick
        payload = None
        if send:
            rows = measurements(lab.frame, lab.run_id)
            if lab.order and lab.order.receipt:
                for row in rows:
                    row["work_order_id"] = lab.order.receipt["work_order_id"]
            payload = encode(rows).encode()
        with self.lock, self.db as db:
            if tick == 1:
                db.execute("DELETE FROM samples")
                db.execute("DELETE FROM totals WHERE run != ? AND run NOT IN (SELECT run FROM outbox)",
                           (lab.run_id,))
            db.execute("INSERT OR REPLACE INTO line VALUES(1,?,?)", (encode(state),rng))
            db.execute("INSERT OR REPLACE INTO samples VALUES(?,?,?)",lab.history.latest())
            db.execute("DELETE FROM samples WHERE tick<=?", (tick-600,))
            if send:
                if db.execute("SELECT count(*) FROM outbox").fetchone()[0] >= MAX_FRAMES:
                    raise sqlite3.OperationalError("Delivery backlog limit")
                db.execute("INSERT OR IGNORE INTO totals(run) VALUES(?)", (lab.run_id,))
                db.execute("INSERT INTO outbox(run,tick,body) VALUES(?,?,?)",(lab.run_id,tick,payload))
        if send:
            self.wake.set()

    def restore_line(self, lab):
        with self.lock:
            row = self.db.execute("SELECT data,rng FROM line WHERE id=1").fetchone()
            if not row:
                return False
            state = json.loads(row[0])
            lab.restore_history(self.db.execute("SELECT * FROM samples ORDER BY tick"))
        lab.seed = state["seed"]
        lab.engine = f = Factory(lab.seed)
        lab.run_id = state["run"]
        lab.frame = state["frame"]
        f.tick = lab.frame["tick"]
        for key in ("buffers","cycles","phase","faults"):
            setattr(f,key,state[key])
        for i, sid in enumerate(STATIONS):
            drive = f.drives[sid]
            drive.heat, gauss = state["drives"][i]
            drive.rng.setstate((3, RNG.unpack_from(row[1], i*RNG.size), gauss))
            f.monitors[sid].history.extend(state["monitors"][i])
        lab.speed = state["speed"]
        lab.trials = state["trials"]
        lab.events = deque(state["events"],maxlen=50)
        lab.order = None
        lab.paused = True
        if "order" in state:
            saved = state["order"]
            order = lab.order = Order(lab.run_id, lab.gateway)
            order.phase, order.error, order.receipt = saved["phase"],saved["error"],saved["receipt"]
            order.pieces = saved["pieces"]
            order.defects = [p["index"] for p in order.pieces if p["rejected"]]
            if order.phase in ("opening","closing") and not order.error:
                order.error = "저장된 작업의 MES 확인이 필요합니다. 같은 작업을 재시도하세요."
        if lab.sender:
            lab.sender.start_run(lab.run_id)
        lab.last_view = time.monotonic()
        lab.next_step = lab.last_view + 1/lab.speed
        return True

    def next_frame(self):
        with self.lock:
            return self.db.execute("SELECT id,run,tick,body FROM outbox ORDER BY id LIMIT 1").fetchone()

    def finish_frame(self, seq, run, ok):
        with self.lock, self.db as db:
            if ok:
                deleted = db.execute("DELETE FROM outbox WHERE id=? AND run=?", (seq,run))
                if deleted.rowcount:
                    db.execute("UPDATE totals SET confirmed=confirmed+15 WHERE run=?", (run,))
            else:
                db.execute("UPDATE outbox SET delayed=1 WHERE id=? AND run=?", (seq,run))

    def counters(self, run):
        with self.lock:
            confirmed = self.db.execute("SELECT confirmed FROM totals WHERE run=?", (run,)).fetchone()
            n, delayed = self.db.execute(
                "SELECT count(*),coalesce(sum(delayed),0) FROM outbox WHERE run=?", (run,)
            ).fetchone()
            total = self.db.execute("SELECT count(*) FROM outbox").fetchone()[0]
        return dict(enabled=True, durable=True, accepted=confirmed[0] if confirmed else 0,
                    pending=(n-delayed)*15, unconfirmed=delayed*15, backlog=total*15)


class ReliableSender:
    """One ordered worker. Only a matching committed receipt removes a batch."""
    def __init__(self, client, journal):
        self.client = client
        self.journal = journal
        self.run_id = ""
        self.error = ""
        self.stop = threading.Event()
        self.worker = threading.Thread(target=self.work, daemon=True)
        self.worker.start()

    def start_run(self, run):
        self.run_id = run

    def status(self):
        return dict(self.journal.counters(self.run_id), error=self.error)

    def work(self):
        delay = 0.25
        while not self.stop.is_set():
            self.journal.wake.clear()
            try:
                frame = self.journal.next_frame()
                if not frame:
                    if self.stop.is_set():
                        return
                    self.journal.wake.wait()
                    continue
                seq, run, tick, body = frame
                error = self.client.confirm(run, tick, body)
                self.journal.finish_frame(seq, run, not error)
                self.error = error
                if not error:
                    delay = 0.25
                    continue
            except sqlite3.Error:
                self.error = "로컬 기록 보관소를 확인하세요."
            self.stop.wait(delay)
            delay = min(10, delay*2)

    def close(self):
        self.stop.set()
        self.journal.wake.set()
        self.worker.join()
