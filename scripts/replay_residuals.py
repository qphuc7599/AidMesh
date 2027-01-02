"""Supplemental A6 accounting audit, conditional on measured release maps."""
import json
import sys
import platform
from pathlib import Path
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from itertools import zip_longest
from math import isclose

from scripts.audit_replay_keys import CFG, HOUR_US, read, write, git, now, load, configs, indexed, sha256_file


def endpoints(releases, terminal, horizon, cap, wire):
    assert terminal.keys() <= releases.keys()
    n = len(terminal)
    delays = sum(t - releases[r][0] for r, (t, _) in terminal.items())
    residual_time = sum(max(0, horizon - v[0]) for r, v in releases.items() if r not in terminal)
    lost = [r for r, (_, label) in terminal.items() if label == "receipt_conflict"]
    units = sum(releases[r][2] for r in lost)
    return dict(
        bytes_per_settlement=wire / n if n else None,
        conflicts=len(lost),
        duplicate_exposure=units,
        exposure_cap_ratio=units / cap if cap else 0,
        mean_settlement_hours=delays / n / HOUR_US if n else None,
        pending_receipts=len(releases) - n,
        rmst_hours=(delays + residual_time) / len(releases) / HOUR_US if releases else 0,
        settled_receipts=n,
    )


def ordered(terminal):
    return sorted((t, r, label) for r, (t, label) in terminal.items())


def residuals(args):
    root, old, new, row = args
    scenario, method, s = (old[k] for k in ("scenario_id", "method", "seed"))
    seed = int(s)
    a, t = load(root / "raw/confirmatory/CONFIRMATORY_Q1_20260712" / scenario / method /
                f"seed-{seed:04d}/events.jsonl", old["event_checksum"])
    b, u = load(root / "results/postreview_original_registry_20260910/replay_raw/POSTREVIEW_ORIGINAL_REPLAY_20260910" /
                scenario / method / f"seed-{seed:05d}/events.jsonl.gz", new["event_checksum"])
    assert a == b and row["replay_current"] == row["both_reverse"] == "1"
    out = dict(scenario_id=scenario, method=method, seed=seed,
               event_digest_changed=old["event_checksum"] != new["event_checksum"],
               registry_changed=old["registry_sha256"] != new["registry_sha256"])
    first = next(((i, v, w) for i, (v, w) in enumerate(zip_longest(ordered(t), ordered(u)), 1)
                  if v != w), (None, None, None))
    out["first_terminal_rank"] = first[0]
    for key, data, events, diff in [("original", old, t, first[1]), ("replay", new, u, first[2])]:
        out[key + "_us"] = diff[0] if diff else None
        out[key + "_type"] = diff[2] if diff else None
        y = endpoints(a, events, configs()[scenario]["analysis_horizon_us"],
                      int(data["risk_cap"]), int(data["transmitted_bytes"]))
        fields = [k for k,v in y.items() if (data[k] != "" if v is None else
                  not data[k] or not isclose(v, float(data[k]), rel_tol=1e-12, abs_tol=1e-12))]
        out[key + "_residuals"] = "|".join(fields)
    assert set(row["changes"].split("|")) <= set(y) | {""}
    return out


def main(root, out):
    assert __debug__ and not git("status", "--porcelain", "--untracked-files=no")
    inputs = json.loads((CFG / "inputs.json").read_text())
    for p,h in inputs.items():
        assert sha256_file(root / p) == h
    old, new, controller, _ = list(inputs)
    index = Path("results/A6_20270102_replay/cells.csv")
    keys = ["scenario_id", "method", "seed"]
    a,b,c = [indexed(read(p), keys) for p in (root / old, root / new, index)]
    assert a.keys() == b.keys() == c.keys() and len(c) == 2650
    x = indexed(read(root / controller), ["load_factor","partition_hours","invalid_priority_fraction","seed","policy"])
    strata = defaultdict(list)
    for k in x:
        if k[-1] != "fifo":
            continue
        methods = [x[k[:-1] + (label,)] for label in ("fifo","edf","receipt_priority")]
        assert len({r["workload_sha256"] for r in methods}) == 1
        f,e,v = [float(r["receipt_median_delay_s"]) for r in methods]
        strata[k[:3]].append((k[3],v<f,v==e))
    assert len(x)==1080 and len(strata)==12
    groups = []
    for k, values in sorted(strata.items()):
        assert len(values)==len(set(v[0] for v in values))==30
        groups.append(dict(load=k[0],partition=k[1],invalid=k[2],workloads=30,
                           faster_fifo=sum(v[1] for v in values),tied_edf=sum(v[2] for v in values)))
    out.mkdir()
    meta = dict(code=git("rev-parse","HEAD"), prereg=git("rev-parse","e54ce55"),
                inputs=inputs, index=sha256_file(index), start=now(),host="lab-win-01",
                os=platform.platform(),python=platform.python_version(),workers=3)
    (out / "manifest.json").write_text(json.dumps(meta,indent=2))
    write(out / "strata.csv",groups)
    with ProcessPoolExecutor(3) as workers:
        rows=[]
        for row in workers.map(residuals,[(root,a[k],b[k],c[k]) for k in a],chunksize=8):
            rows.append(row)
            if len(rows)%250==0:print(len(rows),now(),flush=True)
    write(out / "divergences.csv",rows)
    meta.update(actual=len(rows),end=now(),totals={name:sum(bool(r[name]) for r in rows)
                for name in list(rows[0])[3:]})
    (out / "manifest.json").write_text(json.dumps(meta,indent=2))
    (out / "SHA256SUMS").write_bytes("".join(
        f"{sha256_file(p)}  {p.name}\n" for p in sorted(out.iterdir())).encode())
    print(meta["totals"])


if __name__ == "__main__":
    main(*map(Path,sys.argv[1:]))
