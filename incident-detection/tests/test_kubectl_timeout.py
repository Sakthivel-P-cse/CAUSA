import subprocess

import pytest

from remediation.apply import k8s


@pytest.fixture(autouse=True)
def timeout_everything(monkeypatch):
    def run(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout"))

    monkeypatch.setattr(k8s.subprocess, "run", run)


def test_mutating_timeout_is_outcome_unknown():
    with pytest.raises(k8s.KubectlOutcomeUnknown):
        k8s._kubectl(["patch", "deploy", "cart", "-n", "otel-demo", "-p", "{}"])
    with pytest.raises(k8s.KubectlOutcomeUnknown):
        k8s._kubectl(["rollout", "undo", "deploy/cart", "-n", "otel-demo"])


def test_read_only_timeout_returns_124():
    assert k8s._kubectl(["rollout", "status", "rollout/cart", "-n", "otel-demo"])[0] == 124
    assert k8s._kubectl(["arollouts", "status", "cart", "-n", "otel-demo"])[0] == 124
    assert k8s._kubectl(["get", "deploy", "cart", "-n", "otel-demo"])[0] == 124
