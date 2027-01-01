"""Run from the checkout with python -m scripts.cluster_holdout NEW_DIRECTORY"""

from pathlib import Path
from datetime import datetime, timezone
import platform, sys, json, subprocess
import pandas as pd
import numpy as np
from aidmesh.experiments.confirmatory import (
    analyze_confirmatory_registry,
    load_confirmatory_registry,
)
from aidmesh.manifest import sha256_file


def git(*a):
    return subprocess.check_output(["git", *a], text=True).strip()


def main(out):
    assert __debug__ and not git("status", "--porcelain", "--untracked-files=no")
    start = datetime.now(timezone.utc)
    cfg = Path("configs/todo_202701/A2/registry.json")
    inputs = json.loads(cfg.read_text())["sha256"]
    for path, h in inputs.items():
        assert sha256_file(Path(path)) == h
    reg = load_confirmatory_registry(
        Path(next(x for x in inputs if x.endswith("holdout_v1.yaml"))), root=Path.cwd()
    )
    raw = Path(next(x for x in inputs if x.endswith(".csv")))
    out.mkdir(parents=True, exist_ok=False)
    paths = analyze_confirmatory_registry(reg, input_root=raw, output=out)
    old = pd.read_csv(raw.with_name("confirmatory_registered_contrasts.csv"))
    new = pd.read_csv(paths["contrasts"])
    assert len(old) == len(new) == 18
    diff = old.merge(new, on=["comparison_id", "metric"], suffixes=("_old", "_new"), validate="1:1")
    assert len(diff) == 18
    shared = diff.n_pairs != diff.n_seed_clusters
    assert shared.sum() == 2 and diff.loc[shared, "n_seed_clusters"].eq(25).all()
    assert diff.loc[shared, "n_pairs"].eq(150).all()
    for col in [
        "mean_difference",
        "ci_low",
        "ci_high",
        "permutation_p_value",
        "holm_adjusted_p_value",
    ]:
        diff[col + "_change"] = diff[col + "_new"] - diff[col + "_old"]
    diff.to_csv(out / "old_vs_new.csv", index=False)
    assert np.allclose(diff.mean_difference_change, 0, atol=1e-12)
    (out / "manifest.json").write_text(
        json.dumps(
            dict(
                prereg=git("log", "-1", "--format=%H", "--", str(cfg)),
                code=git("rev-parse", "HEAD"),
                start=start.isoformat(),
                end=datetime.now(timezone.utc).isoformat(),
                host="lab-win-01",
                cpu=platform.processor(),
                ram_bytes=16873545728,
                os=platform.platform(),
                python=platform.python_version(),
                rng=int(reg.registry_hash[:16], 16),
                inputs=inputs,
                command="python -m scripts.cluster_holdout NEW_DIRECTORY",
                max_unaffected_raw_p_change=diff.loc[~shared, "permutation_p_value_change"]
                .abs()
                .max(),
            ),
            indent=2,
        )
    )
    (out / "SHA256SUMS").write_bytes(
        "".join(
            f"{sha256_file(f)}  {f.name}\n" for f in sorted(out.iterdir()) if f.is_file()
        ).encode()
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
