"""Regression tests for production safety controls."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from dashboard.backend.remediation_store import RemediationStore
from remediation.auto import auto_remediate_from_report
from remediation.calibration_gate import automation_calibrated


def _clear_pg(monkeypatch) -> None:
    for name in (
        "CAUSA_PG_DSN",
        "PGHOST",
        "PGPORT",
        "PGDATABASE",
        "PGUSER",
        "PGPASSWORD",
    ):
        monkeypatch.delenv(name, raising=False)


def test_automation_defaults_off(monkeypatch):
    monkeypatch.delenv("CAUSA_REMEDIATION_AUTO_PROPOSE", raising=False)
    monkeypatch.delenv("CAUSA_REMEDIATION_AUTO_APPLY", raising=False)
    result = auto_remediate_from_report({"incident_id": "inc-safe-default"})
    assert result == {"skipped": True, "reason": "auto_propose_disabled"}


def test_remediation_store_requires_postgres_by_default(monkeypatch):
    _clear_pg(monkeypatch)
    monkeypatch.delenv("CAUSA_REMEDIATION_ALLOW_FILE_STORE", raising=False)
    with pytest.raises(RuntimeError, match="Postgres is required"):
        RemediationStore()


def test_development_file_store_enforces_worker_ownership(monkeypatch, tmp_path):
    _clear_pg(monkeypatch)
    monkeypatch.setenv("CAUSA_REMEDIATION_ALLOW_FILE_STORE", "1")
    monkeypatch.setenv("CAUSA_REMEDIATION_STORE", str(tmp_path / "plans.json"))
    store = RemediationStore()
    plan = store.create_proposed(
        {
            "incident_id": "inc-lease",
            "candidate_node": "payment",
            "fault_class": "Resource",
            "action": "scale_up",
            "depth": "deep",
        }
    )
    store.set_status(plan["id"], "approved", decided_by="test")
    claimed = store.claim_next("worker-a", lease_seconds=60)
    assert claimed and claimed["claimed_by"] == "worker-a"
    with pytest.raises(RuntimeError, match="no longer owns"):
        store.set_status_if_owned(plan["id"], "executing", "worker-b")
    assert store.set_status_if_owned(plan["id"], "executing", "worker-a")["status"] == "executing"

    expired = store.get(plan["id"])
    expired["lease_until"] = (
        datetime.now(timezone.utc) - timedelta(seconds=1)
    ).isoformat()
    store._update(expired)
    with pytest.raises(RuntimeError, match="no longer owns"):
        store.set_status_if_owned(plan["id"], "succeeded", "worker-a")
    assert store.claim_next("worker-b", lease_seconds=60) is None
    failed = store.get(plan["id"])
    assert failed["status"] == "failed"
    assert "operator review required" in failed["apply_result"]["error"]
    with pytest.raises(RuntimeError, match="no longer owns"):
        store.heartbeat(plan["id"], "worker-a")


@pytest.mark.parametrize("status", ["claimed", "observing"])
def test_lease_recovery_only_reclaims_before_execution(monkeypatch, tmp_path, status):
    _clear_pg(monkeypatch)
    monkeypatch.setenv("CAUSA_REMEDIATION_ALLOW_FILE_STORE", "1")
    monkeypatch.setenv("CAUSA_REMEDIATION_STORE", str(tmp_path / "plans.json"))
    store = RemediationStore()
    plan = store.create_proposed({"incident_id": "inc-recovery"})
    store.set_status(plan["id"], "approved")
    store.claim_next("worker-a")
    row = store.get(plan["id"])
    row.update(status=status, lease_until=(datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat())
    if status == "observing":
        row["apply_result"] = {"attempted": True, "mode": "restart"}
    store._update(row)

    reclaimed = store.claim_next("worker-b")
    if status == "claimed":
        assert reclaimed["claimed_by"] == "worker-b"
    else:
        assert reclaimed is None
        result = store.get(plan["id"])
        assert result["status"] == "failed"
        assert result["apply_result"]["mode"] == "restart"


def test_calibration_gate_requires_real_sample_count(tmp_path):
    artifact = tmp_path / "fit.json"
    artifact.write_text(
        json.dumps(
            {
                "artifact_ready": True,
                "split_version": "rca-run-grouped-v2",
                "dataset_sha256": "a" * 64,
                "n": 30,
                "best_weights": {"w_T": 0.4, "w_D": 0.3, "w_P": 0.3},
                "calibration": {
                    "n": 30,
                    "mapping": [[i / 10, i / 10] for i in range(10)],
                },
                "holdout": {"ranking": {"n": 10}},
            }
        ),
        encoding="utf-8",
    )
    assert automation_calibrated(artifact)
    raw = json.loads(artifact.read_text(encoding="utf-8"))
    from scoring.fitted_weights import artifact_sha256

    assert automation_calibrated(artifact, expected_sha256=artifact_sha256(raw))
    assert not automation_calibrated(artifact, expected_sha256="b" * 64)
    raw["calibration"]["n"] = 3
    artifact.write_text(json.dumps(raw), encoding="utf-8")
    assert not automation_calibrated(artifact)
