from classify.classifier import _score_from_logs
from contracts import FaultClass


def test_keywords_match_whole_words_only():
    assert _score_from_logs(["connected to localhost"])[FaultClass.INFRA] == 0.0
    assert _score_from_logs(["debug build started"])[FaultClass.APP_LOGIC] == 0.0
    assert _score_from_logs(["host unreachable"])[FaultClass.INFRA] == 1.0


def test_repeated_log_lines_contribute_a_bounded_score():
    assert _score_from_logs(["timeout"] * 50)[FaultClass.DEPENDENCY] == 5.0
