from scripts.time_windows import grid


def test_campaign_edges():
    rows = grid()
    assert len(rows) == 25 and sum(r["accepted"] for r in rows) == 10
    assert rows[-2]["stage"] == "handoff"
    assert rows[-1]["stage"] == "init"
