from scripts.risk_response import run, interval, START, TARGET, SEEN, STATIC


def test_edges(tmp_path):
    assert interval(0.5) == 1800000000
    a, b = [run((tmp_path, "fixture", START, 0.6, 0, m)) for m in [STATIC, TARGET]]
    assert a["completed_requests"] == b["completed_requests"]
    assert a["exposure_cap_ratio"] is None and a["fallback_releases"] == 0
