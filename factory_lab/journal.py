"""Crash-consistent local state. Only validated JSON and fixed-format numbers cross restarts."""
from collections import deque
from hashlib import sha256
from itertools import islice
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


# JSONEncoder has immutable options and creates its recursion state per call.
encode = json.JSONEncoder(separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode


def write_json_block(value, write, size=256):
    if isinstance(value, dict):
        write(b"{")
        for index, (key, child) in enumerate(value.items()):
            if index:
                write(b",")
            write(encode(key).encode() + b":")
            write_json_block(child, write, size)
        write(b"}")
    elif isinstance(value, (list, tuple)) or hasattr(value, "__next__"):
        source = iter(value)
        write(b"[")
        first = True
        while batch := list(islice(source, size)):
            if not first:
                write(b",")
            write(encode(batch)[1:-1].encode())
            first = False
        write(b"]")
    else:
        write(encode(value).encode())


def fingerprint(plant, snapshot=None):
    if snapshot is None:
        snapshot = plant.snapshot()
    # Hash the original field order. Split the station-heavy prefix from
    # event and operations data to bound temporary Unicode/UTF-8 buffers.
    if plant.ops and "stations" in snapshot:
        prefix = {}
        items = iter(snapshot.items())
        for key, value in items:
            prefix[key] = value
            if key == "stations":
                break
        suffix = dict(items)
        if suffix:
            digest = sha256(encode(prefix)[:-1].encode())
            digest.update(b",")
            digest.update(encode(suffix)[1:].encode())
        else:
            digest = sha256(encode(prefix).encode())
    else:
        digest = sha256(encode(snapshot).encode())
    if plant.ops and plant.ops.camera:
        report = plant.ops.camera.report(copy=False)
        # Feed the same compact JSON to SHA-256 in bounded chunks. Camera
        # samples can greatly outnumber inspections on a long parallel line.
        if len(report["samples"]) <= 128:
            digest.update(encode(report).encode())
        else:
            write_json_block(report, digest.update, 128)
    return digest.hexdigest()


class Journal:
    def __init__(self, path, endpoint=None):
        self.lock = threading.RLock()
        self.wake = threading.Event()
        self._tracking = False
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
            return self.write_studio(db, studio, command)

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
        merge = None
        if action == "advance":
            last = db.execute("SELECT seq,action,data FROM commands ORDER BY seq DESC LIMIT 1").fetchone()
            if last and last[1] == "advance":
                previous = json.loads(last[2])["seconds"]
                if previous + data["seconds"] <= 3600:
                    merge = last[0]
                    data["seconds"] += previous
        if merge is not None:
            db.execute("UPDATE commands SET data=? WHERE seq=?", (encode(data), merge))
        else:
            db.execute("INSERT INTO commands(action,data) VALUES (?,?)", (action, encode(data)))
        # Return the exact state hashed here. The studio lock covers both
        # this transaction and any later presentation-only annotations.
        snapshot = studio.plant.snapshot()
        db.execute("INSERT OR REPLACE INTO meta VALUES ('studio',?)",
                   (encode([studio.run_id, fingerprint(studio.plant, snapshot)]),))
        return snapshot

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
        # Pack one 625-word state at a time. Do not keep thousands of boxed
        # integers live until the end of the SQLite transaction.
        drives, packed = [], []
        for drive in f.drives.values():
            _, words, gauss = drive.rng.getstate()
            drives.append((drive.heat, gauss))
            packed.append(RNG.pack(*words))
            del words
        rng = b"".join(packed)
        del packed
        state = dict(seed=lab.seed, run=lab.run_id, speed=lab.speed, frame=lab.frame,
                     trials=lab.trials, events=list(lab.events), buffers=f.buffers,
                     cycles=f.cycles, phase=f.phase, faults=f.faults,
                     drives=drives,
                     monitors=[list(m.history) for m in f.monitors.values()])
        if lab.order:
            order = lab.order
            # Inspections are append-only except for thumbnail eviction. Keep
            # a single encoded prefix per live order, never an image in SQLite.
            order_state = dict(phase=order.phase, error=order.error, receipt=order.receipt)
            if order.saved_count != len(order.pieces):
                order.saved_pieces = encode([{k: v for k, v in p.items() if k != "image"}
                                             for p in order.pieces])
                order.saved_count = len(order.pieces)
            data = "".join((encode(state)[:-1], ',"order":', encode(order_state)[:-1],
                            ',"pieces":', order.saved_pieces, "}}"))
        else:
            data = encode(state)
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
            db.execute("INSERT OR REPLACE INTO line VALUES(1,?,?)", (data, rng))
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

    def _track_backlog(self):
        # One projection per exclusive SQLite connection. TEMP triggers share
        # the outbox transaction, including rollback and interrupted retries.
        db = self.db
        db.execute("""CREATE TEMP TABLE IF NOT EXISTS backlog AS
                    SELECT run,count(*) AS n,sum(delayed) AS waiting FROM outbox GROUP BY run""")
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS temp.backlog_run ON backlog(run)")
        db.execute("""CREATE TEMP TRIGGER IF NOT EXISTS enqueue AFTER INSERT ON main.outbox BEGIN
                    INSERT INTO backlog VALUES(new.run,1,new.delayed)
                    ON CONFLICT(run) DO UPDATE SET n=n+1,waiting=waiting+new.delayed;
                    END""")
        db.execute("""CREATE TEMP TRIGGER IF NOT EXISTS retry AFTER UPDATE OF delayed ON main.outbox BEGIN
                    UPDATE backlog SET waiting=waiting+new.delayed-old.delayed WHERE run=old.run;
                    END""")
        db.execute("""CREATE TEMP TRIGGER IF NOT EXISTS dequeue AFTER DELETE ON main.outbox BEGIN
                    UPDATE backlog SET n=n-1,waiting=waiting-old.delayed WHERE run=old.run;
                    DELETE FROM backlog WHERE run=old.run AND n=0;
                    END""")
        # A containing savepoint can still roll back CREATE TEMP TABLE.
        self._tracking = not db.in_transaction

    def counters(self, run):
        with self.lock:
            if not self._tracking:
                self._track_backlog()
            confirmed, n, delayed, total = self.db.execute("""
                SELECT coalesce((SELECT confirmed FROM totals WHERE run=?1),0),
                       coalesce((SELECT n FROM backlog WHERE run=?1),0),
                       coalesce((SELECT waiting FROM backlog WHERE run=?1),0),
                       (SELECT count(*) FROM outbox)""", (run,)).fetchone()
        return dict(enabled=True, durable=True, accepted=confirmed,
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
