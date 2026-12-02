import sys
from pathlib import Path

import pytest
from starlette.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.append(str(REPO_ROOT))

from dashboard.backend.main import app
from dashboard.backend.remediation_store import RemediationStore
from dashboard.backend.routers.remediation import get_rem_store


SPEC = {
    "action": "config_patch",
    "target": {"cluster": "c", "namespace": "otel-demo", "kind": "ConfigMap", "name": "flagd-config"},
    "change": {"patch": {"x": 1}, "inverse": {"x": 0}},
    "confidence": 0.9,
    "required_approvals": 2,
}


@pytest.fixture
def rem(tmp_path, monkeypatch):
    for key in ("CAUSA_REMEDIATION_PG_DSN", "REMEDIATION_PGPASSWORD", "PGHOST", "CAUSA_PG_DSN"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("dashboard.backend.remediation_store.dsn_from_env", lambda: None)
    monkeypatch.setenv("CAUSA_REMEDIATION_ALLOW_FILE_STORE", "1")
    monkeypatch.setenv("CAUSA_REMEDIATION_STORE", str(tmp_path / "plans.json"))
    monkeypatch.setenv("CAUSA_TRUSTED_IDENTITY_HEADER", "X-Auth-Request-Email")
    from remediation import policy
    monkeypatch.setattr(policy.runtime_profile, "supports_action", lambda node, action: True)
    store = RemediationStore()
    app.dependency_overrides[get_rem_store] = lambda: store
    yield store
    app.dependency_overrides.pop(get_rem_store, None)


def _approve(client, plan_id, who):
    return client.post(
        f"/api/remediation/plans/{plan_id}/approve",
        json={},
        headers={"X-Auth-Request-Email": who},
    )


def test_second_distinct_approver_is_required(rem):
    plan_id = rem.create_proposed({"incident_id": "inc", "plan_spec": SPEC})["id"]
    client = TestClient(app)

    first = _approve(client, plan_id, "alice@example.org")
    assert first.status_code == 202
    assert first.json()["approvals"] == 1
    assert rem.get(plan_id)["status"] == "proposed"

    second = _approve(client, plan_id, "bob@example.org")
    assert second.status_code == 200
    assert rem.get(plan_id)["status"] == "approved"


def test_same_approver_cannot_vote_twice(rem):
    plan_id = rem.create_proposed({"incident_id": "inc", "plan_spec": SPEC})["id"]
    client = TestClient(app)
    _approve(client, plan_id, "alice@example.org")

    again = _approve(client, plan_id, "alice@example.org")

    assert again.status_code == 409
    assert again.json()["detail"]["code"] == "already_voted"
    assert rem.get(plan_id)["status"] == "proposed"


def test_automation_never_approves_a_plan_needing_humans(monkeypatch):
    from remediation.plan_schema import TypedPlanSpec
    from remediation.policy import check_plan_executable

    spec = TypedPlanSpec.from_dict(SPEC)
    decision = check_plan_executable(spec, for_auto=True)
    assert not decision.allowed
    assert decision.code == "needs_approvals"


def test_only_listed_approvers_can_approve(rem, monkeypatch):
    monkeypatch.setenv("CAUSA_APPROVERS", "alice@example.org,bob@example.org")
    plan_id = rem.create_proposed({"incident_id": "inc-roles", "plan_spec": SPEC})["id"]
    client = TestClient(app)

    outsider = _approve(client, plan_id, "mallory@example.org")
    assert outsider.status_code == 403
    assert outsider.json()["detail"]["code"] == "not_an_approver"
    assert rem.get(plan_id)["status"] == "proposed"
