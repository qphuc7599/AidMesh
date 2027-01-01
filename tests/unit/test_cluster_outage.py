from dataclasses import replace
from aidmesh.simulator.experiment import (
    _world,
    _donor_reachable,
    _reachable_witnesses,
    run_experiment,
)
from aidmesh.config import load_scenario


def test_cuts():
    c = load_scenario("configs/confirmatory/core_w08_p24.yaml")
    c["quorum"]["witness_availability"] = 1
    n = c["network"]
    a = replace(_world(c)[0], created_us=n["partition_us"] - 1, site=0)
    assert len(_reachable_witnesses(c, a)) == 7
    n["outage_profile"] = "cluster"
    assert _reachable_witnesses(c, a) == (0, 3, 6)
    assert _donor_reachable(n, a, "site-3") and not _donor_reachable(n, a, "site-1")
    b = replace(a, created_us=n["partition_us"])
    assert len(_reachable_witnesses(c, b)) == 7 and _donor_reachable(n, b, "site-1")
    n["outage_profile"] = "isolated"
    assert not _reachable_witnesses(c, a) and not _donor_reachable(n, a, "site-3")
    assert len(_reachable_witnesses(c, b)) == 7
    n["outage_profile"] = "zero"
    c["fallback"].update(enabled=False, total_rights=0, transfer_enabled=False)
    c["population"]["beneficiaries"] = 10
    assert run_experiment(c, "aidmesh_transferable_rights").completed_requests == 0
