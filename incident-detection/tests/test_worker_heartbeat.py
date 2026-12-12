import time

from remediation.worker import write_heartbeat


def test_heartbeat_records_current_time(tmp_path):
    path = tmp_path / "beat"
    write_heartbeat(str(path))
    assert abs(float(path.read_text()) - time.time()) < 5
    readiness = path.with_suffix(".ready")
    assert not readiness.exists()
    write_heartbeat(str(path), ready=True)
    assert readiness.read_text() == path.read_text()


def test_heartbeat_write_failure_does_not_raise(tmp_path):
    write_heartbeat(str(tmp_path / "missing-dir" / "beat"))
