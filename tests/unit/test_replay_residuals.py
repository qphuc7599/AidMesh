from scripts.replay_residuals import endpoints, HOUR_US


def test_pending_and_conflict_accounting():
    releases = {"x": (0, "fallback", 3), "y": (HOUR_US, "fallback", 3)}
    row = endpoints(releases, {}, 4*HOUR_US, 4, 30)
    assert row["mean_settlement_hours"] is None
    assert row["pending_receipts"] == 2 and row["rmst_hours"] == 3.5
    row = endpoints(releases, {"x": (HOUR_US, "receipt_settled"),
                              "y": (2*HOUR_US, "receipt_conflict")}, 4*HOUR_US, 4, 30)
    assert row["settled_receipts"] == 2 and row["duplicate_exposure"] == 3
    assert row["bytes_per_settlement"] == 15 and row["exposure_cap_ratio"] == 0.75
