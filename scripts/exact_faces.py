"""Compare verified exact face decisions to the published numerical support rule."""

import csv
import gzip
import hashlib
import json
import platform
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime
from fractions import Fraction as F
from itertools import product
from pathlib import Path

import numpy as np
from scipy.optimize import linprog

from aidmesh.allocator.full_box import lexicographic_full_box, normalize_problem
from aidmesh.allocator.verify_face import check
from aidmesh.experiments.allocation import generate_problem


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def now():
    return datetime.now(UTC).isoformat()


def git(*a):
    return subprocess.check_output(["git", *a], text=True).strip()


def world(seed, skew, supply):
    return normalize_problem(
        generate_problem(seed, groups=12, categories=3, demand_skew=skew, stock_sufficiency=supply)
    )


def legacy(cert):
    def arr(a):
        return np.array([[float(F(v)) for v in r] for r in a]) if a else None

    def vec(a):
        return [float(F(v)) for v in a] if a else None

    r = linprog(
        vec(cert["c"]),
        A_ub=arr(cert["A_ub"]),
        b_ub=vec(cert["b_ub"]),
        A_eq=arr(cert["A_eq"]),
        b_eq=vec(cert["b_eq"]),
        bounds=[[None if v is None else float(F(v)) for v in row] for row in cert["bounds"]],
        method="highs",
    )
    if not r.success or abs(r.fun - float(F(cert["objective"]))) > 1e-7:
        return []
    g = cert["active"]
    return [
        name
        for name, m, a in zip(
            g, r.ineqlin.marginals[-len(g) :], cert["A_ub"][-len(g) :], strict=True
        )
        if abs(m) > 1e-9
        and sum(F(v) * F(w) for v, w in zip(a, cert["primal"], strict=True) if v != "0") == 0
    ]


def run(args):
    out, code, row = args
    key = row["key"]
    dest = out / "stage_certificates" / (key.replace("/", "_") + ".json.gz")
    if dest.exists():
        a = json.loads(gzip.decompress(dest.read_bytes()))
        if a["code"] != code or a["key"] != key:
            raise ValueError("resume drift")
        return a["summary"]
    p = world(row["seed"], row["skew"], row["supply"])
    identity = hashlib.sha256(repr(p).encode()).hexdigest()
    start = time.perf_counter()
    data = []
    summary = []
    for i, orig in enumerate(row["rows"][-2:]):
        try:
            result = lexicographic_full_box(p, utility_first=bool(i))
            stages = []
            for cert in result.certificates:
                check(cert)
                if "active" in cert:
                    cert["legacy_support"] = legacy(cert)
                    stages.append(cert)
            same = all(c["legacy_support"] == c["fixed"] for c in stages)
            minimum = min(result.ratios.values())
            value = sum(sum(q.values()) for q in result.amounts.values())
            data.append(
                dict(certificates=result.certificates, amounts=result.amounts, ratios=result.ratios)
            )
            summary.append(
                dict(
                    key=key,
                    input_sha=identity,
                    profile=orig["method"],
                    stages=len(stages),
                    fixed_sets_identical=same,
                    levels_identical=True if same else "unresolved",
                    ratios_identical=True if same else "unresolved",
                    allocation_identical=True if same else "unresolved",
                    minimum_match=minimum == F(orig["minimum"]),
                    utility_match=result.utility == F(orig["weighted_utility"]),
                    fulfillment_match=value == F(orig["fulfillment"]),
                    seconds_cumulative=time.perf_counter() - start,
                    error="",
                )
            )
        except (ArithmeticError, ValueError) as e:
            summary.append(dict(key=key, profile=orig["method"], error=str(e)))
    tmp = dest.with_suffix(".part")
    tmp.write_bytes(
        gzip.compress(
            json.dumps(
                dict(code=code, key=key, summary=summary, proofs=data),
                default=str,
                separators=(",", ":"),
            ).encode(),
            compresslevel=5,
            mtime=0,
        )
    )
    tmp.replace(dest)
    return summary


def main(root, out, n):
    source = root / "results/strong_allocation_20260910_v6/runs.jsonl"
    if sha(source) != "270245aeee7cb87066982d9b74f701959593e44ccbfec37570e53912a0d8934d":
        raise ValueError("inputs")
    cases = list(map(json.loads, source.read_text().splitlines()))
    if [r["key"] for r in cases] != [
        f"{a}/{b}/{c}" for a, b, c in product(range(99701, 99731), (0.2, 1, 5), (0.35, 0.6, 0.9))
    ]:
        raise ValueError("grid")
    code = git("rev-parse", "HEAD")
    if git("status", "--porcelain", "--untracked-files=no"):
        raise ValueError("dirty")
    (out / "stage_certificates").mkdir(exist_ok=True, parents=True)
    m = out / "manifest.json"
    if not m.exists():
        m.write_text(
            json.dumps(
                dict(
                    start=now(),
                    code=code,
                    prereg=git("log", "-1", "--format=%H", "--", "configs/todo_202701/B2"),
                    input=sha(source),
                    workers=n,
                    host="lab-win-01",
                    cpu=platform.processor(),
                    ram_bytes=16873545728,
                    os=platform.platform(),
                    python=platform.python_version(),
                )
            )
        )
    meta = json.loads(m.read_text())
    if code != meta["code"] or "end" in meta:
        raise ValueError("bad resume")
    rows = []
    with ProcessPoolExecutor(n) as pool:
        for i, part in enumerate(pool.map(run, [(out, code, r) for r in cases])):
            rows += part
            if i % 10 == 0:
                print(i + 1, now(), sum(bool(r["error"]) for r in rows), flush=True)
    with (out / "per_instance.csv").open("x", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        w.writeheader()
        w.writerows(rows)
    m.write_text(
        json.dumps(
            dict(
                meta,
                end=now(),
                profiles=len(rows),
                errors=sum(bool(r["error"]) for r in rows),
                matches={
                    k: sum(r.get(k) == True for r in rows)
                    for k in rows[0]
                    if k.endswith(("_match", "_identical"))
                },
            ),
            indent=2,
        )
    )
    (out / "SHA256SUMS").write_bytes(
        "".join(
            f"{sha(p)}  {p.relative_to(out).as_posix()}\n"
            for p in sorted(out.rglob("*"))
            if p.is_file() and p.name != "SHA256SUMS"
        ).encode()
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]))
