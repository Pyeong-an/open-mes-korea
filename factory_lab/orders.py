"""One final inspection per finished piece. Only accepted pieces fill the order."""

import http.client
import json
from hashlib import sha256
from uuid import UUID

from telemetry import receipt_json


class ReceiptError(Exception):
    """The lab cannot yet confirm the remote state. Retry with the same run ID."""


def check_trace_size(lots, shipments, size=0):
    if lots > 512 or shipments > 512 or size > 1_000_000:
        raise ReceiptError("이력 저장 한도를 넘었습니다. LOT·출하 각 512건, 이력 1MB까지 지원합니다.")


def _quantities(row, target, good, rejected):
    return all(type(row.get(k)) is int and row[k] == n
               for k, n in (("target", target), ("good", good), ("rejected", rejected)))


class OrderGateway:
    """Use the loopback client configuration shared with the telemetry sender."""

    def __init__(self, client):
        self.client = client

    def request(self, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.client.port, timeout=4)
        try:
            if body is None:
                conn.request("GET", path, headers=self.client.headers)
            else:
                conn.request("POST", path, json.dumps(body), self.client.headers)
            response = conn.getresponse()
            if response.status != 200:
                raise ReceiptError(f"MES 응답 오류 · HTTP {response.status}")
            data = receipt_json(response, 65536)
            if not isinstance(data, dict):
                raise ValueError()
            return data
        except (OSError, ValueError, http.client.HTTPException) as exc:
            raise ReceiptError("MES 응답을 확인할 수 없습니다.") from exc
        finally:
            conn.close()

    def save_experiment(self, run_id, name, target, rejected, trace=None):
        """Post only a finished local experiment, then verify the stored quantities."""
        from decimal import Decimal, InvalidOperation

        body = dict(run_id=run_id, product_name=name, target=target, rejected=rejected)
        if trace is not None:
            body["trace"] = json.dumps(trace, sort_keys=True, separators=(",", ":"), allow_nan=False)
            check_trace_size(len(trace["lots"]), len(trace["shipments"]), len(body["trace"]))
        self.request("/lab/orders", body)
        row = self.request("/lab/orders/" + run_id)
        try:
            work_id = str(UUID(str(row["work_order_id"])))
            result_id = str(UUID(str(row["result_id"])))
            core = self.request("/api/work_orders/" + work_id)["data"]
            if (row["run_id"] != run_id or row["status"] != "completed"
                    or row["product_name"] != name or not _quantities(row, target, target, rejected)
                    or row["defect_code"] != "SIM_NG" or core["status"] != "completed"
                    or core["work_order_no"] != "LAB-" + run_id or core["id"] != work_id
                    or Decimal(str(core["planned_quantity"])) != target):
                raise ValueError()
        except (KeyError, TypeError, ValueError, InvalidOperation) as exc:
            raise ReceiptError("설계 실험과 MES 실적이 일치하지 않습니다.") from exc
        receipt = dict(work_order_no=core["work_order_no"], result_id=result_id,
                       product_name=name, good=target, rejected=rejected)
        if trace is not None:
            summary = dict(sha256=sha256(body["trace"].encode()).hexdigest(), lots=len(trace["lots"]),
                           shipments=len(trace["shipments"]), stations=len(trace["stations"]))
            if row.get("trace") != summary or any(type(row["trace"][k]) is not type(v)
                                                   for k, v in summary.items()):
                raise ReceiptError("MES의 LOT 이력 영수증과 출하 기록이 다릅니다.")
            receipt["trace"] = summary
        return receipt

    def sync(self, order):
        from decimal import Decimal, InvalidOperation

        # Never infer completion from a network acknowledgement alone. Check
        # the production result AND the ordinary core work-order endpoint.
        path = "/lab/orders/" + order.run_id
        closing = order.phase == "closing"
        if closing:
            self.request(path + "/complete", dict(good=order.good, rejected=order.rejected))
        else:
            self.request("/lab/orders", dict(run_id=order.run_id, target=order.target))
        row = self.request(path)
        expected = "completed" if closing else "in_progress"
        try:
            work_id = str(UUID(str(row["work_order_id"])))
            operation_id = str(UUID(str(row["operation_id"])))
            result_id = str(UUID(str(row["result_id"]))) if closing else None
            core = self.request("/api/work_orders/" + work_id)["data"]
            if (row["run_id"] != order.run_id or row["status"] != expected
                    or row["result_id"] != result_id
                    or not _quantities(row, order.target, order.good, order.rejected)
                    or core["status"] != expected or core["id"] != work_id
                    or row["work_order_no"] != "LAB-" + order.run_id
                    or core["work_order_no"] != row["work_order_no"]
                    or Decimal(str(core["planned_quantity"])) != order.target
                    or (closing and (work_id != order.receipt["work_order_id"]
                                     or operation_id != order.receipt["operation_id"]))):
                raise ValueError()
        except (KeyError, TypeError, ValueError, InvalidOperation) as exc:
            raise ReceiptError("MES 작업지시와 검사 수량을 대조하지 못했습니다.") from exc
        return dict(work_order_id=work_id, work_order_no=row["work_order_no"],
                    operation_id=operation_id, result_id=result_id, status=expected,
                    good=row["good"], rejected=row["rejected"])


class Order:
    target = 100

    def __init__(self, run_id, gateway=None):
        self.run_id = run_id
        self.gateway = gateway
        self.phase = "opening"
        self.receipt = None
        self.error = ""
        self.pieces = []
        self.preview_until = 0  # Volatile viewer hint, never part of the order record.
        self.saved_count, self.saved_pieces = 0, "[]"
        self.defects = []

    @property
    def rejected(self):
        return len(self.defects)

    @property
    def good(self):
        return len(self.pieces) - self.rejected

    def sync(self):
        if self.phase not in ("opening", "closing"):
            raise ValueError("not waiting for a receipt")
        if self.gateway:
            try:
                self.receipt = self.gateway.sync(self)
            except ReceiptError as error:
                self.error = str(error)
                return
        self.phase = "running" if self.phase == "opening" else "completed"
        self.error = ""

    def record(self, piece, tick):
        if (self.phase != "running" or piece["index"] != len(self.pieces) + 1
                or type(piece["rejected"]) is not bool):
            raise ValueError("out-of-sequence inspection")
        record = dict(piece, tick=tick)
        if record.get("box"):
            record["box"] = list(record["box"])
        self.pieces.append(record)
        if piece["rejected"]:
            self.defects.append(piece["index"])
        if self.good == self.target:
            self.phase = "closing"

    def snapshot(self):
        checked = len(self.pieces)
        latest = {k: v for k, v in self.pieces[-1].items() if k != "image"} if checked else None
        if latest and latest.get("box"):
            latest["box"] = latest["box"].copy()
        return dict(target=self.target, phase=self.phase, checked=checked, good=self.good,
                    rejected=self.rejected, extra=max(0, checked - self.target),
                    defects=self.defects.copy(), latest=latest, error=self.error,
                    scores=[piece["score"] for piece in self.pieces],
                    ticks=[piece["tick"] for piece in self.pieces],
                    connected=self.gateway is not None, receipt=self.receipt.copy() if self.receipt else None)
