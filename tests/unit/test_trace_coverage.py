from pathlib import Path

import pandas as pd

from scripts.trace_coverage import audit


def test_all_registered_trace_cells(tmp_path):
    folder = tmp_path / "audit"
    audit(Path("results/A3_20270102_main"), folder)
    assert len(pd.read_csv(folder / "coverage.csv")) == 28 * 7
    assert pd.read_csv(folder / "failure_register.csv").empty
    assert len(pd.read_csv(folder / "realized_cells.csv")) == 5880
