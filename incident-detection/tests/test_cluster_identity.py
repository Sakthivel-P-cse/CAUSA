from remediation.apply import k8s


def _row(cluster):
    return {"plan_spec": {
        "action": "config_patch",
        "target": {"cluster": cluster, "namespace": "otel-demo", "kind": "ConfigMap", "name": "flagd-config"},
        "change": {"patch": {"x": 1}, "inverse": {"x": 0}},
    }}


def test_configured_identity_is_used_without_a_kubeconfig(monkeypatch):
    for key in ("CONTEXT", "KUBECTL_CONTEXT"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("CAUSA_CLUSTER_NAME", "prod-east")
    monkeypatch.setattr(k8s, "_kubectl", lambda *a, **k: (1, "", "no kubeconfig"))

    assert k8s._plan_spec(_row("prod-east")) is not None
    assert k8s._plan_spec(_row("staging")) is None


def test_unconfigured_identity_falls_back_to_current_context(monkeypatch):
    for key in ("CAUSA_CLUSTER_NAME", "CONTEXT", "KUBECTL_CONTEXT"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(k8s, "_kubectl", lambda *a, **k: (0, "kind-dev\n", ""))

    assert k8s._plan_spec(_row("kind-dev")) is not None
    assert k8s._plan_spec(_row("kind-gcp-demo-test")) is None
