"""Materialize the realized cap and coverage audit from immutable A3 shards."""

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd


def audit(source, destination):
    cfg = Path("configs/todo_202701/A3")
    spec = pd.read_csv(cfg / "expected_cells.csv")
    raw = (cfg / "inventory.json").read_bytes()
    lf = raw.replace(b"\r\n", b"\n")
    assert hashlib.sha256(lf).hexdigest() == "8f581c3e222c78437e5a785eb819dd1e50d42a8e58102acbad9c851760e8e64e"
    recorded = json.loads((source / "manifest.json").read_text())["input_inventory"]
    assert hashlib.sha256(lf.replace(b"\n", b"\r\n")).hexdigest() == recorded
    inventory = pd.DataFrame(json.loads(raw))
    assert inventory.context.is_unique and len(inventory) == 28
    data = pd.read_csv(source / "runs_by_seed.csv", float_precision="round_trip")
    keys = ["context", "seed", "policy"]
    assert len(data) == len(spec) == 5880 and not data.duplicated(keys).any()
    joined = spec.merge(data, on=keys, how="outer", indicator=True, validate="1:1")
    assert joined._merge.eq("both").all()
    groups = data.groupby(keys[:2])
    assert groups.size().eq(7).all() and len(groups) == 840
    for field in ["contact_hash", "request_hash", "cap", "requests", "entitlements"]:
        assert groups[field].nunique().eq(1).all()
    assert data.contact_hash.eq(data.context.map(inventory.set_index("context").sha256)).all()
    assert data.cap.eq(data.requests.map(lambda n: max(4, round(0.4 * n)))).all()
    # peak_buffer is network-wide. evaluate() checks the 96 KiB limit node by node.
    assert data.peak_buffer.ge(0).all()
    assert data.peak_buffer.le(98304 * data.context.map(inventory.set_index("context").nodes)).all()
    assert data.settled.le(data.completed).all() and data.completed.le(data.entitlements).all()
    assert data.handoffs.sub(data.completed).eq(data.duplicate_count).all()
    assert data.duplicate_count.eq(data.physical_duplicate_exposure).all()
    assert data.duplicate_count.ge(0).all()
    assert data.locked_value.eq(data.locked).all() and data.locked.ge(0).all()
    assert data.receipt_arrivals.le(data.handoffs).all()
    assert data.settled.add(data.conflicts).eq(data.receipt_arrivals).all()
    for name, numerator, denominator in [
        ("coverage", data.completed, data.entitlements),
        ("excess_per_1000", 1000 * data.duplicate_count, data.entitlements),
        ("settled_per_entitlement", data.settled, data.entitlements),
        ("settled_per_release", data.settled, data.handoffs),
        ("settled_per_served", data.settled, data.completed),
    ]:
        np.testing.assert_allclose(data[name], numerator / denominator.replace(0, np.nan), equal_nan=True)
    assert not json.loads((source / "manifest.json").read_text())["failed"]
    destination.mkdir()
    inventory.to_csv(destination / "trace_inventory.csv", index=False)
    out = joined[keys + ["cap", "contact_hash", "request_hash"]].copy()
    out["profile"] = "unit-40pct-q5-of-7"
    out.to_csv(destination / "realized_cells.csv", index=False)
    data.groupby(["family", "context", "policy"]).agg(
        observations=("seed", "size"),
        defined_coverage=("coverage", "count"),
        zero_completions=("completed", lambda s: int(s.eq(0).sum())),
        defined_settlement_per_release=("settled_per_release", "count"),
        min_cap=("cap", "min"),
        max_cap=("cap", "max"),
    ).to_csv(destination / "coverage.csv")
    pd.DataFrame(columns=keys + ["reason"]).to_csv(destination / "failure_register.csv", index=False)
    (destination / "SHA256SUMS").write_bytes(
        "".join(
            f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n"
            for p in sorted(destination.iterdir())
        ).encode()
    )


if __name__ == "__main__":
    audit(*map(Path, sys.argv[1:]))
