"""Check the archived observations without requiring upstream keys or executables."""

import hashlib
import json
from pathlib import Path

import numpy as np


def test_component_evidence():
    base = Path(__file__).resolve().parents[2] / "results/C4_20270102_pair2"
    first = json.loads((base.parent / "C4_20270102_pair1/trials.json").read_text())
    assert len(first) == 20
    assert [(r["system"], r["trial"]) for r in first if r["verify_ms"] == 0] == [("PaxPay", 5)]
    sums = (base / "SHA256SUMS").read_text().splitlines()
    assert {line.split()[1] for line in sums} == {"manifest.json", "trials.json"}
    for line in sums:
        digest, name = line.split()
        assert hashlib.sha256((base / name).read_bytes()).hexdigest() == digest
    manifest = json.loads((base / "manifest.json").read_text())
    rows = json.loads((base / "trials.json").read_text())
    assert len(rows) == manifest["actual"] == 20
    for system in ["P1", "PaxPay"]:
        group = [r for r in rows if r["system"] == system]
        assert sorted(r["trial"] for r in group) == list(range(10))
        for field in ["generate_ms", "verify_ms", "proof_bytes"]:
            values = [r[field] for r in group]
            assert min(values) > 0
            np.testing.assert_allclose(
                np.quantile(values, [0.5, 0.95]), manifest["summary"][system][field]
            )
        if system == "P1":
            assert all(r["aggregate_ms"] > 0 and r["aggregate_verify_ms"] > 0
                       and r["certificate_bytes"] > 0 for r in group)
