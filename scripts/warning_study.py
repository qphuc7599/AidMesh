import json, sys, subprocess, platform, yaml
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
import pandas as pd
import numpy as np
from aidmesh.config import load_scenario
from aidmesh.common.canonical import stable_hash
from aidmesh.manifest import sha256_file
from aidmesh.simulator.experiment import run_experiment, _world

REG = Path("configs/postreview_20260929/t13_wang_seen_tag_matched_physical_v2.yaml")


def now():
    return datetime.now(timezone.utc).isoformat()


def run(task):
    out, code, scenario, seed = task
    p = out / f"{seed}.json"
    cfg = load_scenario(Path(scenario["config"]))
    cfg["seed"] = seed
    h = stable_hash(_world(cfg), domain="B1")
    if p.exists():
        rows, digest = json.loads(p.read_text())
        if (
            len(rows) != 6
            or any(x["code"] != code or x["seed"] != seed or x["workload"] != h for x in rows)
            or stable_hash(rows) != digest
        ):
            raise ValueError("drift")
        return rows
    rows = []
    for i, m in enumerate(scenario["methods"] + ["aidmesh_transferable_rights"]):
        stats = {}
        result = run_experiment(
            cfg, m, software_commit=code, warning_policy=i == 5, warning_stats=stats
        )
        if not result.risk_rights_conserved or result.conflicting_quorum_certificates:
            raise ValueError("safety")
        rows.append(
            dict(
                **result.to_dict(),
                **stats,
                code=code,
                workload=h,
                policy="warning" if i == 5 else m,
            )
        )
    tmp = p.with_suffix(".part")
    tmp.write_text(json.dumps([rows, stable_hash(rows)]))
    tmp.replace(p)
    return rows


def main(out, n):
    code = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    if subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=no"]):
        raise ValueError("dirty")
    out.mkdir(exist_ok=True)
    m = out / "manifest.json"
    s = yaml.safe_load(REG.read_text())["scenarios"]
    if not m.exists():
        m.write_text(
            json.dumps(
                dict(
                    start=now(),
                    code=code,
                    host="lab-win-01",
                    os=platform.platform(),
                    cpu=platform.processor(),
                    ram_bytes=16873545728,
                    python=platform.python_version(),
                    prereg="eb67a42",
                    registry=sha256_file(REG),
                    workers=n,
                    inputs={x["config"]: sha256_file(Path(x["config"])) for x in s},
                )
            )
        )
    meta = json.loads(m.read_text())
    if "end" in meta or meta["code"] != code:
        raise ValueError("bad resume")
    tasks = []
    for scenario in s:
        for _ in range(scenario["seed_count"]):
            tasks.append((out, code, scenario, 1703121000 + len(tasks)))
    if len(tasks) != 290:
        raise ValueError("registry")
    rows = []
    with ProcessPoolExecutor(n) as pool:
        for i, r in enumerate(pool.map(run, tasks)):
            rows += r
            if i % 5 == 0:
                print(i + 1, now(), flush=True)
    df = pd.DataFrame(rows)
    assert len(df) == 1740 and df.groupby("seed").workload.nunique().eq(1).all()
    df.to_csv(out / "by_seed.csv", index=False)
    rng = np.random.default_rng(1703130000)
    contrasts = []
    fields = [
        "completion_rate",
        "physical_duplicate_exposure",
        "remaining",
        "settled_receipts",
        "warning_bytes",
        "blocked",
        "blocked_without_delivery",
        "notices_without_delivery",
        "notices_after_delivery",
    ]
    for scenario, d in df.groupby("scenario_id"):
        for metric in fields:
            t = d.pivot(index="seed", columns="policy", values=metric)
            for other in sorted(set(t.columns) - {"warning"}):
                v = (t.warning - t[other]).to_numpy()
                lo, hi = np.quantile(
                    rng.choice(v, size=(10000, len(v))).mean(axis=1), [0.025, 0.975]
                )
                contrasts.append(
                    dict(
                        scenario=scenario,
                        metric=metric,
                        other=other,
                        n=len(v),
                        warning=t.warning.mean(),
                        baseline=t[other].mean(),
                        delta=v.mean(),
                        lo=lo,
                        hi=hi,
                    )
                )
    pd.DataFrame(contrasts).to_csv(out / "contrasts.csv", index=False)
    m.write_text(json.dumps(dict(meta, end=now(), actual=len(rows)), indent=2))
    (out / "SHA256SUMS").write_bytes(
        "".join(f"{sha256_file(p)}  {p.name}\n" for p in sorted(out.iterdir())).encode()
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]), int(sys.argv[2]))
