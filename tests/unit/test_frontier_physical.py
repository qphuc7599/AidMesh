import pandas as pd
import pytest
from scripts.frontier_physical import events_check
from aidmesh.analysis.frontier import load_frontier_frame, per_seed_hypervolume, hypervolume_2d


def test_excess_order_and_expiry():
    def give(n, tag="x", v=3):
        return dict(
            event_type="inventory_released",
            receipt_id=str(n),
            sim_time_us=n // 2,
            safety_domain="campaign",
            nullifier_hash=tag,
            value_units=v,
        )

    lost = dict(event_type="receipt_conflict", value_units=3)
    assert events_check([give(1)])[0] == 0
    assert events_check([give(1), give(0)])[:2] == (3, 0)
    assert events_check([give(1), give(0), dict(event_type="receipt_settled")])[:2] == (3, 0)
    assert events_check([give(3), give(1), give(0), give(4, "y"), lost])[:2] == (6, 3)
    with pytest.raises(ValueError):
        events_check([give(1), give(1)])
    with pytest.raises(ValueError):
        events_check([give(1), give(2, v=4)])


def test_endpoint_selection_and_grid():
    df = pd.DataFrame(
        [
            dict(
                scenario_id="FRONT_C100_K04Q03",
                method="test",
                seed=1,
                completion_rate=0.9,
                duplicate_exposure=0,
                physical_duplicate_exposure=5,
            )
        ]
    )
    f = load_frontier_frame(df, endpoint="physical_duplicate_exposure")
    assert f.duplicate_exposure.iloc[0] == 5
    with pytest.raises(ValueError):
        per_seed_hypervolume(f, caps=[100, 200, 400, 800])
    with pytest.raises(ValueError):
        per_seed_hypervolume(pd.concat([f, f]))
    with pytest.raises(ValueError):
        load_frontier_frame(
            df.drop(columns=["physical_duplicate_exposure"]), endpoint="physical_duplicate_exposure"
        )
    assert hypervolume_2d([(0.5, 0.4), (0.5, 0.6), (0.7, 0.5)]) == pytest.approx(0.3)
