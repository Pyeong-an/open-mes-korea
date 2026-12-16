"""Exercise the inspection ledger independently of the detector and MES."""

import unittest
from uuid import uuid4

from orders import Order, OrderGateway, ReceiptError


class MemoryGateway(OrderGateway):
    """Simulate a lost reply after writing the result and a stale core read."""

    def __init__(self):
        self.row = None
        self.stale = False
        self.writes = 0

    def request(self, path, body=None):
        if body is not None and path == "/lab/orders":
            self.row = dict(body, work_order_id=str(uuid4()), operation_id=str(uuid4()),
                            work_order_no="LAB-" + body["run_id"], status="in_progress",
                            result_id=None, good=0, rejected=0)
        elif body is not None:
            if path != "/lab/orders/" + self.row["run_id"] + "/complete":
                raise AssertionError(path)
            if self.row["result_id"] is None:
                self.writes += 1
                self.row.update(body, status="completed", result_id=str(uuid4()))
                raise ReceiptError("lost reply")
        elif path == "/api/work_orders/" + self.row["work_order_id"]:
            return dict(data=dict(id=self.row["work_order_id"], planned_quantity="100.0",
                                  work_order_no=self.row["work_order_no"],
                                  status="in_progress" if self.stale else self.row["status"]))
        elif path != "/lab/orders/" + self.row["run_id"]:
            raise AssertionError(path)
        return self.row.copy()


class OrderTests(unittest.TestCase):
    def test_finish_only_at_target_and_freeze(self):
        order = Order(uuid4().hex)
        order.sync()
        for i in range(1, 104):
            self.assertEqual(order.phase, "running")
            rejected = i in {2, 91, 102}
            order.record(dict(index=i, rejected=rejected, score=90 if rejected else 10), i * 4)
            if i == 100:
                self.assertEqual(order.good, 98)
        self.assertEqual(order.phase, "closing")
        order.sync()
        self.assertEqual(order.phase, "completed")
        self.assertEqual(order.snapshot()["extra"], 3)
        self.assertIsNone(order.receipt)
        with self.assertRaises(ValueError):
            order.record(dict(index=104, rejected=False), 416)

    def test_duplicate_and_skipped_piece(self):
        order = Order(uuid4().hex)
        order.sync()
        order.record(dict(index=1, rejected=True, score=88), 2)
        for i in (1, 3):
            with self.assertRaises(ValueError):
                order.record(dict(index=i, rejected=False), 6)
        self.assertEqual(order.snapshot()["defects"], [1])

    def test_retry_after_commit_and_readback_mismatch(self):
        gateway = MemoryGateway()
        order = Order(uuid4().hex, gateway)
        order.sync()
        for i in range(1, 101):
            order.record(dict(index=i, rejected=False), i * 4)
        order.sync()
        self.assertEqual(order.error, "lost reply")
        gateway.stale = True
        order.sync()
        self.assertEqual(order.phase, "closing")
        self.assertTrue(order.error)
        gateway.stale = False
        order.sync()
        self.assertEqual((order.phase, order.error), ("completed", ""))
        self.assertEqual(order.receipt["result_id"], gateway.row["result_id"])
        self.assertEqual(gateway.writes, 1)
