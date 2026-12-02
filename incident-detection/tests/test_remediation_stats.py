import pytest

from dashboard.backend.remediation_store import RemediationStore


@pytest.fixture
def store(tmp_path, monkeypatch):
    for key in ("CAUSA_REMEDIATION_PG_DSN", "REMEDIATION_PGPASSWORD", "PGHOST", "CAUSA_PG_DSN"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("dashboard.backend.remediation_store.dsn_from_env", lambda: None)
    monkeypatch.setenv("CAUSA_REMEDIATION_ALLOW_FILE_STORE", "1")
    monkeypatch.setenv("CAUSA_REMEDIATION_STORE", str(tmp_path / "plans.json"))
    return RemediationStore()


def test_stats_count_every_plan_not_only_the_first_page(store):
    for index in range(520):
        store.create_proposed({"incident_id": f"inc-{index}", "fault_class": "Infra"})

    stats = store.stats()

    assert stats["total"] == 520
    assert stats["awaiting_review"] == 520
    assert stats["by_fault_class"] == {"Infra": 520}
