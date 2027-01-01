from scripts.contact_filters import mask, merge
import pytest


def test_membership_and_age():
    q = mask("a", 128)
    assert 0 < q <= 2**128 - 1
    s = "campaign:k4:128"
    payload = dict(scope=s, filter=format(q, "x"))
    assert merge(0, s, payload, 2, 3) == q
    assert merge(2**128 - 1, s, payload, 2, 3) == 2**128 - 1
    assert mask("b", 128) & q != mask("b", 128)
    for scope, t in [(s, 4), ("other:k4:128", 1)]:
        with pytest.raises(ValueError):
            merge(0, scope, payload, t, 3)
