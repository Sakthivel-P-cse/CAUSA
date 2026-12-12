from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from dashboard.backend.routers import incidents, stats


def test_naive_bounds_are_rejected(monkeypatch):
    store = SimpleNamespace(list_incidents_joined=lambda: [{'triggered_at': '2026-01-01T00:00:00Z', 'has_rca': True}])
    monkeypatch.setattr(stats, 'get_acks', lambda: {})
    with pytest.raises(HTTPException) as exc:
        stats.get_stats(service=None, minutes=10, start=datetime(2025, 1, 1), end=None, store=store)
    assert exc.value.status_code == 422
    with pytest.raises(HTTPException) as exc:
        incidents.list_incidents(q=None, service=None, failure_type=None, severity=None, status='all', min_confidence=None, sort='newest', limit=25, offset=0, start=datetime(2025, 1, 1), end=None, store=store)
    assert exc.value.status_code == 422


def test_snooze_invalid_duration_is_rejected():
    store = SimpleNamespace(get_report=lambda _: {'id': 'one'})
    with pytest.raises(HTTPException) as exc:
        incidents.post_snooze(SimpleNamespace(headers={}), 'one', {'minutes': 'later'}, store)
    assert exc.value.status_code == 422


def test_stream_includes_active_beyond_first_fifty(monkeypatch):
    import asyncio
    import json
    rows = [{'id': str(i), 'incident_status': 'resolved'} for i in range(50)] + [{'id': 'active', 'incident_status': 'open'}]
    monkeypatch.setattr(incidents, 'get_acks', lambda keys: {})
    store = SimpleNamespace(list_incidents_joined=lambda **_: rows)
    request = SimpleNamespace(is_disconnected=lambda: asyncio.sleep(0, result=False))
    async def first_event():
        response = await incidents.stream_incidents(request, store)
        return await response.body_iterator.__anext__()
    event = asyncio.run(first_event())
    assert any(item['id'] == 'active' for item in json.loads(event.split('data: ', 1)[1])['items'])


def test_lifecycle_is_applied_before_pagination(monkeypatch):
    rows = [
        {'id': 'first', 'incident_status': 'resolved', 'triggered_at': '2026-01-02T00:00:00Z'},
        {'id': 'later', 'incident_status': 'open', 'triggered_at': '2026-01-01T00:00:00Z'},
    ]
    monkeypatch.setattr(incidents, 'get_acks', lambda keys: {})
    store = SimpleNamespace(list_incidents_joined=lambda **_: rows)
    page = incidents.list_incidents(
        q=None, service=None, failure_type=None, severity=None, status='all', min_confidence=None,
        sort='newest', limit=1, offset=0, start=None, end=None, lifecycle='active', store=store,
    )
    assert [item['id'] for item in page['items']] == ['later']
    assert page['total'] == 1
    assert page['facets']['lifecycle'] == {'resolved': 1, 'active': 1}
