from contracts import NodeKind, Role, RootCauseCandidate, SignalScores
from remediation.apply.github_pr import open_draft_pr
from remediation.branches.applogic import propose_code_fix_pr


def test_traversal_service_name_reads_nothing_and_builds_no_plan():
    candidate = RootCauseCandidate(
        node_id="../../etc/passwd",
        node_kind=NodeKind.SERVICE,
        score=0.9,
        confidence=0.9,
        role=Role.ORIGIN,
        signals=SignalScores(T=1.0, D=0.5, P=0.5),
    )

    result = propose_code_fix_pr(candidate, incident_id="inc")

    assert result["executable"] is False
    assert "plan_spec" not in result
    assert "solution" not in result


def test_pr_writer_ignores_plan_repo_without_configured_repo(monkeypatch, tmp_path):
    monkeypatch.delenv("CAUSA_REMEDIATION_REPO", raising=False)
    monkeypatch.setenv("CAUSA_GITHUB_PR_ENABLED", "1")
    plan = {"plan_spec": {"change": {"patch": {"repo": str(tmp_path), "path": "x.txt"}}}}

    result = open_draft_pr(plan)

    assert result["attempted"] is False
    assert list(tmp_path.iterdir()) == []
