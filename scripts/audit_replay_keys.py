"""Retrospective audit using only the immutable historical releases and matched replay."""

from pathlib import Path
import csv, json, gzip, hashlib, sys, platform, subprocess, math
from datetime import datetime, timezone
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
import yaml
from aidmesh.simulator.experiment import _uniform, HOUR_US, _integer
from aidmesh.manifest import sha256_file
from aidmesh.common.canonical import stable_hash

CFG = Path("configs/todo_202701/A6")


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def now():
    return datetime.now(timezone.utc).isoformat()


def read(p):
    with p.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def write(p, rows):
    with p.open("x", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)


def indexed(rows, keys):
    d = {tuple(row[k] for k in keys): row for row in rows}
    if len(d) != len(rows):
        raise ValueError("duplicate cells")
    return d


@lru_cache(maxsize=1)
def configs():
    result = {}
    for x in yaml.safe_load(Path("configs/confirmatory/registry.yaml").read_text())["scenarios"]:
        c = yaml.safe_load(Path(x["config"]).read_text())
        result[c["scenario_id"]] = c
    return result


def load(p, h):
    data = gzip.open(p, "rb").read() if p.suffix == ".gz" else p.read_bytes()
    assert hashlib.sha256(data).hexdigest() == h
    releases = {}
    ends = {}
    for line in data.splitlines():
        if (
            b"inventory_released" not in line
            and b"receipt_settled" not in line
            and b"receipt_conflict" not in line
        ):
            continue
        e = json.loads(line)
        rid = e["receipt_id"]
        if e["event_type"] == "inventory_released":
            releases[rid] = (
                e["sim_time_us"],
                e["path"],
                e["value_units"],
                e["nullifier_hash"],
                e["deadline_us"],
                e["actor_id"],
                e["copies"],
            )
        else:
            ends[rid] = (e["sim_time_us"], e["event_type"])
    return releases, ends


def audit(args):
    root, old, new = args
    name, method, seed = old["scenario_id"], old["method"], int(old["seed"])
    before, prior = load(
        root
        / "raw/confirmatory/CONFIRMATORY_Q1_20260712"
        / name
        / method
        / f"seed-{seed:04d}/events.jsonl",
        old["event_checksum"],
    )
    after, replayed = load(
        root
        / "results/postreview_original_registry_20260910/replay_raw/POSTREVIEW_ORIGINAL_REPLAY_20260910"
        / name
        / method
        / f"seed-{seed:05d}/events.jsonl.gz",
        new["event_checksum"],
    )
    assert before == after and len(before) == int(old["accepted_releases"]) == int(
        new["accepted_releases"]
    )
    c = configs()[name]
    part = c["network"]["partition_us"]
    ttl = c["routing"]["ttl_us"]
    loss = min(0.98, c["network"]["loss"] + c["adversary"]["relay_drop_fraction"])
    mult = {"staff_ferry": 0.8, "sparse": 2.0, "clustered": 1.3, "trace": 1.0}[
        c["network"]["mobility_family"]
    ]

    def different(a, b):
        if a == b:
            return False
        try:
            return not math.isclose(float(a), float(b), rel_tol=1e-12, abs_tol=1e-12)
        except ValueError:
            return True

    diff = sorted(
        k
        for k in old
        if k not in ("registry_sha256", "event_checksum") and different(old[k], new[k])
    )
    pred = {k: [] for k in ("shared", "contact", "delivery", "both", "both_reverse")}
    if before:
        for i in range(c["population"]["beneficiaries"]):
            for j in (0, 1):
                req = f"r-{i:06d}-{j}"
                site = i % c["population"]["sites"]
                if j:
                    if _uniform(seed, "adversarial", i) >= c["adversary"]["beneficiary_fraction"]:
                        continue
                    site = (
                        site + 1 + _integer(seed, c["population"]["sites"] - 1, "duplicate-site", i)
                    ) % c["population"]["sites"]
                paths = (
                    ["online"]
                    if method in ["online_only", "first_seen_dtn"]
                    else ["quorum", "fallback"]
                )
                for path in paths:
                    rid = stable_hash(
                        dict(run=old["run_id"], request=req, path=path),
                        domain="aidmesh/simulator/receipt/v1",
                    )
                    if rid not in before:
                        continue
                    t, branch, v, tag, deadline, actor, copies = before[rid]
                    assert actor == f"site-{site}" and branch == path
                    # For online service at the end of the partition, earlier attempts
                    # still expire at their original deadline.
                    base = max(t, part)
                    keys = [(req,), (req, method), (method, req)]
                    delivery = [
                        _uniform(seed, "delivery", *key) <= 1 - loss ** max(1, copies)
                        for key in keys
                    ]
                    delay = [
                        int(HOUR_US * mult * (0.2 + 1.8 * _uniform(seed, "contact", *key)))
                        for key in keys
                    ]
                    if path == "fallback" and c["routing"]["method"] == "risk_priority":
                        delay = [int(d * 0.65) for d in delay]
                    for mode, (x, y) in zip(
                        pred, [(0, 0), (1, 0), (0, 1), (1, 1), (2, 2)], strict=True
                    ):
                        if delivery[y] and base + delay[x] <= min(
                            c["analysis_horizon_us"],
                            (deadline if method == "online_only" and t == part else t + ttl),
                        ):
                            pred[mode].append((base + delay[x], rid, tag))
                    break

    def events(rows):
        seen = set()
        out = {}
        for t, rid, tag in sorted(rows):
            out[rid] = (t, "receipt_conflict" if tag in seen else "receipt_settled")
            seen.add(tag)
        return out

    stats = {k: int(events(v) == prior) for k, v in pred.items()}
    return dict(
        scenario_id=name,
        method=method,
        seed=seed,
        release_match=int(before == after),
        changes="|".join(diff),
        replay_current=int(events(pred["shared"]) == replayed),
        **stats,
    )


def main(root, out, n):
    assert __debug__ and not git("status", "--porcelain", "--untracked-files=no")
    files = json.loads((CFG / "inputs.json").read_text())
    for f, h in files.items():
        assert sha256_file(root / f) == h
    hist, replay, receipt, _ = list(files)
    fields = ["scenario_id", "method", "seed"]
    old, new = [indexed(read(root / p), fields) for p in [hist, replay]]
    assert old.keys() == new.keys() and len(old) == 2650
    data = read(root / receipt)
    joined = indexed(
        data, ["load_factor", "partition_hours", "invalid_priority_fraction", "seed", "policy"]
    )
    matches = []
    for key, r in joined.items():
        if key[-1] != "receipt_priority":
            continue
        fifo, edf = [joined[key[:-1] + (name,)] for name in ("fifo", "edf")]
        assert r["workload_sha256"] == fifo["workload_sha256"] == edf["workload_sha256"]
        value, f, e = [float(x["receipt_median_delay_s"]) for x in (r, fifo, edf)]
        matches.append(
            dict(
                workload=r["workload_sha256"],
                seed=r["seed"],
                beats_FIFO=value < f,
                ties_EDF=value == e,
            )
        )
    assert len(matches) == 360
    out.mkdir(parents=True, exist_ok=False)
    write(out / "controller.csv", matches)
    m = dict(
        start=now(),
        host="lab-win-01",
        cpu=platform.processor(),
        ram_bytes=16873545728,
        os=platform.platform(),
        python=platform.python_version(),
        code=git("rev-parse", "HEAD"),
        prereg=git("log", "-1", "--format=%H", "--", str(CFG / "design.md")),
        inputs=files,
        workers=n,
    )
    (out / "manifest.json").write_text(json.dumps(m, indent=1))
    rows = []
    with ProcessPoolExecutor(n) as pool:
        for row in pool.map(audit, [(root, old[k], new[k]) for k in old], chunksize=10):
            rows.append(row)
            if len(rows) % 100 == 0:
                print(len(rows), now(), flush=True)
    write(out / "cells.csv", rows)
    totals = {k: sum(row[k] for row in rows) for k in list(rows[0])[5:]}
    totals.update(
        {k: sum(k in r["changes"].split("|") for r in rows) for k in next(iter(old.values()))}
    )
    totals.update(
        changed=sum(bool(r["changes"]) for r in rows),
        beats_fifo=sum(r["beats_FIFO"] for r in matches),
        ties_edf=sum(r["ties_EDF"] for r in matches),
    )
    (out / "manifest.json").write_text(json.dumps(dict(m, totals=totals, end=now()), indent=2))
    (out / "SHA256SUMS").write_bytes(
        "".join(f"{sha256_file(p)}  {p.name}\n" for p in sorted(out.iterdir())).encode()
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]))
