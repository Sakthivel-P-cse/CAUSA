import sys
import threading
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.append(str(REPO_ROOT))

from dashboard.backend import notify
from dashboard.backend.remediation_store import RemediationStore


@pytest.fixture
def store(tmp_path, monkeypatch):
    for key in ("CAUSA_REMEDIATION_PG_DSN", "REMEDIATION_PGPASSWORD", "PGHOST", "CAUSA_PG_DSN"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("dashboard.backend.remediation_store.dsn_from_env", lambda: None)
    monkeypatch.setenv("CAUSA_REMEDIATION_ALLOW_FILE_STORE", "1")
    monkeypatch.setenv("CAUSA_REMEDIATION_STORE", str(tmp_path / "plans.json"))
    return RemediationStore()


def _capture(monkeypatch):
    sent = []
    done = threading.Event()

    class Response:
        def raise_for_status(self):
            return None

    def fake_post(url, json, timeout):
        sent.append((url, json))
        done.set()
        return Response()

    monkeypatch.setattr(notify.httpx, "post", fake_post)
    return sent, done


def test_status_events_are_posted_to_the_webhook(store, monkeypatch):
    monkeypatch.setenv("CAUSA_NOTIFY_WEBHOOK_URL", "http://hooks.example/notify")
    sent, done = _capture(monkeypatch)

    store.add_event("plan-1", "failed", {"error": "boom"})

    assert done.wait(2)
    url, body = sent[0]
    assert url == "http://hooks.example/notify"
    assert body["plan_id"] == "plan-1" and body["event"] == "failed"
    assert set(body) == {"text", "plan_id", "event"}


def test_internal_events_and_unset_webhook_send_nothing(store, monkeypatch):
    sent, _ = _capture(monkeypatch)
    monkeypatch.delenv("CAUSA_NOTIFY_WEBHOOK_URL", raising=False)
    store.add_event("plan-1", "failed", {})
    monkeypatch.setenv("CAUSA_NOTIFY_WEBHOOK_URL", "http://hooks.example/notify")
    store.add_event("plan-1", "policy_check", {})

    assert sent == []


def test_webhook_failures_never_break_the_state_change(store, monkeypatch):
    monkeypatch.setenv("CAUSA_NOTIFY_WEBHOOK_URL", "http://hooks.example/notify")
    raised = threading.Event()

    def boom(url, json, timeout):
        raised.set()
        raise RuntimeError("down")

    monkeypatch.setattr(notify.httpx, "post", boom)
    plan = store.create_proposed({"incident_id": "inc-n"})

    assert raised.wait(2)
    assert store.get(plan["id"])["status"] == "proposed"
