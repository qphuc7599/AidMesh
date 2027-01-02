"""Derive unique successful settlements from archived terminal events."""

from pathlib import Path
import pandas as pd
import numpy as np
import hashlib, sys


def derive(src):
    d = pd.read_csv(src / "runs.csv")
    d["winners"] = d.settled_receipts - d.conflicts
    assert ((d.winners >= 0) & (d.winners <= d.completed_requests)).all()
    d["success_per_entitlement"] = d.winners / d.requests
    d["success_per_release"] = d.winners / d.accepted_releases.replace(0, np.nan)
    return d


if __name__ == "__main__":
    src = Path(sys.argv[1])
    out = src / "successful"
    out.mkdir()
    d = derive(src)
    cols = ["setting", "level", "method"]
    vals = ["winners", "success_per_entitlement", "success_per_release"]
    d[cols + ["seed"] + vals].to_csv(out / "seed_rates.csv", index=False)
    d.groupby(cols)[vals].mean().to_csv(out / "mean_rates.csv")
    rng = np.random.default_rng(1703200000)
    ix = rng.integers(0, 30, (10000, 30))
    rows = []
    for g, f in d.groupby("setting"):
        t = f.pivot(index="seed", columns=["level", "method"], values="success_per_entitlement")
        for level, method in t.columns:
            if method == "matched_seen_tag":
                ref = (0, "aidmesh_transferable_rights")
            elif method == "aidmesh_transferable_rights" and (level, "aidmesh_static_rights") in t:
                ref = (level, "aidmesh_static_rights")
            else:
                continue
            v = (t[level, method] - t[ref]).to_numpy()
            lo, hi = np.quantile(v[ix].mean(axis=1), [0.025, 0.975])
            rows.append(
                dict(
                    setting=g,
                    level=level,
                    method=method,
                    reference=ref[1],
                    delta=v.mean(),
                    low=lo,
                    high=hi,
                )
            )
    pd.DataFrame(rows).to_csv(out / "paired.csv", index=False)
    (out / "SHA256SUMS").write_bytes(
        "".join(
            f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n"
            for p in sorted(out.iterdir())
        ).encode()
    )
