import json
import logging

from runtime.logsetup import JsonFormatter


def test_json_formatter_carries_correlation_fields():
    record = logging.LogRecord("t", logging.WARNING, __file__, 1, "plan %s failed", ("x",), None)
    record.plan_id = "p-1"
    record.incident_id = "inc-9"
    line = json.loads(JsonFormatter().format(record))
    assert line["msg"] == "plan x failed"
    assert line["plan_id"] == "p-1"
    assert line["incident_id"] == "inc-9"
    assert line["level"] == "WARNING"


def test_json_formatter_omits_absent_correlation_fields():
    record = logging.LogRecord("t", logging.INFO, __file__, 1, "hello", (), None)
    line = json.loads(JsonFormatter().format(record))
    assert "plan_id" not in line and "incident_id" not in line
