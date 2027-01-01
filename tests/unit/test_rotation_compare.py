from scripts.h3_round import integer, world
from scripts.rank_round import transition
from fractions import Fraction as F


def test_rotate():
    p = world(200001, 0.2, 0.35)
    x = {g: {k: min(F(1, 2), p.demand[g][k]) for k in p.categories} for g in p.groups}
    a = integer(p, x, "shared")
    assert a == integer(p, dict(reversed(list(x.items()))), "shared")
    assert a == integer(p, a, "shared")
    assert transition(1, 2, 2, 1) == "loss_to_win"
    assert transition(1, 1, 1, 2) == "tie_to_loss"
