import os
import sys
import uuid
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.append(str(REPO_ROOT))

DSN = os.getenv("CAUSA_TEST_PG_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="CAUSA_TEST_PG_DSN not set")


@pytest.fixture
def seeded(monkeypatch):
    import psycopg

    monkeypatch.setenv("CAUSA_PG_DSN", DSN)
    suffix = uuid.uuid4().hex
    report_incident = f"inc-report-{suffix}"
    orphan_incident = f"inc-orphan-{suffix}"
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO incidents (incident_id, alert_name, alerted_service, window_start, window_end, status)"
            " VALUES (%s, 'A', 'cart', NOW(), NOW(), 'open'), (%s, 'B', 'cart', NOW(), NOW(), 'open')",
            (report_incident, orphan_incident),
        )
        report_id = conn.execute(
            "INSERT INTO rca_reports (alert_name, incident_id, root_cause_summary) VALUES ('A', %s, 'ok') RETURNING id::text",
            (report_incident,),
        ).fetchone()[0]
    return report_id, report_incident, orphan_incident


def test_single_lookups_return_the_requested_incident(seeded):
    from dashboard.backend.db import DashboardStore

    report_id, report_incident, orphan_incident = seeded
    store = DashboardStore()

    assert store.get_report(report_id)["incident_id"] == report_incident
    assert store.get_report(report_incident)["id"] == report_id
    assert store.get_history_item(orphan_incident)["incident_id"] == orphan_incident
    assert store.get_report("does-not-exist") is None


def test_unfiltered_listing_still_returns_everything(seeded):
    from dashboard.backend.db import DashboardStore

    _, report_incident, orphan_incident = seeded
    ids = {item["incident_id"] for item in DashboardStore().list_incidents_joined()}

    assert {report_incident, orphan_incident} <= ids
