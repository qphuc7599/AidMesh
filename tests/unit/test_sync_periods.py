from scripts.sync_periods import run, interval, START, TARGET, SEEN, STATIC


def test_edges(tmp_path):
    assert interval(0.5) == 1800000000
    r = run((tmp_path, "fixture", START, 48, 0.5, SEEN))
    assert r["useful"] == 0 and r["seen_tag_payload_bytes"] == 0
