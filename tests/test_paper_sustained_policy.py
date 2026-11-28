import app.analytics.sustained as sustained_module
from app.analytics.sustained import SustainedSignalGate


def test_sustained_gate_requires_multiple_confirmations_and_hold_time(monkeypatch):
    now = {"value": 10.0}
    monkeypatch.setattr(sustained_module.time, "monotonic", lambda: now["value"])
    gate = SustainedSignalGate(min_confirmations=2, min_hold_seconds=1.0, min_score=0.35)

    first = gate.update(0.60)
    assert not first.ready
    assert first.reason == "need_more_confirmations"

    now["value"] += 1.1
    second = gate.update(0.60)
    assert second.ready
    assert second.consecutive == 2


def test_sustained_gate_resets_on_weak_score(monkeypatch):
    now = {"value": 10.0}
    monkeypatch.setattr(sustained_module.time, "monotonic", lambda: now["value"])
    gate = SustainedSignalGate(min_confirmations=2, min_hold_seconds=0.0, min_score=0.35)

    gate.update(0.60)
    weak = gate.update(0.20)
    assert not weak.ready
    assert weak.consecutive == 0
    assert weak.reason == "score_below_threshold"
