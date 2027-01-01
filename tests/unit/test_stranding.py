from scripts.stranding import transfer


def test_balance():
    for seed in range(10):
        for a in (0, 1):
            r = transfer(seed, a)
            assert r["source"] + r["destination"] + r["locked"] == 10
