import os
import uuid

import pytest

DSN = os.getenv("CAUSA_TEST_PG_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="CAUSA_TEST_PG_DSN not set")


def test_poison_webhook_is_dead_lettered_and_the_queue_moves_on():
    import psycopg

    from ingest.trigger.state import IncidentStore

    store = IncidentStore(DSN, max_attempts=2)
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute("DELETE FROM trigger_webhooks")
    marker = uuid.uuid4().hex
    store.enqueue_webhook({"poison": marker})
    store.enqueue_webhook({"healthy": marker})

    for _ in range(2):
        with pytest.raises(RuntimeError):
            with store.claim_webhook() as payload:
                assert payload == {"poison": marker}
                raise RuntimeError("cannot process")

    with store.claim_webhook() as payload:
        assert payload == {"healthy": marker}

    with psycopg.connect(DSN, autocommit=True) as conn:
        dead = conn.execute(
            "SELECT attempts, last_error FROM trigger_webhooks_dead WHERE payload->>'poison' = %s",
            (marker,),
        ).fetchone()
        remaining = conn.execute("SELECT count(*) FROM trigger_webhooks").fetchone()[0]
    assert dead == (2, "cannot process")
    assert remaining == 0
    assert store.backlog_stats()["webhooks_dead"] >= 1


def test_early_resolution_does_not_block_other_webhooks_or_reopen_episode():
    from datetime import datetime, timedelta, timezone

    from ingest.trigger.state import IncidentStore

    store = IncidentStore(DSN)
    incident_id = f"episode-{uuid.uuid4().hex}"
    start = datetime.now(timezone.utc)
    end = start + timedelta(minutes=1)
    with store._connect() as conn:
        conn.execute("DELETE FROM trigger_webhooks")
    store.enqueue_webhook({"open": incident_id})
    store.enqueue_webhook({"resolve": incident_id})
    try:
        with store.claim_webhook() as first:
            assert first == {"open": incident_id}
            with store.claim_webhook() as second:
                assert second == {"resolve": incident_id}
                store.resolve_incident(incident_id, end, starts_at=start)
            store.open_incident(
                incident_id=incident_id, alert_name="test", alerted_service="checkout",
                namespace="demo", node=None, severity="critical",
                window_start=start, window_end=end, trace_id=None,
            )
        with store._connect() as conn:
            assert conn.execute(
                "SELECT status, resolved_at FROM incidents WHERE incident_id=%s", (incident_id,),
            ).fetchone() == ("resolved", end)
    finally:
        with store._connect() as conn:
            conn.execute("DELETE FROM incidents WHERE incident_id=%s", (incident_id,))
            conn.execute("DELETE FROM pending_incident_resolutions WHERE incident_id=%s", (incident_id,))


def test_failing_rca_trigger_is_abandoned_after_the_limit():
    import psycopg

    from rca.store import TRIGGERS_ABANDONED, RCAStore

    store = RCAStore(connect_factory=lambda: psycopg.connect(DSN, autocommit=True), max_trigger_attempts=2)
    incident = f"inc-{uuid.uuid4().hex}"
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute("DELETE FROM rca_trigger_queue")
    store.enqueue_trigger([incident])
    before = TRIGGERS_ABANDONED.value

    def fail(_incident_id):
        raise LookupError("incident not found")

    for _ in range(2):
        with pytest.raises(LookupError):
            store.process_trigger(fail)
        with psycopg.connect(DSN, autocommit=True) as conn:
            conn.execute("UPDATE rca_trigger_queue SET lease_until = NULL")

    with psycopg.connect(DSN, autocommit=True) as conn:
        left = conn.execute(
            "SELECT count(*) FROM rca_trigger_queue WHERE incident_id = %s", (incident,)
        ).fetchone()[0]
    assert left == 0
    assert TRIGGERS_ABANDONED.value == before + 1
    with psycopg.connect(DSN, autocommit=True) as conn:
        summary = conn.execute(
            "SELECT root_cause_summary FROM rca_reports WHERE incident_id = %s", (incident,)
        ).fetchone()
    assert summary and summary[0].startswith("RCA abstained: processing_failed")


def test_terminal_report_failure_keeps_rca_trigger(monkeypatch):
    import psycopg

    from rca.store import RCAStore

    def connect():
        return psycopg.connect(DSN, autocommit=True)

    def fail(_incident_id):
        raise LookupError("incident not found")

    def report_failed(*_args):
        raise RuntimeError("terminal report write failed")

    store = RCAStore(connect_factory=connect, max_trigger_attempts=1)
    incident = f"inc-{uuid.uuid4().hex}"
    with connect() as conn:
        conn.execute("DELETE FROM rca_trigger_queue")
    store.enqueue_trigger([incident])
    with monkeypatch.context() as patch:
        patch.setattr(store, "_record_abandoned", report_failed)
        with pytest.raises(RuntimeError, match="terminal report write failed"):
            store.process_trigger(fail)
    with connect() as conn:
        row = conn.execute("SELECT attempts FROM rca_trigger_queue WHERE incident_id = %s", (incident,))
        assert row.fetchone() == (0,)
        conn.execute("UPDATE rca_trigger_queue SET lease_until = NULL WHERE incident_id = %s", (incident,))
    with pytest.raises(LookupError):
        store.process_trigger(fail)
    with connect() as conn:
        assert conn.execute("SELECT 1 FROM rca_reports WHERE incident_id = %s", (incident,)).fetchone()
        assert not conn.execute("SELECT 1 FROM rca_trigger_queue WHERE incident_id = %s", (incident,)).fetchone()


def test_automatic_proposal_retries_from_saved_report(monkeypatch):
    import psycopg

    from remediation import auto
    from rca.store import RCAStore

    monkeypatch.setenv("CAUSA_REMEDIATION_AUTO_PROPOSE", "1")
    delivered = []

    def propose(report):
        delivered.append(report)
        if len(delivered) == 1:
            raise OSError("temporary proposal outage")
        return {"ok": True}

    monkeypatch.setattr(auto, "auto_remediate_from_report", propose)
    store = RCAStore(connect_factory=lambda: psycopg.connect(DSN, autocommit=True))
    incident = f"inc-{uuid.uuid4().hex}"
    with store._connect() as conn:
        conn.execute("DELETE FROM rca_trigger_queue")
        conn.execute(
            """INSERT INTO rca_reports (incident_id, alert_name, inference_evidence)
               VALUES (%s, 'saved', '{"scoring_artifact_sha256":"fixture"}')""",
            (incident,),
        )
    def analyze(_incident):
        pytest.fail("saved report should avoid rerunning RCA")

    store.enqueue_trigger([incident])
    try:
        with pytest.raises(OSError, match="temporary proposal outage"):
            store.process_trigger(analyze)
        with store._connect() as conn:
            conn.execute("UPDATE rca_trigger_queue SET lease_until = NULL WHERE incident_id=%s", (incident,))
        assert store.process_trigger(analyze)
        assert len(delivered) == 2
        assert delivered[1]["scoring_artifact_sha256"] == "fixture"
    finally:
        with store._connect() as conn:
            conn.execute("DELETE FROM rca_trigger_queue WHERE incident_id=%s", (incident,))
            conn.execute("DELETE FROM rca_reports WHERE incident_id=%s", (incident,))


def test_contaminated_window_preserves_existing_baseline():
    from datetime import datetime, timedelta, timezone

    from contracts import Baseline
    from ingest.trigger.state import IncidentStore

    store = IncidentStore(DSN)
    node = uuid.uuid4().hex
    key = (node, "error_rate")
    end = datetime.now(timezone.utc)
    start = end - timedelta(minutes=30)
    store.upsert_baselines({key: Baseline(median=0.01, mad=0.01, n=30)})
    try:
        with store._connect() as conn:
            conn.execute(
                "INSERT INTO incidents (incident_id, alert_name, triggered_at) VALUES (%s,'noise',%s)",
                (node, end),
            )
        with pytest.raises(ValueError, match="overlaps a recorded incident"):
            store.upsert_baselines({key: Baseline(median=0.9, mad=0.01, n=30)}, capture_window=(start, end))
        with store._connect() as conn:
            assert conn.execute("SELECT median FROM anomaly_baseline WHERE node=%s", (node,)).fetchone() == (0.01,)
    finally:
        with store._connect() as conn:
            conn.execute("DELETE FROM incidents WHERE incident_id=%s", (node,))
            conn.execute("DELETE FROM anomaly_baseline WHERE node=%s", (node,))
