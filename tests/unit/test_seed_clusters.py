import pandas as pd
import pytest
import numpy as np
from aidmesh.experiments.confirmatory import _paired_values, _permutation_pvalue


def rows():
    return pd.DataFrame(
        [
            dict(scenario_id="s" + str(j), seed=i, method=m, y=(i - 2 if m == "x" else 0))
            for i in range(5)
            for j in range(6)
            for m in ["x", "y"]
        ]
    )


def f(d):
    return _paired_values(d, treatment="x", control="y", metric="y")


def test_clusters():
    d = rows()
    assert np.array_equal(f(d), [-2, -1, 0, 1, 2])
    assert np.array_equal(f(d), f(d.iloc[::-1]))
    assert np.array_equal(f(d), f(d[d.scenario_id == "s1"]))
    assert np.array_equal(f(d.assign(y=1)), np.zeros(5))
    assert (
        _permutation_pvalue(
            f(d), alternative="two-sided", n_resamples=100, rng=np.random.default_rng(1)
        )
        == 1
    )
    for broken in (
        d.iloc[1:],
        d.iloc[2:],
        pd.concat([d, d]),
        d.assign(y=np.inf),
        d[d.method == "x"],
    ):
        with pytest.raises(ValueError):
            f(broken)
