"""python -m scripts.frontier_physical NEW_OUTPUT [workers]"""

import gzip, json, platform, sys, hashlib, subprocess, os
from datetime import datetime, timezone
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
import pandas as pd
from aidmesh.config import load_scenario
from aidmesh.simulator.experiment import run_experiment
from aidmesh.analysis.frontier import (
    load_frontier_frame,
    per_seed_hypervolume,
    paired_hypervolume_contrasts,
)
from aidmesh.manifest import sha256_file

REG = Path("configs/todo_202701/A1/registry.json")
KEY = ["scenario_id", "method", "seed"]


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def now():
    return datetime.now(timezone.utc).isoformat()


def events_check(events):
    handoffs = []
    debited = 0
    conflicts = 0
    receipts = set()
    for e in events:
        kind = e["event_type"]
        if kind == "inventory_released":
            if e["receipt_id"] in receipts:
                raise ValueError("duplicate receipt id")
            receipts.add(e["receipt_id"])
            handoffs.append(
                (
                    e["sim_time_us"],
                    e["receipt_id"],
                    e["safety_domain"],
                    e["nullifier_hash"],
                    e["value_units"],
                )
            )
        elif kind == "risk_right_debited":
            debited += e["value_units"]
        elif kind == "receipt_conflict":
            conflicts += e["value_units"]
    seen = {}
    physical = 0
    for _, _, domain, tag, v in sorted(handoffs):
        k = domain, tag
        if k in seen:
            if seen[k] != v:
                raise ValueError("inconsistent entitlement")
            physical += v
        seen[k] = v
    return physical, conflicts, debited, len(seen), len(handoffs)


def run(job):
    config, seed, method, code, out = job
    cfg = load_scenario(Path(config))
    cfg["seed"] = seed
    base = out / "events" / f"{cfg['scenario_id']}-{method}-{seed}"
    path = base.with_suffix(".jsonl")
    done = base.with_suffix(".json")
    if done.exists():
        data = json.loads(done.read_text())
        if (
            data["code"] != code
            or not base.with_suffix(".gz").exists()
            or data["gz_hash"] != sha256_file(base.with_suffix(".gz"))
        ):
            raise ValueError("inconsistent shard")
        return data
    res = run_experiment(cfg, method, raw_path=path, software_commit=code).to_dict()
    raw = path.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == res["event_checksum"]
    phy, conf, spent, unique, total = events_check(map(json.loads, raw.splitlines()))
    assert (phy, conf, unique, total) == tuple(
        res[k]
        for k in [
            "physical_duplicate_exposure",
            "duplicate_exposure",
            "completed_requests",
            "accepted_releases",
        ]
    )
    assert (
        conf <= phy <= spent <= res["risk_cap"]
        and res["risk_rights_conserved"]
        and not res["conflicting_quorum_certificates"]
    )
    res["physical_exposure_cap_ratio"] = phy / res["risk_cap"]
    zipped = gzip.compress(raw, compresslevel=1, mtime=0)
    base.with_suffix(".gz").write_bytes(zipped)
    path.unlink()
    data = dict(
        **res,
        code=code,
        phase=cfg["phase"],
        gz_hash=hashlib.sha256(zipped).hexdigest(),
        event_physical=phy,
        event_settled_duplicate=conf,
        event_spent=spent,
    )
    temp = base.with_suffix(".tmp")
    temp.write_text(json.dumps(data))
    temp.replace(done)
    return data


def main(out, workers):
    assert __debug__ and not git("status", "--porcelain", "--untracked-files=no")
    code = git("rev-parse", "HEAD")
    reg = json.loads(REG.read_text())
    for p, h in reg["sha256"].items():
        assert sha256_file(Path(p)) == h, p
    out.mkdir(exist_ok=True, parents=True)
    meta = out / "manifest.json"
    if meta.exists():
        m = json.loads(meta.read_text())
        assert m["code"] == code and "end" not in m
    else:
        assert not any(out.iterdir())
        (out / "events").mkdir()
        m = dict(
            start=now(),
            code=code,
            prereg=git("log", "-1", "--format=%H", "--", str(REG)),
            registry=sha256_file(REG),
            host="lab-win-01",
            cpu=platform.processor(),
            ram_bytes=16873545728,
            os=platform.platform(),
            python=platform.python_version(),
            workers=workers,
            command=f"python -m scripts.frontier_physical NEW_OUTPUT {workers}",
        )
        meta.write_text(json.dumps(m, indent=2))
    jobs = [
        (x["config"], s, t, code, out)
        for x in reg["scenarios"]
        for s in range(x["seed_start"], x["seed_start"] + x["seed_count"])
        for t in x["methods"]
    ]
    assert len(set(jobs)) == len(jobs) == 600
    data = []
    print(os.getpid(), code, flush=True)
    with ProcessPoolExecutor(workers) as pool:
        for row in pool.map(run, jobs):
            data.append(row)
            if len(data) % 25 == 0:
                print(len(data), now(), flush=True)
    df = pd.DataFrame(data).sort_values(KEY)
    assert not df.duplicated(KEY).any()

    def save(frame, name):
        frame.to_csv(out / (name + ".csv"), index=False)

    save(df, "confirmatory_run_summaries")
    save(
        df[
            KEY
            + [
                "event_physical",
                "event_settled_duplicate",
                "event_spent",
                "event_checksum",
                "gz_hash",
            ]
        ],
        "event_reconciliation",
    )
    old = pd.read_csv(next(p for p in reg["sha256"] if p.endswith(".csv")))
    old = (
        old[old.scenario_id.str.startswith("FRONT_") & old.method.isin(df.method)]
        .set_index(KEY)
        .sort_index()
    )
    fresh = df.set_index(KEY)
    assert old.index.equals(fresh.index)
    diff = pd.DataFrame(index=old.index)
    for field in sorted(set(old) & set(fresh) - {"event_checksum", "code", "registry_sha256"}):
        a, b = old[field], fresh[field]
        diff[field] = ~(a.eq(b) | (a.isna() & b.isna()))
    save(diff.reset_index(), "legacy_diff")
    ps = []
    vs = []
    cs = []
    ds = []
    for endpoint in ("duplicate_exposure", "physical_duplicate_exposure"):
        pts = load_frontier_frame(df, endpoint=endpoint)
        vols = per_seed_hypervolume(pts, caps=[100, 200, 400, 800])
        assert len(vols) == 150
        v = vols.pivot(index=["quorum_family", "seed"], columns="method", values="hypervolume")
        ds.append(
            v.assign(
                endpoint=endpoint, delta=v.aidmesh_transferable_rights - v.aidmesh_static_rights
            ).reset_index()
        )
        ps.append(pts)
        vs.append(vols.assign(endpoint=endpoint))
        cs.append(paired_hypervolume_contrasts(vols).assign(endpoint=endpoint))
    for name, tables in [
        ("frontier_points", ps),
        ("hypervolumes_by_seed", vs),
        ("contrasts", cs),
        ("paired_differences", ds),
    ]:
        save(pd.concat(tables), name)
    meta.write_text(
        json.dumps(
            dict(m, end=now(), cells=len(df), legacy_discrepancies=diff.sum().to_dict()), indent=2
        )
    )
    (out / "SHA256SUMS").write_bytes(
        "".join(
            f"{sha256_file(f)}  {f.name}\n"
            for f in sorted(out.iterdir())
            if f.is_file() and f.name != "SHA256SUMS"
        ).encode()
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]), int(sys.argv[2]))
