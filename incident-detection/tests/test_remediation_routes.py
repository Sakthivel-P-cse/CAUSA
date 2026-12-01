import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from starlette.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.append(str(REPO_ROOT))

from dashboard.backend.main import app
from dashboard.backend.remediation_store import RemediationStore
from dashboard.backend.routers.remediation import get_rem_store


@pytest.fixture
def store(tmp_path, monkeypatch):
    for key in ("CAUSA_REMEDIATION_PG_DSN", "REMEDIATION_PGPASSWORD", "PGHOST", "CAUSA_PG_DSN"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("dashboard.backend.remediation_store.dsn_from_env", lambda: None)
    monkeypatch.setenv("CAUSA_REMEDIATION_ALLOW_FILE_STORE", "1")
    monkeypatch.setenv("CAUSA_REMEDIATION_STORE", str(tmp_path / "plans.json"))
    rem = RemediationStore()
    app.dependency_overrides[get_rem_store] = lambda: rem
    yield rem
    app.dependency_overrides.pop(get_rem_store, None)


@pytest.fixture
def client(store):
    return TestClient(app)


def _failed_plan(store, apply_result):
    row = store.create_proposed({"incident_id": "inc"})
    store.set_status(row["id"], "failed", apply_result=apply_result, expected=store.get(row["id"]))
    return row["id"]


@pytest.mark.parametrize("attempted", [True, None])
def test_attempted_or_unknown_plans_cannot_be_reapproved(store, client, attempted):
    plan_id = _failed_plan(store, {"attempted": attempted, "status": "failed"})

    response = client.post(f"/api/remediation/plans/{plan_id}/approve", json={})

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "already_attempted"
    assert store.get(plan_id)["status"] == "failed"


def test_unattempted_failure_can_be_reapproved(store, client):
    plan_id = _failed_plan(store, {"attempted": False, "status": "failed"})

    response = client.post(f"/api/remediation/plans/{plan_id}/approve", json={})

    assert response.status_code == 200
    assert store.get(plan_id)["status"] == "approved"


def test_expired_plan_is_marked_expired_instead_of_approved(store, client):
    past = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    spec = {
        "action": "config_patch",
        "target": {"cluster": "c", "namespace": "otel-demo", "kind": "ConfigMap", "name": "flagd-config"},
        "change": {"patch": {"x": 1}, "inverse": {"x": 0}},
        "expires_at": past,
    }
    plan_id = store.create_proposed({"incident_id": "inc", "plan_spec": spec})["id"]

    response = client.post(f"/api/remediation/plans/{plan_id}/approve", json={})

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "expired"
    assert store.get(plan_id)["status"] == "expired"


def test_cross_site_form_posts_are_rejected(store, client):
    plan_id = store.create_proposed({"incident_id": "inc"})["id"]

    forged = client.post(
        f"/api/remediation/plans/{plan_id}/reject",
        content=b"x=1",
        headers={"Content-Type": "text/plain"},
    )
    marked = client.post(f"/api/remediation/plans/{plan_id}/reject", headers={"X-Causa-Request": "1"})

    assert forged.status_code == 403
    assert forged.json()["detail"]["code"] == "csrf_rejected"
    assert marked.status_code == 200
    assert store.get(plan_id)["status"] == "rejected"


def test_regenerate_supersedes_the_previous_proposal(store):
    first = store.create_proposed({"incident_id": "inc"})
    second = store.create_proposed({"incident_id": "inc"})

    assert store.get(first["id"])["status"] == "superseded"
    assert store.get(second["id"])["status"] == "proposed"
