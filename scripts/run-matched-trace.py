"""From repo root: python -m scripts.run-matched-trace pilot|main DATA_ROOT NEW_OUTPUT [WORKERS]."""

import sys, json, hashlib, subprocess, platform, time, os, traceback
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
import pandas as pd
import numpy as np
import psutil
from aidmesh.experiments.matched_trace import POLICIES, world, evaluate, digest

CFG = Path("configs/todo_202701/A3")


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def utc():
    return datetime.now(timezone.utc).isoformat()


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def save(p, obj):
    t = p.with_suffix(".tmp")
    t.write_text(json.dumps(obj, indent=1, allow_nan=False) + "\n")
    t.replace(p)


def task(job):
    root, entry, seed, code = job
    begin = time.perf_counter()
    args = world(root, entry, seed)
    rows = []
    base = dict(
        family=entry["family"],
        context=entry["context"],
        seed=seed,
        cap=args[3].cap,
        contact_hash=entry["sha256"],
        request_hash=digest(args[1]),
        code=code,
    )
    for policy in POLICIES:
        rows.append({**base, **evaluate(policy, *args)})
    mem = psutil.Process().memory_info()
    return dict(
        rows=rows,
        seconds=time.perf_counter() - begin,
        rss=getattr(mem, "peak_wset", mem.rss),
        end=utc(),
    )


def recover(p, job):
    if not p.exists():
        return None
    data = json.loads(p.read_text())
    if data["digest"] != digest(data["rows"]):
        raise ValueError("changed payload")
    rows = data["rows"]
    if [r["policy"] for r in rows] != list(POLICIES) or not all(
        r["code"] == job[3]
        and r["context"] == job[1]["context"]
        and r["seed"] == job[2]
        and r["contact_hash"] == job[1]["sha256"]
        for r in rows
    ):
        raise ValueError("wrong shard")
    return rows


def analysis(df, out):
    metrics = [
        "coverage",
        "excess_per_1000",
        "settled_per_entitlement",
        "settled_per_release",
        "locked_value",
        "bytes",
    ]
    keys = ["family", "context", "seed"]
    ref = df[df.policy == "adatransfer"].set_index(keys)[metrics]
    pairs = []
    for name, sub in df.groupby("policy"):
        if name == "adatransfer":
            continue
        delta = ref - sub.set_index(keys)[metrics]
        pairs.append(delta.reset_index().assign(control=name))
    contrasts = pd.concat(pairs)
    contrasts.to_csv(out / "paired_contrasts.csv", index=False)
    avg = contrasts.groupby(["family", "context", "control"])[metrics].mean().reset_index()
    avg.to_csv(out / "incident_effects.csv", index=False)
    df.groupby(["family", "context", "policy"])[metrics].mean().to_csv(out / "context_means.csv")
    rng = np.random.default_rng(1703030000)
    summaries = []
    for (family, control), part in contrasts.groupby(["family", "control"]):
        unit = "context" if family == "asturies" else "seed"
        for metric in metrics:
            v = part.groupby(unit)[metric].mean().dropna().to_numpy()
            ci = (
                np.percentile(rng.choice(v, (10000, len(v))).mean(axis=1), [2.5, 97.5])
                if len(v) > 1
                else [None, None]
            )
            summaries.append(
                dict(
                    family=family,
                    control=control,
                    metric=metric,
                    unit=unit,
                    n=len(v),
                    delta=v.mean() if len(v) else None,
                    low=ci[0],
                    high=ci[1],
                    positive=sum(v > 0),
                    ties=sum(v == 0),
                    negative=sum(v < 0),
                )
            )
    pd.DataFrame(summaries).to_csv(out / "family_effects.csv", index=False)


def main(mode, root, out, workers="1"):
    assert mode in ["pilot", "main"] and __debug__
    code = git("rev-parse", "HEAD")
    if git("status", "--porcelain", "--untracked-files=no"):
        raise ValueError("commit code first")
    entries = json.loads((CFG / "inventory.json").read_text())
    pilot = mode == "pilot"
    jobs = [
        (root, e, s, code)
        for e in entries
        if not pilot or e["context"] == "invs13"
        for s in ([1703021000] if pilot else range(1703021001, 1703021031))
    ]
    assert len(jobs) == (1 if pilot else 840)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    meta = out / "manifest.json"
    if meta.exists():
        m = json.loads(meta.read_text())
        assert m["code"] == code and m["mode"] == mode and "finished" not in m
    else:
        if any(out.iterdir()):
            raise ValueError("nonempty output")
        m = dict(
            mode=mode,
            code=code,
            prereg=git("log", "-1", "--format=%H", "--", str(CFG / "design.md")),
            host="lab-win-01",
            cpu=platform.processor(),
            ram=psutil.virtual_memory().total,
            os=platform.platform(),
            python=platform.python_version(),
            numpy=np.__version__,
            pandas=pd.__version__,
            psutil=psutil.__version__,
            input_inventory=sha(CFG / "inventory.json"),
            start=utc(),
            workers=int(workers),
            expected=len(jobs) * 7,
            command=f"python -m scripts.run-matched-trace {mode} DATA_ROOT NEW_OUTPUT {workers}",
        )
        save(meta, m)
        (out / "parts").mkdir()
        pd.DataFrame(
            [(j[1]["context"], j[2], p) for j in jobs for p in POLICIES],
            columns=["context", "seed", "policy"],
        ).to_csv(out / "expected_cells.csv", index=False)

    def dest(j):
        return out / "parts" / f"{j[1]['context']}-{j[2]}.json"

    pending = [j for j in jobs if not recover(dest(j), j)]
    print("PID", os.getpid(), "remaining", len(pending), flush=True)
    with ProcessPoolExecutor(max_workers=int(workers)) as pool:
        tasks = [(j, pool.submit(task, j)) for j in pending]
        for i, (job, f) in enumerate(tasks):
            try:
                data = f.result()
                save(dest(job), dict(**data, digest=digest(data["rows"])))
                print(i + 1, dest(job).name, round(data["seconds"], 2), flush=True)
            except Exception:
                for _, future in tasks:
                    future.cancel()
                print(traceback.format_exc(), flush=True)
                raise
    df = pd.DataFrame([row for j in jobs for row in recover(dest(j), j)])
    keys = ["context", "seed", "policy"]
    assert len(df) == m["expected"] and not df.duplicated(keys).any()
    assert df.groupby(keys[:2]).request_hash.nunique().eq(1).all()
    df.to_csv(out / "runs_by_seed.csv", index=False)
    df[keys + ["bytes", "bytes_by_class", "dropped_copies", "expired", "peak_buffer"]].to_csv(
        out / "policy_costs.csv", index=False
    )
    df[
        keys
        + ["transfers", "delivered_transfers", "accepted_transfers", "reclaimed", "locked_value"]
    ].to_csv(out / "backlog_and_locks.csv", index=False)
    if not pilot:
        analysis(df, out)
    save(
        meta,
        dict(
            m,
            finished=utc(),
            actual=len(df),
            failed=[],
            peak_worker_bytes=max(json.loads(dest(j).read_text())["rss"] for j in jobs),
        ),
    )
    (out / "SHA256SUMS").write_bytes(
        "".join(
            f"{sha(p)}  {p.relative_to(out).as_posix()}\n"
            for p in sorted(out.rglob("*"))
            if p.is_file() and p.name != "SHA256SUMS"
        ).encode()
    )


if __name__ == "__main__":
    main(*sys.argv[1:])
