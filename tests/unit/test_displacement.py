from scripts.displacement import classify


def test_split():
    x, y = {0, 1, 2}, {3, 4}
    assert classify(x, y, 5) == classify(y, x, 5) == "split"
    assert classify(set(), set(), 5) == "insufficient"
    assert classify(x | y, set(), 5) == "quorum"
