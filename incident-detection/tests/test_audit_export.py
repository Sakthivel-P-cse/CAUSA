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


@pytest.fixture
def rem(tmp_path, monkeypatch):
    for key in ("CAUSA_REMEDIATION_PG_DSN", "REMEDIATION_PGPASSWORD", "PGHOST", "CAUSA_PG_DSN"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("dashboard.backend.remediation_store.dsn_from_env", lambda: None)
    monkeypatch.setenv("CAUSA_REMEDIATION_ALLOW_FILE_STORE", "1")
    monkeypatch.setenv("CAUSA_REMEDIATION_STORE", str(tmp_path / "plans.json"))
    store = RemediationStore()
    app.dependency_overrides[get_rem_store] = lambda: store
    yield store
    app.dependency_overrides.pop(get_rem_store, None)


def test_audit_export_returns_plan_decisions_and_approvers(rem):
    plan = rem.create_proposed({"incident_id": "inc-audit"})
    rem.add_event(plan["id"], "approval_vote", {"decided_by": "alice"})
    client = TestClient(app)

    response = client.get(f"/api/remediation/plans/{plan['id']}/audit.json")

    assert response.status_code == 200
    body = response.json()
    assert body["plan_id"] == plan["id"]
    assert body["incident_id"] == "inc-audit"
    assert body["approvers"] == ["alice"]
    assert "proposed" in [event["event_type"] for event in body["events"]]


def test_audit_export_unknown_plan_is_404(rem):
    response = TestClient(app).get("/api/remediation/plans/nope/audit.json")
    assert response.status_code == 404
