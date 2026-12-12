from remediation.apply import k8s


def _row(cluster):
    return {"plan_spec": {
        "action": "config_patch",
        "target": {"cluster": cluster, "namespace": "otel-demo", "kind": "ConfigMap", "name": "flagd-config"},
        "change": {"patch": {"x": 1}, "inverse": {"x": 0}},
    }}


def test_configured_identity_is_used_with_the_in_cluster_service_account(monkeypatch):
    for key in ("CONTEXT", "KUBECTL_CONTEXT"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("CAUSA_CLUSTER_NAME", "prod-east")
    monkeypatch.setattr(k8s, "_in_cluster", lambda: True)

    assert k8s._plan_spec(_row("prod-east")) is not None
    assert k8s._plan_spec(_row("staging")) is None


def test_unconfigured_identity_requires_an_explicit_context(monkeypatch):
    for key in ("CAUSA_CLUSTER_NAME", "CONTEXT", "KUBECTL_CONTEXT"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(k8s, "_in_cluster", lambda: False)
    assert k8s._plan_spec(_row("kind-dev")) is None
    monkeypatch.setenv("KUBECTL_CONTEXT", "kind-dev")
    assert k8s._plan_spec(_row("kind-dev")) is not None
