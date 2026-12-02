import urllib.request

from remediation import nim_client


def test_exhausted_proposal_budget_makes_no_network_call(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "test-key")
    calls = []
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: calls.append(a) or None)
    with nim_client.proposal_budget(seconds=-1):
        content, error, _ = nim_client.chat_completions([{"role": "user", "content": "x"}])
    assert content is None
    assert error == "NIM proposal budget exhausted"
    assert calls == []


def test_call_timeout_is_capped_by_remaining_budget(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "test-key")
    seen = {}

    def fake_urlopen(req, timeout):
        seen["timeout"] = timeout
        raise OSError("stop")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with nim_client.proposal_budget(seconds=5):
        nim_client.chat_completions([{"role": "user", "content": "x"}], timeout_s=180)
    assert seen["timeout"] <= 5
