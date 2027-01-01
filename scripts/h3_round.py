"""Replay both states for every H3 method on matched inputs."""

from pathlib import Path
import sys, json, platform, csv
from itertools import product
from concurrent.futures import ProcessPoolExecutor
from fractions import Fraction as F
from scripts.exact_faces import world, git, now, sha, lexicographic_full_box
from aidmesh.allocator import allocation_baselines, progressive_fill
from aidmesh.allocator.progressive_fill import AllocationMatrix, round_allocation
from aidmesh.allocator.certificate import certify_rounding

CFG = Path("configs/postreview_20260928/h3_fixed_replication.json")


def score(p, x):
    services = []
    utility = F(0)
    volume = F(0)
    for g in p.groups:
        amount = sum(p.conversion_factors[k] * x[g][k] for k in p.categories)
        utility += amount * p.weights[g]
        volume += sum(x[g].values())
        if p.aggregate_demand[g] > 0:
            services.append(amount / (p.weights[g] * p.aggregate_demand[g]))
    return dict(
        minimum=str(min(services)),
        weightedUtility=str(utility),
        fulfillment=str(volume),
        unused=str(sum(p.stock.values()) - volume),
    )


def integer(p, x, rotation):
    a = AllocationMatrix(
        "common",
        p.cell,
        p.groups,
        p.categories,
        x,
        p.demand,
        p.stock,
        p.weights,
        p.conversion_factors,
        p.units,
    )
    b = round_allocation(a, seed=rotation)
    if not certify_rounding(p, a, b):
        raise ValueError("certificate")
    return b.amounts


def run(task):
    seed, source, out, code, h = task
    r = json.loads(CFG.read_text())
    dest = out / "shards" / f"{seed}.json"
    if dest.exists():
        d = json.loads(dest.read_text())
        if d["seed"] != seed or d["code"] != code or d["input"] != h:
            raise ValueError("drift")
        return
    path = source / "shards" / f"seed-{seed}.json"
    if sha(path) != h:
        raise ValueError("historical checksum")
    orig = json.loads(path.read_text())
    rows = []
    if orig["seed"] != seed:
        raise ValueError("seed")
    for j, ((sk, su), old) in enumerate(
        zip(product(r["demandSkew"], r["stockSufficiency"]), orig["conditions"], strict=True)
    ):
        if (old["seed"], old["demandSkew"], old["stockSufficiency"]) != (seed, sk, su):
            raise ValueError("condition")
        p = world(seed, sk, su)
        opts = allocation_baselines(p)
        opts["progressive-fill"] = progressive_fill(p)
        for i, m in enumerate(r["methods"][:2]):
            opts[m] = lexicographic_full_box(p, utility_first=bool(i))
        rotation = f"B3/{seed}/{j}"
        for m, ref in zip(r["methods"], old["rows"], strict=True):
            if m != ref["method"]:
                raise ValueError("method")
            x = opts[m].amounts
            before = score(p, x)
            diff = [
                k
                for k in ("minimum", "weightedUtility", "fulfillment")
                if F(before[k]) != F(ref[k])
            ]
            y = integer(p, x, rotation)
            max_error = max(
                abs(x[g][k] - y[g][k]) / p.units[k] for g in p.groups for k in p.categories
            )
            for state, s in [("divisible", before), ("integer", score(p, y))]:
                rows.append(
                    dict(
                        seed=seed,
                        condition=j,
                        skew=sk,
                        supply=su,
                        rotation=rotation,
                        method=m,
                        state=state,
                        **s,
                        max_rounding_error_units=str(max_error),
                        archived_divisible_differences="|".join(diff),
                        feasible=True,
                    )
                )
    tmp = dest.with_suffix(".part")
    tmp.write_text(
        json.dumps(dict(seed=seed, code=code, input=h, rows=rows), separators=(",", ":"))
    )
    tmp.replace(dest)


def main(root, out, n):
    src = root / "results/h3_fixed_replication_20260928"
    sums = src / "CHECKSUMS.sha256"
    if sha(sums) != "e2e9d70f05e52f8f3c81d957b54f2bae77660838e255675d654ec1a64c7ab2d3":
        raise ValueError("input list")
    hashes = {p: h for h, p in (x.split() for x in sums.read_text().splitlines())}
    code = git("rev-parse", "HEAD")
    if git("status", "--porcelain", "--untracked-files=no"):
        raise ValueError("dirty")
    (out / "shards").mkdir(exist_ok=True, parents=True)
    m = out / "manifest.json"
    if not m.exists():
        m.write_text(
            json.dumps(
                dict(
                    code=code,
                    start=now(),
                    workers=n,
                    prereg=git("log", "-1", "--format=%H", "--", "configs/todo_202701/B3"),
                    input=sha(sums),
                    config=sha(CFG),
                    host="lab-win-01",
                    cpu=platform.processor(),
                    os=platform.platform(),
                    ram_bytes=16873545728,
                    python=platform.python_version(),
                )
            )
        )
    meta = json.loads(m.read_text())
    if code != meta["code"] or "end" in meta:
        raise ValueError("bad resume")
    with ProcessPoolExecutor(n) as pool:
        for i, _ in enumerate(
            pool.map(
                run,
                [
                    (s, src, out, code, hashes[f"shards/seed-{s}.json"])
                    for s in range(200001, 200641)
                ],
            )
        ):
            if i % 10 == 0:
                print(i + 1, now(), flush=True)
    rows = []
    for p in sorted((out / "shards").glob("*.json")):
        rows += json.loads(p.read_text())["rows"]
    if (
        len(rows) != 69120
        or len({(r["seed"], r["condition"], r["method"], r["state"]) for r in rows}) != 69120
    ):
        raise ValueError("grid")
    with (out / "metrics.csv").open("x", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)
    m.write_text(
        json.dumps(
            dict(
                meta,
                end=now(),
                rows=len(rows),
                discrepancies=sum(
                    bool(r["archived_divisible_differences"]) and r["state"] == "divisible"
                    for r in rows
                ),
            ),
            indent=2,
        )
    )
    (out / "SHA256SUMS").write_bytes(
        "".join(f"{sha(p)}  {p.name}\n" for p in [m, out / "metrics.csv"]).encode()
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]))
