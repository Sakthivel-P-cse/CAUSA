import remediation.apply.k8s as k8s
from contracts import NodeKind, Role, RootCauseCandidate, SignalScores
from remediation.branches.config import propose_config_patch


def _candidate(flags=None):
    return RootCauseCandidate(
        node_id="product-catalog",
        node_kind=NodeKind.SERVICE,
        score=0.9,
        confidence=0.9,
        role=Role.ORIGIN,
        signals=SignalScores(T=1.0, D=0.5, P=0.5),
        explanation="latency spike",
        flags=flags or {},
    )


def _live(monkeypatch, flags):
    monkeypatch.setattr(k8s, "read_flagd_config", lambda ns: {"doc": {"flags": flags}, "resource_version": "1"})


def test_no_flag_evidence_never_targets_an_unrelated_enabled_flag(monkeypatch):
    _live(monkeypatch, {"newCheckout": {"defaultVariant": "on", "variants": {"on": True, "off": False}}})

    result = propose_config_patch(_candidate())

    assert result["executable"] is False
    assert "plan_spec" not in result


def test_flag_without_off_variant_is_not_guessed(monkeypatch):
    _live(monkeypatch, {"tier": {"defaultVariant": "gold", "variants": {"gold": 1, "silver": 2}}})

    result = propose_config_patch(_candidate({"flag_key": "tier"}))

    assert result["executable"] is False
    assert "plan_spec" not in result
