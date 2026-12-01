import pytest

from dashboard.backend.remediation_store import RemediationStore, StaleStateError


@pytest.fixture
def store(tmp_path, monkeypatch):
    for key in ("CAUSA_REMEDIATION_PG_DSN", "REMEDIATION_PGPASSWORD", "PGHOST", "CAUSA_PG_DSN"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("dashboard.backend.remediation_store.dsn_from_env", lambda: None)
    monkeypatch.setenv("CAUSA_REMEDIATION_ALLOW_FILE_STORE", "1")
    monkeypatch.setenv("CAUSA_REMEDIATION_STORE", str(tmp_path / "plans.json"))
    return RemediationStore()


def test_approval_refuses_a_plan_whose_spec_changed_after_review(store):
    plan = store.create_proposed({"incident_id": "inc-1", "plan_spec": {"v": 1}})
    reviewed = store.get(plan["id"])
    store.upsert_proposed({"incident_id": "inc-1", "plan_spec": {"v": 2}})

    with pytest.raises(StaleStateError):
        store.set_status(plan["id"], "approved", expected=reviewed)
    assert store.get(plan["id"])["status"] == "proposed"


def test_refresh_never_reverts_a_decided_plan(store):
    plan = store.create_proposed({"incident_id": "inc-2", "plan_spec": {"v": 1}})
    stale = store.list_plans(incident_id="inc-2", status="proposed")[0]
    store.set_status(plan["id"], "approved", expected=store.get(plan["id"]))

    assert store._update({**stale, "plan_spec": {"v": 2}}, expected=stale) is False
    row = store.get(plan["id"])
    assert row["status"] == "approved"
    assert row["plan_spec"] == {"v": 1}
