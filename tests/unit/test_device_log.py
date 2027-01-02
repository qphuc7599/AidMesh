from scripts.device_log import log, offset_error, joules
import pytest


def test_device_log(tmp_path):
    p = tmp_path / "test"
    log(p, "A1", "site", "request", 42)
    assert "request" in p.read_text()
    assert offset_error(-1, 2, 4) == 5
    assert joules([(0, 2), (2, 4)]) == 6
    with pytest.raises(ValueError):
        joules([(2, 1), (1, 2)])
