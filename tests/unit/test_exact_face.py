from fractions import Fraction as F
import pytest
from aidmesh.allocator.full_box import certified_lp, lexicographic_full_box
from aidmesh.allocator.progressive_fill import PackingProblem
from aidmesh.allocator.verify_face import check


@pytest.mark.parametrize("a,b", [(0, 2), (1, 2), (1, 1), (0, 0), (F(1, 10**8), 2)])
def test_support_against_group_oracle(a, b):
    def solve(groups):
        p = PackingProblem(
            "independent",
            {g: {"a": int(g == "A"), "b": int(g == "B")} for g in groups},
            {"a": a, "b": b},
            {"A": 1, "B": 1},
            {"a": 1, "b": 1},
            {g: {"a": int(g == "A"), "b": int(g == "B")} for g in groups},
        )
        return lexicographic_full_box(p)

    r = solve("AB")
    assert r.ratios == solve("BA").ratios == {"A": min(a, 1), "B": min(b, 1)}
    for c in r.certificates:
        assert check(c)
        if "fixed" not in c:
            continue
        for i, g in enumerate(c["active"]):
            objective = c["A_ub"][i - len(c["active"])][:-1] + ["0"]
            x, proof = certified_lp(
                objective,
                c["A_ub"],
                c["b_ub"],
                c["A_eq"],
                c["b_eq"],
                c["bounds"][:-1] + [(c["level"], c["level"])],
            )
            assert check(proof)
            if g in c["fixed"]:
                assert -F(proof["objective"]) == F(c["level"])
    with pytest.raises(ValueError):
        check(dict(r.certificates[0], objective="12345"))
    with pytest.raises(ValueError):
        check(dict(r.certificates[0], fixed=[]))
