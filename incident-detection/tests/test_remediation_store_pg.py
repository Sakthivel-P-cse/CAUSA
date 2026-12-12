import os
import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.append(str(REPO_ROOT))

DSN = os.getenv("CAUSA_TEST_PG_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="CAUSA_TEST_PG_DSN not set")


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setenv("CAUSA_REMEDIATION_PG_DSN", DSN)
    from dashboard.backend.remediation_store import RemediationStore

    return RemediationStore()


def _incident() -> str:
    return f"inc-{uuid.uuid4().hex}"


def test_regenerating_an_identical_spec_supersedes_instead_of_failing(store):
    incident = _incident()
    plan = {"incident_id": incident, "plan_spec": {"v": 1}, "idempotency_key": uuid.uuid4().hex}
    first = store.create_proposed(plan)
    second = store.create_proposed(plan)

    assert store.get(first["id"])["status"] == "superseded"
    assert store.get(second["id"])["status"] == "proposed"


def test_concurrent_proposals_leave_exactly_one_proposed(store):
    incident = _incident()
    threads = [
        threading.Thread(target=store.create_proposed, args=({"incident_id": incident, "plan_spec": {"v": 2}},))
        for _ in range(6)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(store.list_plans(incident_id=incident, status="proposed")) == 1


def test_identical_key_is_refused_while_a_plan_is_active(store):
    from dashboard.backend.remediation_store import StaleStateError

    incident = _incident()
    plan = {"incident_id": incident, "plan_spec": {"v": 3}, "idempotency_key": uuid.uuid4().hex}
    row = store.create_proposed(plan)
    store.set_status(row["id"], "approved", expected=store.get(row["id"]))

    with pytest.raises(StaleStateError):
        store.create_proposed(plan)
    assert store.get(row["id"])["status"] == "approved"


def test_claim_sweeps_expired_proposals(store):
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    row = store.create_proposed({"incident_id": _incident(), "plan_spec": {"v": 4}, "expires_at": past})
    store.claim_next(f"worker-{uuid.uuid4().hex[:6]}")

    expired = store.get(row["id"])
    assert expired["status"] == "expired"
    assert "expired" in [event["event_type"] for event in expired["events"]]


def test_concurrent_votes_advance_quorum_from_the_same_snapshot(store):
    row = store.create_proposed({"incident_id": _incident(), "plan_spec": {"required_approvals": 2}})
    ready = threading.Barrier(2)

    def vote(actor):
        ready.wait(timeout=5)
        return store.record_approval(row, actor, 2, {"alice", "bob"})[1]

    with ThreadPoolExecutor(max_workers=2) as executor:
        assert sorted(executor.map(vote, ("alice", "bob"))) == [1, 2]

    approved = store.get(row["id"])
    assert approved["status"] == "approved"
    assert [event["event_type"] for event in approved["events"]] == [
        "proposed", "approval_vote", "approval_vote", "approved"
    ]


def test_changed_spec_resets_votes_on_the_existing_proposal(store):
    plan = {"incident_id": _incident(), "plan_spec": {"version": 1}}
    row = store.upsert_proposed(plan)
    assert store.record_approval(row, "alice", 2, set())[1] == 1
    refreshed = store.upsert_proposed({**plan, "plan_spec": {"version": 2}})
    assert refreshed["id"] == row["id"]
    updated, votes, _ = store.record_approval(refreshed, "bob", 2, set())
    assert votes == 1
    assert updated["status"] == "proposed"
    assert store.record_approval(updated, "alice", 2, set())[0]["status"] == "approved"
