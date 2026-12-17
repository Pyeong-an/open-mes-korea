"""Local, revision-checked controller for the editable factory.

One process owns one experiment. Only the playing browser advances the
clock. Two tabs cannot accidentally double-consume materials on a retry.
"""

import base64
import sqlite3
import threading
from pathlib import Path
from uuid import uuid4

from journal import encode, fingerprint
from orders import check_trace_size
from plant import Plant, presets, validate

# Only the full distribution carries the sibling replay module. A namesake
# installed elsewhere on the machine must not enable it in the small build.
if (__loader__.find_spec("twin") if getattr(__loader__, "archive", None)
        else Path(__file__).with_name("twin.py").is_file()):
    import twin
else:
    twin = None


class Studio:
    def __init__(self, gateway=None, journal=None):
        self.gateway = gateway
        self.lock = threading.Lock()
        self.journal = journal
        self.care = None
        self.restore()

    def restore(self):
        self.tape = twin.Script() if twin else None
        self.rev = uuid4().hex
        self.run_id = None
        self.plant = None
        self.receipt = None
        saved = self.journal.read_studio(self._replay) if self.journal else None
        self.restored = bool(saved)
        if saved:
            self.run_id, expected, _ = saved
            if fingerprint(self.plant) != expected:
                raise ValueError("복구 확인에 실패했습니다. 원본 저장 파일과 실행 버전을 확인하세요.")

    def _replay(self, command):
        if command["action"] == "publish":
            self.receipt = command["receipt"]
        else:
            self.apply(command)

    def snapshot(self, plant=None):
        if plant is None and self.plant:
            plant = self.plant.snapshot()
        if twin and plant:
            twin.identify(self.plant, plant)
        return dict(rev=self.rev, run_id=self.run_id, mes=bool(self.gateway),
                    config=self.plant.config if self.plant else None,
                    plant=plant,
                    durable=bool(self.journal), restored=self.restored, receipt=self.receipt)

    def load(self):
        with self.lock:
            examples = presets()
            examples.append(validate(dict(
                examples[0], name="와셔 재검사와 분할 출하",
                ops=dict(camera=True, quality="hold", success_pct=100, warehouse=3, pickup=60))))
            bearing = examples[1]
            materials = [dict(bearing["materials"][0], stock=3), *bearing["materials"][1:]]
            examples.append(validate(dict(
                bearing, name="베어링 입고 지연", materials=materials,
                ops=dict(receipts=[dict(index=0, qty=25, at=3671)]))))
            stations = [dict(s, cycle=24) if s["id"] == "s3" else s for s in bearing["stations"]]
            examples.append(validate(dict(
                bearing, name="베어링 병렬 체결", stations=stations, ops=dict(parallel={"s3": 3}))))
            return dict(self.snapshot(), presets=examples)

    def control(self, command, *, encode_trace=None):
        if not isinstance(command, dict):
            raise ValueError("생산 실험 요청을 확인하세요.")
        action = command.get("action")
        if action == "validate":
            return dict(config=validate(command.get("config")))
        with self.lock:
            if action == "ops" and command.get("kind") == "inspection":
                raise ValueError("정비 화면에서 권고를 먼저 승인하세요.")
            if self.rev != command.get("rev"):
                raise ValueError("다른 탭에서 실험이 갱신되었습니다. 새로고침해 주세요.")
            if action == "trace" and self.plant:
                ops = self.plant.ops
                if encode_trace and ops and (ops.shipment_count >= 256 or ops.lot_count >= 256):
                    # Consume the lazy links while the order is stable. Network
                    # writes must happen after this lock is released.
                    return encode_trace(dict(trace=self.plant.lot_report(stream=True)))
                return dict(trace=self.plant.lot_report())
            if action == "image" and self.plant and self.plant.ops and self.plant.ops.camera:
                content = self.plant.ops.camera.image(command.get("index"))
                return dict(image="data:image/png;base64," + base64.b64encode(content).decode("ascii"))
            if self.journal:
                # Fail before changing state for non-finite numbers and invalid Unicode.
                encode(command).encode("utf-8")
            if action == "edit" and self.plant and self.care and self.care.engaged:
                command = dict(command, _end_tick=self.plant.tick)
            self.apply(command)
            snapshot = None
            if self.care and self.care.engaged:
                self.care.follow(self, command)
            elif self.journal:
                try:
                    snapshot = self.journal.save_studio(self, command)
                except sqlite3.Error:
                    self.restore()
                    raise
            self.restored = False
            self.rev = uuid4().hex
            return self.snapshot(snapshot)

    def apply(self, command):
        action = command.get("action")
        if action == "start" and self.plant is None:
            self.plant = Plant(command.get("config"))
            self.run_id = uuid4().hex
        elif action == "edit":
            self.plant = self.receipt = self.run_id = None
        elif not self.plant:
            raise ValueError("생산 실험을 먼저 시작하세요.")
        elif action == "advance":
            seconds = command.get("seconds")
            if type(seconds) is not int or not 1 <= seconds <= 3600:
                raise ValueError("진행 시간은 1초부터 3600초까지입니다.")
            self.plant.advance(seconds)
        elif action == "receive":
            self.plant.receive(command.get("index"), command.get("qty"))
        elif action == "ship":
            self.plant.ship(command.get("qty"))
        elif action == "ops" and hasattr(self.plant, "operate"):
            self.plant.operate(command)
        elif action == "publish" and self.gateway and self.plant.status == "completed":
            if not self.receipt:
                # Check the MES limit before expanding thousands of shipment links.
                if self.plant.ops:
                    check_trace_size(self.plant.ops.lot_count, self.plant.ops.shipment_count)
                trace = self.plant.lot_report()
                self.receipt = self.gateway.save_experiment(
                    self.run_id, self.plant.config["name"], self.plant.target, self.plant.rejected,
                    **({"trace": trace} if trace is not None else {}))
        else:
            raise ValueError("현재 생산 상태에서 사용할 수 없는 작업입니다.")
        if self.tape:
            self.tape.record(self.plant, command)
