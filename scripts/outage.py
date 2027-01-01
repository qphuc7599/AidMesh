"""python -m scripts.outage NEW_OUTPUT WORKERS"""

import platform, subprocess, sys, json, time, os
from datetime import datetime, timezone
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import numpy as np
import pandas as pd
from aidmesh.simulator.experiment import run_experiment, _world
from aidmesh.config import load_scenario
from aidmesh.manifest import sha256_file
from aidmesh.common.canonical import stable_hash

CORE = Path("configs/confirmatory/core_w08_p24.yaml")
REG = Path("configs/todo_202701/A4")
MODES = ["independent", "cluster", "matched_iid", "isolated", "zero"]


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def now():
    return datetime.now(timezone.utc).isoformat()


def run(job):
    seed, h, mode, code = job
    cfg = load_scenario(CORE)
    cfg["seed"] = seed
    cfg["network"].update(partition_us=h * 3600000000, outage_profile=mode)
    with TemporaryDirectory() as temp:
        p = Path(temp) / "events.jsonl"
        result = run_experiment(
            cfg, "aidmesh_transferable_rights", raw_path=p, software_commit=code
        )
        assert result.event_checksum == sha256_file(p)
        with p.open() as f:
            rows = [json.loads(line) for line in f if '"inventory_released"' in line]
    assert len(rows) == result.accepted_releases
    fb = [e for e in rows if e["path"] == "fallback"]
    units = sum(e["value_units"] for e in fb)
    used = len({e["nullifier_hash"] for e in fb})
    assert (
        result.physical_duplicate_exposure <= units <= result.risk_cap
        and result.risk_rights_conserved
    )
    assert not result.conflicting_quorum_certificates and len(fb) == result.fallback_releases
    if mode == "zero":
        assert result.quorum_releases == 0
    if mode in ["zero", "cluster", "isolated"]:
        assert not any(e["path"] == "quorum" and e["sim_time_us"] < h * 3600000000 for e in rows)
    return dict(
        **result.to_dict(),
        profile=mode,
        partition_h=h,
        cluster_rule="id_mod_3",
        start_us=0,
        end_us=h * 3600000000,
        fallback_units=units,
        unique_fallback=used,
        fallback_generated=used / result.requests,
        fallback_served=used / result.completed_requests if result.completed_requests else None,
        workload=stable_hash(_world(cfg), domain="paired"),
        code=code,
    )


def main(out, workers):
    assert __debug__ and not git("status", "--porcelain", "--untracked-files=no")
    assert sha256_file(CORE) == (REG / "core.sha256").read_text().strip().lower()
    code = git("rev-parse", "HEAD")
    jobs = [
        (s, h, m, code)
        for s in range(1703051000, 1703051030)
        for h in (0, 6, 24, 48, 60)
        for m in MODES
    ]
    out.mkdir(exist_ok=True, parents=True)
    meta = out / "manifest.json"
    if meta.exists():
        manifest = json.loads(meta.read_text())
        assert manifest["code"] == code and "end" not in manifest
    else:
        assert not any(out.iterdir())
        manifest = dict(
            code=code,
            prereg=git("log", "-1", "--format=%H", "--", str(REG)),
            host="lab-win-01",
            cpu=platform.processor(),
            ram_bytes=16873545728,
            os=platform.platform(),
            python=platform.python_version(),
            workers=workers,
            command=f"python -m scripts.outage NEW_OUTPUT {workers}",
            start=now(),
            core=sha256_file(CORE),
        )
        meta.write_text(json.dumps(manifest, indent=2))

    def path(j):
        return out / f"{j[0]}-{j[1]}-{j[2]}.json"

    pending = [j for j in jobs if not path(j).exists()]
    print("PID", os.getpid(), flush=True)
    with ProcessPoolExecutor(workers) as pool:
        for i, (j, row) in enumerate(zip(pending, pool.map(run, pending), strict=True)):
            tmp = path(j).with_suffix(".tmp")
            tmp.write_text(json.dumps([row, stable_hash(row, domain="checksum")]))
            tmp.replace(path(j))
            if i % 25 == 0:
                print(i + 1, now(), flush=True)
    rows = []
    for j in jobs:
        row, sha = json.loads(path(j).read_text())
        assert (
            sha == stable_hash(row, domain="checksum")
            and (row["seed"], row["partition_h"], row["profile"], row["code"]) == j
        )
        rows.append(row)
    df = pd.DataFrame(rows)
    assert len(df) == 750 and df.groupby("seed").workload.nunique().eq(1).all()
    df.to_csv(out / "by_seed.csv", index=False)
    fields = [
        "completion_rate",
        "physical_duplicate_exposure",
        "fallback_generated",
        "fallback_served",
        "fallback_units",
        "settled_receipts",
        "quorum_releases",
    ]
    df.groupby(["partition_h", "profile"])[fields].mean().to_csv(out / "absolute.csv")
    rng = np.random.default_rng(1703060000)
    ix = rng.integers(0, 30, size=(10000, 30))
    records = []
    for h, d in df.groupby("partition_h"):
        for field in fields:
            table = d.pivot(index="seed", columns="profile", values=field)
            for mode, ctrl in [(k, "independent") for k in MODES[1:]] + [
                ("cluster", "matched_iid")
            ]:
                v = (table[mode] - table[ctrl]).to_numpy()
                low, high = np.nanquantile(np.nanmean(v[ix], axis=1), [0.025, 0.975])
                records.append(
                    dict(
                        hours=h,
                        metric=field,
                        mode=mode,
                        control=ctrl,
                        n=np.isfinite(v).sum(),
                        delta=np.nanmean(v),
                        low=low,
                        high=high,
                    )
                )
    pd.DataFrame(records).to_csv(out / "contrasts.csv", index=False)
    meta.write_text(json.dumps(dict(manifest, end=now(), actual=len(df)), indent=2))
    (out / "SHA256SUMS").write_bytes(
        "".join(
            f"{sha256_file(f)}  {f.name}\n"
            for f in sorted(out.iterdir())
            if f.is_file() and f.name != "SHA256SUMS"
        ).encode()
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]), int(sys.argv[2]))
