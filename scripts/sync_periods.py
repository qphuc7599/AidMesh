import hashlib, json, platform, subprocess, sys, csv
from pathlib import Path
from datetime import datetime, timezone


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat()


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def begin(out, tid, inputs=()):
    if not __debug__ or git("status", "--porcelain", "--untracked-files=no"):
        raise ValueError("clean tracked state required")
    code = git("rev-parse", "HEAD")
    prereg = git("log", "-1", "--format=%H", "--", "configs/todo_202701/" + tid + "/design.md")
    out.mkdir(parents=True, exist_ok=True)
    m = out / "manifest.json"
    hashes = {f.name: sha(f) for f in inputs}
    if m.exists():
        old = json.loads(m.read_text())
        if old["code"] != code or old["inputs"] != hashes or "end" in old:
            raise ValueError("resume refused")
    else:
        assert not any(out.iterdir()) and prereg
        m.write_text(
            json.dumps(
                dict(
                    code=code,
                    prereg=prereg,
                    start=now(),
                    inputs=hashes,
                    host="lab-win-01",
                    cpu=platform.processor(),
                    os=platform.platform(),
                    ram_bytes=16873545728,
                    python=platform.python_version(),
                ),
                indent=2,
            )
        )
    return code


def table(out, name, rows):
    f = out / name
    tmp = f.with_suffix(".part")
    with tmp.open("w", newline="") as stream:
        w = csv.DictWriter(stream, fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        w.writeheader()
        w.writerows(rows)
    tmp.replace(f)


def finish(out, n, **extra):
    m = out / "manifest.json"
    data = dict(json.loads(m.read_text()), end=now(), actual=n, **extra)
    m.write_text(json.dumps(data, indent=2))
    (out / "SHA256SUMS").write_bytes(
        "".join(
            f"{sha(p)}  {p.relative_to(out).as_posix()}\n"
            for p in sorted(out.rglob("*"))
            if p.is_file() and p.name != "SHA256SUMS"
        ).encode()
    )
    print(n, extra, flush=True)


from itertools import product
from concurrent.futures import ProcessPoolExecutor
from unittest.mock import patch
import pandas as pd, numpy as np
import aidmesh.simulator.experiment as sim
from aidmesh.config import load_scenario
from aidmesh.common.canonical import stable_hash

CORE = Path("configs/confirmatory/core_w08_p24.yaml")
TARGET = "aidmesh_transferable_rights"
STATIC = "aidmesh_static_rights"
Q = "aidmesh_quorum_only"
SEEN = "matched_seen_tag"
TID = "C1"
SIZE = 1200
START = 1703191000
GROUPS = [6, 12, 24, 36, 48]
CELLS = [(b, SEEN) for b in [0.5, 1, 2, 3, 6, 12, 24]] + [(0, TARGET)]


def interval(h):
    return round(h * sim.HOUR_US)


def run(job):
    out, code, s, g, b, m = job
    dest = out / f"{s}-{g}-{b}-{m}.json"
    if dest.exists():
        row, digest = json.loads(dest.read_text())
        if stable_hash(row) != digest or (s, g, b, m, code) != (
            row["seed"],
            row["setting"],
            row["level"],
            row["method"],
            row["code"],
        ):
            raise ValueError("inconsistent shard")
        return row
    c = load_scenario(CORE)
    c["seed"] = s
    if TID == "C1":
        c["network"]["partition_us"] = interval(g)
    else:
        c["quorum"]["witness_availability"] = g
        c["fallback"]["total_rights"] = b
    seen = sim._synchronize_seen_tags
    useful = []

    def merge(*args, **kw):
        counts = seen(*args, **kw)
        useful.append(counts[1] > 0)
        return counts

    balances = []
    snapshot = sim.RiskRightsLedger.snapshot

    def capture(self):
        result = snapshot(self)
        balances.append(result)
        return result

    with (
        patch.object(sim, "METHODS", (*sim.METHODS, SEEN)),
        patch.dict(sim.WANG_SEEN_TAG_SYNC_INTERVALS, {SEEN: interval(b or 6)}),
        patch.object(sim, "_synchronize_seen_tags", merge),
        patch.object(sim.RiskRightsLedger, "snapshot", capture),
    ):
        r = sim.run_experiment(c, m, software_commit=code)
    assert r.risk_rights_conserved and not r.conflicting_quorum_certificates
    spent = balances[-1].debited_total
    assert spent + balances[-1].remaining_total == r.risk_cap
    if r.risk_cap == 0:
        assert r.fallback_releases == spent == 0
    if m != SEEN:
        assert r.physical_duplicate_exposure <= spent
    row = dict(
        **r.to_dict(),
        setting=g,
        level=b,
        code=code,
        workload=stable_hash(sim._world(c)),
        useful=sum(useful),
        spent=spent,
        unspent=r.risk_cap - spent,
        locked=0,
        settled_per_generated=r.settled_receipts / r.requests,
        combined_bytes=r.transmitted_bytes + r.seen_tag_payload_bytes,
    )
    if not r.risk_cap:
        row["exposure_cap_ratio"] = None
    tmp = dest.with_suffix(".part")
    tmp.write_text(json.dumps([row, stable_hash(row)]))
    tmp.replace(dest)
    return row


def main(out):
    code = begin(out, TID, [CORE])
    jobs = [
        (out, code, s, g, b, m) for s in range(START, START + 30) for g in GROUPS for b, m in CELLS
    ]
    rows = []
    with ProcessPoolExecutor(4) as pool:
        for i, r in enumerate(pool.map(run, jobs)):
            rows.append(r)
            if i % 25 == 0:
                print(i + 1, now(), flush=True)
    d = pd.DataFrame(rows)
    assert len(d) == SIZE and d.groupby("seed").workload.nunique().eq(1).all()
    table(out, "runs.csv", rows)
    keys = ["setting", "level", "method"]
    metrics = [
        "completion_rate",
        "physical_duplicate_exposure",
        "settled_per_generated",
        "combined_bytes",
        "useful",
        "seen_tag_payload_bytes",
        "spent",
        "unspent",
        "locked",
    ]
    a = d.groupby(keys)[metrics].mean().reset_index()
    a.to_csv(out / "absolute.csv", index=False)
    rng = np.random.default_rng(START + 9000)
    ix = rng.integers(0, 30, (10000, 30))
    effects = []
    for g, z in d.groupby("setting"):
        for metric in metrics:
            t = z.pivot(index="seed", columns=["level", "method"], values=metric)
            for b, m in CELLS:
                if m in [Q, TARGET] and TID == "C1" or m == Q:
                    continue
                ctrls = (
                    [(0, TARGET)]
                    if TID == "C1"
                    else [(0, Q)] + ([(b, STATIC)] if m == TARGET else [])
                )
                for c, ctrl in ctrls:
                    v = (t[b, m] - t[c, ctrl]).to_numpy()
                    assert len(v) == 30 and np.isfinite(v).all()
                    lo, hi = np.quantile(v[ix].mean(axis=1), [0.025, 0.975])
                    effects.append(
                        dict(
                            setting=g,
                            level=b,
                            method=m,
                            control=ctrl,
                            metric=metric,
                            delta=v.mean(),
                            low=lo,
                            high=hi,
                        )
                    )
    table(out, "contrasts.csv", effects)
    if TID == "C2":
        records = []
        for g, z in a.groupby("setting"):
            for m, v in z.groupby("method"):
                prev = None
                for r in v.sort_values("level").itertuples():
                    better = z[
                        (z.completion_rate >= r.completion_rate)
                        & (z.physical_duplicate_exposure <= r.physical_duplicate_exposure)
                        & (
                            (z.completion_rate > r.completion_rate)
                            | (z.physical_duplicate_exposure < r.physical_duplicate_exposure)
                        )
                    ]
                    records.append(
                        dict(
                            setting=g,
                            method=m,
                            cap=r.level,
                            dominated=len(better) > 0,
                            added_completions_per_unit=1000
                            * (r.completion_rate - prev.completion_rate)
                            / (r.level - prev.level)
                            if prev
                            else None,
                        )
                    )
                    prev = r
        table(out, "margins.csv", records)
    finish(out, len(rows), seed_clusters=30)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
