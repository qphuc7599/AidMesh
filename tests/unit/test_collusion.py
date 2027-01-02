from scripts.collusion import fixture, record, valid, Ed25519PrivateKey


def test_checkpoint_and_collusion():
    assert fixture(33, "clean")["false_alarm"] == 0
    assert fixture(33, "false_count")["detected"] == 1
    assert fixture(33, "collusion")["detected"] == 0
    assert fixture(33, "offline")["unavailable"] == 1
    assert fixture(33, "stale")["reason"] == "checkpoint"
    k = Ed25519PrivateKey.generate()
    r = record(k, {"n": 1})
    r["body"]["n"] = 2
    assert not valid(k.public_key(), r)
