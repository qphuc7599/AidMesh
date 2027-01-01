from aidmesh.simulator.warnings import PriorVotes
from aidmesh.config import load_scenario
from aidmesh.simulator.experiment import run_experiment
from pathlib import Path


def test_distinct_fresh_notices_and_ambiguous_honest_vote():
    w = PriorVotes(7, 2)
    s = ("d", "tag", "intent")
    a, b, c = [w.sign(i, s, "other", 3) for i in range(3)]
    for x in (
        a,
        w.sign(2, s, "other", 8),
        w.sign(2, ("d", "tag2", "intent"), "other", 3),
        w.sign(2, ("d2", "tag", "intent"), "other", 3),
        (c[0], b[1]),
    ):
        assert not w.veto(s, 3, 7, [a, b, x])
    assert w.veto(s, 3, 7, [a, b, c])
    assert w.veto(s, 8, 9, [])


def test_off():
    c = load_scenario(Path("configs/confirmatory/core_w08_p24.yaml"))
    m = "aidmesh_transferable_rights"
    assert run_experiment(c, m) == run_experiment(c, m, warning_policy=False)
