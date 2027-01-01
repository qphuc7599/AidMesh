from importlib import import_module
from concurrent.futures import ProcessPoolExecutor
import pytest
from aidmesh.experiments.matched_trace import POLICIES, digest


def test_resume_bad_hash_and_worker_invariance(tmp_path):
    run = import_module("scripts.run-matched-trace")
    job = ("", {"context": "c", "sha256": "h"}, 1, "code")
    rows = [dict(context="c", contact_hash="h", policy=p, seed=1, code="code") for p in POLICIES]
    with ProcessPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(digest, [rows] * 2)) == [digest(rows)] * 2
    f = tmp_path / "part.json"
    assert run.recover(f, job) is None
    run.save(f, dict(rows=rows, digest=digest(rows)))
    assert run.recover(f, job) == rows
    run.save(f, dict(rows=rows[:-1], digest=digest(rows)))
    with pytest.raises(ValueError):
        run.recover(f, job)
