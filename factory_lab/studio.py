"""Local, revision-checked controller for the editable factory.

One process owns one experiment. Only the playing browser advances the
clock. Two tabs cannot accidentally double-consume materials on a retry.
"""

import threading
from uuid import uuid4

from plant import Plant, presets, validate


class Studio:
    def __init__(self, gateway=None):
        self.gateway = gateway
        self.lock = threading.Lock()
        self.rev = uuid4().hex
        self.run_id = None
        self.plant = None
        self.receipt = None

    def snapshot(self):
        return dict(rev=self.rev, run_id=self.run_id, mes=bool(self.gateway),
                    config=self.plant.config if self.plant else None,
                    plant=self.plant.snapshot() if self.plant else None,
                    receipt=self.receipt)

    def load(self):
        with self.lock:
            return dict(self.snapshot(), presets=presets())

    def control(self, command):
        action = command.get("action")
        if action == "validate":
            return dict(config=validate(command.get("config")))
        with self.lock:
            if self.rev != command.get("rev"):
                raise ValueError("다른 탭에서 실험이 갱신되었습니다. 새로고침해 주세요.")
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
                for _ in range(seconds):
                    if self.plant.status != "running":
                        break
                    self.plant.step()
            elif action == "receive":
                self.plant.receive(command.get("index"), command.get("qty"))
            elif action == "ship":
                self.plant.ship(command.get("qty"))
            elif action == "publish" and self.gateway and self.plant.status == "completed":
                result = self.plant.snapshot()
                if not self.receipt:
                    self.receipt = self.gateway.save_experiment(
                        self.run_id, self.plant.config["name"], result["target"], result["rejected"])
            else:
                raise ValueError("현재 생산 상태에서 사용할 수 없는 작업입니다.")
            self.rev = uuid4().hex
            return self.snapshot()
