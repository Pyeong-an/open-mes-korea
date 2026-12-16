"""Shared append-only decisions for simulated maintenance, independent of sampling rate."""

from uuid import UUID, uuid5


PENDING = ("open", "acknowledged", "deferred")


def propose(run_id, station, lane, tick, model, evidence):
    key = uuid5(UUID(hex=run_id), f"{station}/{lane}/{tick}")
    return dict(run_id=run_id, equipment_id=station, lane=lane, event_id=key.hex, revision=1,
                tick=tick, status="open", model=model, evidence=evidence)


def change(event, tick, status, **fields):
    if tick < event["tick"]:
        raise ValueError("이전 시각에 결정을 기록할 수 없습니다.")
    return dict(event, tick=tick, status=status, revision=event["revision"] + 1, **fields)


def decide(event, tick, command):
    if (not event or event["event_id"] != command.get("event_id")
            or type(command.get("revision")) is not int or event["revision"] != command["revision"]):
        raise ValueError("다른 탭에서 처리한 권고입니다. 새로고침해 주세요.")
    action = command.get("action")
    if event["status"] == "open" and action == "ack":
        return [change(event, tick, "acknowledged")]
    if event["status"] == "acknowledged":
        if action == "approve":
            approved = change(event, tick, "approved")
            return [approved, change(approved, tick, "queued")]
        if action == "defer":
            delay = command.get("delay")
            if type(delay) is int and 1 <= delay <= 3600:
                return [change(event, tick, "deferred", revisit=tick + delay)]
            raise ValueError("재검토 시간은 1~3600초입니다.")
        if action == "reject":
            reason = command.get("reason")
            if isinstance(reason, str) and 0 < len(reason.strip()) <= 160 and "\x00" not in reason:
                return [change(event, tick, "rejected", reason=reason.strip())]
            raise ValueError("기각 사유를 160자 이내로 기록하세요.")
    raise ValueError("권고 상태와 결정을 다시 확인하세요.")
