"""Bounded, non-blocking delivery to Open MES Korea's EXT-1 HTTP API."""

import http.client
import hashlib
import json
import math
import queue
import threading
from datetime import datetime, timezone
from urllib.parse import urlsplit

from engine import METRICS


_CHANNELS = tuple((k, v[1], k) for k, v in METRICS.items()) + (("anomaly_score", "points", "score"),)


def measurements(frame, run_id):
    # The receiver checks the wall clock. A simulation may pause or run at 4x.
    now = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    meta = {"run_id": run_id, "tick": frame["tick"], "simulated": True}
    return [
        {"equipment_id": s["id"], "metric_key": key, "unit": unit, "value": float(s[field]),
         "measured_at": now, "meta": meta}
        for s in frame["stations"] for key, unit, field in _CHANNELS
    ]


def _unique(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("JSON 키가 중복되었습니다.")
    return fields


def _finite(token):
    value = float(token)
    if not math.isfinite(value):
        raise ValueError("유한한 수를 입력하세요.")
    return value


def wire_json(raw):
    # Both commands and receipts must have a single unambiguous interpretation.
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique,
                          parse_constant=_finite, parse_float=_finite)
    except RecursionError as exc:
        raise ValueError("JSON 중첩이 너무 깊습니다.") from exc


def receipt_json(response, limit=2048):
    raw = response.read(limit + 1)
    remaining = getattr(response, "length", None)
    if len(raw) > limit or (isinstance(remaining, int) and remaining > 0):
        raise ValueError("Incomplete or oversized receipt")
    return wire_json(raw)


class MesClient:
    """Only talk to a local lab instance. Never follow redirects with a device token."""

    def __init__(self, url, token):
        parts = urlsplit(url)
        if (parts.scheme != "http" or parts.hostname not in ("localhost", "127.0.0.1")
                or parts.username is not None or parts.path not in ("", "/")
                or parts.query or parts.fragment or not parts.port):
            raise ValueError("Use http://127.0.0.1:<port> for the isolated lab.")
        self.port = parts.port
        self.headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}

    def confirm(self, run, tick, body):
        """Idempotent, synchronous Factory Lab route. EXT-1's 202 is not a commit."""
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=4)
        try:
            digest = hashlib.sha256(body).hexdigest()
            conn.request("POST", "/lab/measurements", json.dumps({"batch": body.decode()}), self.headers)
            response = conn.getresponse()
            if response.status != 200:
                return f"HTTP {response.status} · 저장 대기"
            receipt = receipt_json(response)
            if (not isinstance(receipt, dict) or receipt.get("run_id") != run
                    or type(receipt.get("tick")) is not int or receipt["tick"] != tick
                    or type(receipt.get("stored")) is not int or receipt["stored"] != 15
                    or receipt.get("sha256") != digest):
                return "저장 영수증 불일치"
            return ""
        except (OSError, ValueError, http.client.HTTPException):
            return "저장 확인 실패 · 자동 재시도"
        finally:
            conn.close()

    def send(self, rows):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            conn.request("POST", "/ingest/equipment", json.dumps(rows, allow_nan=False), self.headers)
            response = conn.getresponse()
            if response.status not in (202, 429):
                return 0, f"HTTP {response.status}"
            data = receipt_json(response, 65536)
            count = data.get("accepted") if isinstance(data, dict) else None
            if type(count) is not int or not 0 <= count <= len(rows):
                return 0, "응답 형식 오류"
            if response.status == 429:
                # Upstream can accept part of a batch without listing which rows.
                # Retrying the batch would silently duplicate stored measurements.
                return count, "HTTP 429 · 부분 접수" if count else "HTTP 429 · 수집 큐 포화"
            return count, "" if count == len(rows) else "접수 건수 불일치"
        except (OSError, ValueError, http.client.HTTPException):
            return 0, "연결 또는 응답 확인 실패"
        finally:
            conn.close()


class Sender:
    def __init__(self, client):
        self.client = client
        self.pending = queue.Queue(maxsize=12)
        self.lock = threading.Lock()
        self.worker = threading.Thread(target=self._work, daemon=True)
        self.worker.start()

    def start_run(self, run_id):
        with self.lock:
            # Discard unsent frames from a reset simulation. An in-flight response
            # is still attributed to its original run, never to the new counters.
            while True:
                try:
                    self.pending.get_nowait()
                    self.pending.task_done()
                except queue.Empty:
                    break
            self.run_id = run_id
            self.sent = self.accepted = self.unconfirmed = 0
            self.error = ""

    def submit(self, frame):
        with self.lock:
            rows = measurements(frame, self.run_id)
            self.sent += len(rows)
            try:
                self.pending.put_nowait((self.run_id, rows))
            except queue.Full:
                self.unconfirmed += len(rows)
                self.error = "로컬 전송 대기열 포화"

    def _work(self):
        while True:
            item = self.pending.get()
            try:
                if item is None:
                    return
                run_id, rows = item
                count, error = self.client.send(rows)
                with self.lock:
                    if run_id == self.run_id:
                        self.accepted += count
                        self.unconfirmed += len(rows) - count
                        self.error = error
            finally:
                self.pending.task_done()

    def status(self):
        with self.lock:
            return dict(enabled=True, accepted=self.accepted, unconfirmed=self.unconfirmed,
                        pending=self.sent - self.accepted - self.unconfirmed, error=self.error)

    def close(self):
        self.pending.put(None)
        self.worker.join()
