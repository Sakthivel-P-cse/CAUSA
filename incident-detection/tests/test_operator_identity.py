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


def _proposed(rem):
    return rem.create_proposed({"incident_id": "inc-id"})["id"]


def test_trusted_header_is_required_when_configured(rem, monkeypatch):
    monkeypatch.setenv("CAUSA_TRUSTED_IDENTITY_HEADER", "X-Auth-Request-Email")
    plan_id = _proposed(rem)
    response = TestClient(app).post(f"/api/remediation/plans/{plan_id}/reject", json={})
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "unauthenticated"
    assert rem.get(plan_id)["status"] == "proposed"


def test_trusted_header_overrides_body_identity(rem, monkeypatch):
    monkeypatch.setenv("CAUSA_TRUSTED_IDENTITY_HEADER", "X-Auth-Request-Email")
    plan_id = _proposed(rem)
    response = TestClient(app).post(
        f"/api/remediation/plans/{plan_id}/reject",
        json={"decided_by": "someone-else"},
        headers={"X-Auth-Request-Email": "alice@example.org"},
    )
    assert response.status_code == 200
    assert rem.get(plan_id)["decided_by"] == "alice@example.org"


def test_unconfigured_identity_is_marked_unauthenticated(rem, monkeypatch):
    monkeypatch.delenv("CAUSA_TRUSTED_IDENTITY_HEADER", raising=False)
    plan_id = _proposed(rem)
    response = TestClient(app).post(f"/api/remediation/plans/{plan_id}/reject", json={"decided_by": "bob"})
    assert response.status_code == 200
    assert rem.get(plan_id)["decided_by"] == "unauthenticated:bob"


def test_whoami_reports_the_proxy_identity(monkeypatch):
    monkeypatch.setenv("CAUSA_TRUSTED_IDENTITY_HEADER", "X-Auth-Request-Email")
    client = TestClient(app)
    assert client.get("/api/whoami").status_code == 401
    body = client.get("/api/whoami", headers={"X-Auth-Request-Email": "alice@example.org"}).json()
    assert body == {"identity": "alice@example.org", "authenticated": True}


def test_whoami_without_a_proxy_is_unauthenticated(monkeypatch):
    monkeypatch.delenv("CAUSA_TRUSTED_IDENTITY_HEADER", raising=False)
    body = TestClient(app).get("/api/whoami").json()
    assert body == {"identity": "unauthenticated:operator", "authenticated": False}
