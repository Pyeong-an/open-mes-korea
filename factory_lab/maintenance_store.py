"""Crash-safe simulated decisions and independent, ordered delivery to the lab MES."""

from hashlib import sha256
import http.client
import json
import re
import sqlite3
import threading

from telemetry import receipt_json


KEY = ("run_id", "equipment_id", "lane", "event_id", "revision")
NEXT = {
    "open": ("acknowledged",),
    "acknowledged": ("approved", "deferred", "rejected"),
    "deferred": ("open",),
    "approved": ("queued",),
    "queued": ("repairing",),
    "repairing": ("recovered",),
    "recovered": ("closed",),
}
MAX_TICK = 9_000_000_000_000_000


def _text(value):
    return isinstance(value, str) and value.strip() and "\0" not in value


def _integer(value, low, high):
    return type(value) is int and low <= value <= high


def encode_event(event):
    """Stable bytes are part of the receipt. Check the same wire limits on both ends."""
    ids = (event.get("run_id"), event.get("event_id"))
    station, status, tick = (event.get(k) for k in ("equipment_id", "status", "tick"))
    if not (
        all(isinstance(id_, str) and re.fullmatch("[0-9a-f]{32}", id_) for id_ in ids)
        and _text(station) and len(station.encode()) <= 255
        and _integer(event.get("lane"), 1, 1_000_000)
        and _integer(event.get("revision"), 1, 2_000_000_000)
        and _integer(tick, 0, MAX_TICK)
        and _text(status) and (status in NEXT or status in ("closed", "rejected"))
        and _text(event.get("model")) and isinstance(event.get("evidence"), dict)
        and (status != "rejected" or _text(event.get("reason")))
        and (status != "deferred" or _integer(event.get("revisit"), tick + 1, MAX_TICK))
    ):
        raise ValueError("정비 사건의 식별자, 상태, 시각 또는 근거를 확인하세요.")
    body = json.dumps(event, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode()
    if len(body) > 24_000:
        raise ValueError("정비 사건 한 건은 24,000바이트까지 저장할 수 있습니다.")
    return body


def confirm_event(client, body):
    """Accept only a receipt matching the entire identity and the exact committed bytes."""
    conn = http.client.HTTPConnection("127.0.0.1", client.port, timeout=4)
    try:
        event = json.loads(body)
        data = json.dumps({"event": body.decode()}, ensure_ascii=False).encode()
        conn.request("POST", "/lab/maintenance", data, client.headers)
        response = conn.getresponse()
        if response.status == 409:
            return "HTTP 409 · 정비 이력 충돌"
        if response.status != 200:
            return f"HTTP {response.status} · 정비 이력 저장 대기"
        receipt = receipt_json(response)
        if (not isinstance(receipt, dict)
                or receipt.get("sha256") != sha256(body).hexdigest()
                or any(type(receipt.get(k)) is not type(event[k]) or receipt[k] != event[k] for k in KEY)):
            return "정비 이력 영수증 불일치"
        return ""
    except (OSError, ValueError, http.client.HTTPException):
        return "정비 이력 저장 확인 실패 · 자동 재시도"
    finally:
        conn.close()


class MaintenanceStore:
    """Atomic snapshots with optimistic concurrency. The audit row doubles as the outbox."""

    def __init__(self, journal=None, client=None):
        self.durable = journal is not None
        self.lock = journal.lock if journal else threading.RLock()
        self.db = journal.db if journal else sqlite3.connect(":memory:", check_same_thread=False)
        self.client = client
        self.error = ""
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.worker = None
        self._tracking = False
        with self.lock:
            self.db.execute("""
                CREATE TABLE IF NOT EXISTS maintenance_state (
                    scope TEXT PRIMARY KEY, version INTEGER NOT NULL, data TEXT NOT NULL)
            """)
            self.db.execute("""
                CREATE TABLE IF NOT EXISTS maintenance_events (
                    seq INTEGER PRIMARY KEY, run TEXT NOT NULL, station TEXT NOT NULL,
                    lane INTEGER NOT NULL, event TEXT NOT NULL, revision INTEGER NOT NULL,
                    tick INTEGER NOT NULL, status TEXT NOT NULL, body BLOB NOT NULL,
                    delivery TEXT NOT NULL, UNIQUE(run, station, lane, event, revision))
            """)
            self.db.execute("""
                CREATE INDEX IF NOT EXISTS maintenance_history ON maintenance_events(run,seq)
            """)
            self.db.execute("""
                CREATE INDEX IF NOT EXISTS maintenance_delivery ON maintenance_events(delivery,seq)
            """)
            if client and self._pending():
                self._notify()

    def load(self, scope="line"):
        with self.lock:
            row = self.db.execute(
                "SELECT version,data FROM maintenance_state WHERE scope=?", (scope,)
            ).fetchone()
        return (row[0], json.loads(row[1])) if row else (0, None)

    def history(self, run_id=None, limit=100):
        if not _integer(limit, 1, 1000):
            raise ValueError("정비 이력은 1~1,000건까지 조회할 수 있습니다.")
        where, params = ("", ()) if run_id is None else (" WHERE run=?", (run_id,))
        with self.lock:
            rows = self.db.execute(
                "SELECT body FROM maintenance_events" + where + " ORDER BY seq DESC LIMIT ?",
                (*params, limit),
            ).fetchall()
        return [json.loads(body) for body, in reversed(rows)]

    def _append(self, event):
        body = encode_event(event)
        key = tuple(event[k] for k in KEY)
        where = " FROM maintenance_events WHERE run=? AND station=? AND lane=? AND event=?"
        found = self.db.execute("SELECT body" + where + " AND revision=?", key).fetchone()
        if found:
            if found[0] != body:
                raise ValueError("이미 기록된 정비 사건의 내용과 충돌합니다.")
            return
        previous = self.db.execute(
            "SELECT revision,tick,status" + where + " ORDER BY revision DESC LIMIT 1", key[:-1]
        ).fetchone()
        status = event["status"]
        if previous:
            revision, tick, old = previous
            allowed = NEXT.get(old)
            valid = (allowed and key[-1] == revision + 1 and event["tick"] >= tick and
                     (status in allowed or (status == "closed" and _text(event.get("reason")))))
        else:
            valid = key[-1] == 1 and status == "open"
        if not valid:
            raise ValueError("정비 이력의 순서, 시각 또는 상태 전이를 확인하세요.")
        self.db.execute("""
            INSERT INTO maintenance_events(run,station,lane,event,revision,tick,status,body,delivery)
            VALUES(?,?,?,?,?,?,?,?,?)
        """, (*key, event["tick"], status, body, "pending" if self.client else "local"))

    def save(self, version, state, events=(), scope="line", extra=None):
        """Append revisions and replace one snapshot. extra(db) may execute SQL, never commit."""
        data = json.dumps(state, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        with self.lock:
            db = self.db
            db.execute("SAVEPOINT maintenance")
            try:
                row = db.execute("SELECT version FROM maintenance_state WHERE scope=?", (scope,)).fetchone()
                if type(version) is not int or version != (row[0] if row else 0):
                    raise ValueError("정비 상태가 변경되었습니다. 최신 이력을 확인하세요.")
                for event in events:
                    self._append(event)
                db.execute("INSERT OR REPLACE INTO maintenance_state VALUES(?,?,?)",
                           (scope, version + 1, data))
                if extra:
                    extra(db)
                db.execute("RELEASE maintenance")
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK TO maintenance")
                    db.execute("RELEASE maintenance")
                raise
            if events and self.client:
                self._notify()
        return version + 1

    def status(self):
        with self.lock:
            if not self._tracking:
                # The append-only event history changes from pending to accepted.
                # Keep delivery counts transactional, local to this connection.
                db = self.db
                db.execute("""CREATE TEMP TABLE IF NOT EXISTS deliveries AS
                    SELECT count(CASE WHEN delivery='accepted' THEN 1 END) AS accepted,
                           count(CASE WHEN delivery='pending' THEN 1 END) AS pending
                    FROM maintenance_events""")
                db.execute("""CREATE TEMP TRIGGER IF NOT EXISTS notify_delivery
                    AFTER INSERT ON main.maintenance_events WHEN new.delivery!='local' BEGIN
                    UPDATE deliveries SET accepted=accepted+(new.delivery='accepted'),
                                          pending=pending+(new.delivery='pending');
                    END""")
                db.execute("""CREATE TEMP TRIGGER IF NOT EXISTS confirm_delivery
                    AFTER UPDATE OF delivery ON main.maintenance_events BEGIN
                    UPDATE deliveries SET accepted=accepted+(new.delivery='accepted')-(old.delivery='accepted'),
                                          pending=pending+(new.delivery='pending')-(old.delivery='pending');
                    END""")
                # A failed first save may roll back the temporary schema.
                self._tracking = not db.in_transaction
            accepted, pending = self.db.execute("SELECT * FROM deliveries").fetchone()
            return dict(enabled=bool(self.client), durable=self.durable, error=self.error,
                        accepted=accepted, pending=pending)

    def _pending(self):
        return self.db.execute(
            "SELECT seq,body FROM maintenance_events WHERE delivery='pending' ORDER BY seq LIMIT 1"
        ).fetchone()

    def _notify(self):
        self.wake.set()
        if self.worker is None:
            self.worker = threading.Thread(target=self._work, daemon=True)
            self.worker.start()

    def _work(self):
        delay = 0.25
        while not self.stop.is_set():
            self.wake.clear()
            try:
                with self.lock:
                    item = self._pending()
                if not item:
                    if self.stop.is_set():
                        return
                    self.wake.wait()
                    continue
                seq, body = item
                error = confirm_event(self.client, body)
                with self.lock:
                    if not error:
                        with self.db:
                            self.db.execute(
                                "UPDATE maintenance_events SET delivery='accepted' WHERE seq=?", (seq,)
                            )
                    self.error = error
                if not error:
                    delay = 0.25
                    continue
            except sqlite3.Error:
                self.error = "정비 이력 저장소를 확인하세요."
            self.stop.wait(delay)
            delay = min(10, delay * 2)

    def close(self):
        self.stop.set()
        self.wake.set()
        if self.worker:
            self.worker.join()
        if not self.durable:
            self.db.close()
