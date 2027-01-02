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


from fractions import Fraction as F
from urllib.request import urlopen
from aidmesh.allocator import allocation_baselines, progressive_fill, normalize_problem
from aidmesh.allocator.full_box import lexicographic_full_box
from aidmesh.allocator.progressive_fill import PackingProblem, AllocationMatrix, round_allocation
from aidmesh.allocator.certificate import certify_rounding

URL = "https://data.humdata.org/dataset/019de7ad-8043-4755-b1fb-f84ce4b961a5/resource/4d9edbf8-fd51-414a-8eca-eb9b3c670116/download/ukr_hpc_needs_api_2025.csv"
FIELDS = ("FSC", "WSH")


def parse(rows):
    totals = {}
    codes = set()
    for r in rows:
        g = r["Admin 1 PCode"]
        if not g.startswith("UA") or r["Admin 2 PCode"] or r["Category"] != "total":
            continue
        if r["Cluster"] == "ALL":
            codes.add(g)
        k = r["Cluster"]
        if k not in FIELDS or not r["In Need"]:
            continue
        if (g, k) in totals or not r["In Need"].isdigit():
            raise ValueError("ambiguous aggregate")
        totals[g, k] = int(r["In Need"])
    demand = {
        g: {k: totals[g, k] for k in FIELDS}
        for g in sorted(codes)
        if all((g, k) in totals for k in FIELDS)
    }
    if not demand:
        raise ValueError("no complete pairs")
    for k in FIELDS:
        assert sum(d[k] for d in demand.values()) == sum(
            v for (g, m), v in totals.items() if m == k and g in demand
        )
    return demand, sorted(codes - set(demand))


def run(demand, rates):
    stock = {
        k: sum(d[k] for d in demand.values()) * rate // 100
        for k, rate in zip(FIELDS, rates, strict=True)
    }
    case = "-".join(map(str, rates))
    p = normalize_problem(
        PackingProblem(
            "HDX2025",
            demand,
            stock,
            {g: 1 for g in demand},
            {k: 1 for k in FIELDS},
            {g: {k: F(d[k], sum(d.values())) for k in FIELDS} for g, d in demand.items()},
        )
    )
    # Solve only the continuous LP in thousands. Restore person units before any rounding.
    scale = 1000
    scaled = normalize_problem(
        PackingProblem(
            "HDX2025",
            {g: {k: F(n, scale) for k, n in d.items()} for g, d in demand.items()},
            {k: F(n, scale) for k, n in stock.items()},
            p.weights,
            p.conversion_factors,
            p.directions,
            {k: F(1, scale) for k in FIELDS},
        )
    )

    def exact(first):
        from aidmesh.allocator.verify_face import check

        result = lexicographic_full_box(scaled, utility_first=first)
        assert all(check(c) for c in result.certificates)
        return {g: {k: a * scale for k, a in row.items()} for g, row in result.amounts.items()}

    simple = allocation_baselines(p)
    methods = {k: simple[k] for k in ["equal-share", "demand-proportional", "utility-only"]}
    methods.update(
        progressive=progressive_fill(p),
        leximin=exact(False),
        utility_first=exact(True),
    )
    for method, a in methods.items():
        x = AllocationMatrix(
            "common",
            p.cell,
            p.groups,
            p.categories,
            a if isinstance(a, dict) else a.amounts,
            p.demand,
            p.stock,
            p.weights,
            p.conversion_factors,
            p.units,
        )
        y = round_allocation(x, seed="C5/" + case)
        assert certify_rounding(p, x, y)
        for state, z in [("divisible", x), ("integer", y)]:
            z.assert_feasible()
            for g, d in demand.items():
                total = sum(z.amounts[g].values())
                yield dict(
                    case=case,
                    method=method,
                    state=state,
                    region=g,
                    service=float(total / sum(d.values())),
                    utility=str(total),
                    feasible=True,
                    **{k + "_need": d[k] for k in FIELDS},
                    **{k + "_assigned": str(z.amounts[g][k]) for k in FIELDS},
                )


if __name__ == "__main__":
    source, out = map(Path, sys.argv[1:])
    if not source.exists():
        with urlopen(URL, timeout=60) as response, source.open("xb") as f:
            f.write(response.read())
    if sha(source) != "b0fb9532cc192c7176fef7cd74fb654235e28f2459c95c2aee504c8f68f34295":
        raise ValueError("changed dataset")
    begin(out, "C5", [source])
    with source.open(encoding="utf-8-sig") as f:
        d, missing = parse(csv.DictReader(f))
    rows = []
    for rates in [(35, 35), (60, 60), (90, 90), (35, 90)]:
        rows += list(run(d, rates))
    assert len(rows) == 1200
    table(out, "groups.csv", rows)
    summary = []
    for case, m, s in sorted(set((r["case"], r["method"], r["state"]) for r in rows)):
        v = [r for r in rows if (r["case"], r["method"], r["state"]) == (case, m, s)]
        summary.append(
            dict(
                case=case,
                method=m,
                state=s,
                minimum=min(r["service"] for r in v),
                utility=str(sum(F(r["utility"]) for r in v)),
            )
        )
    table(out, "summary.csv", summary)
    finish(
        out,
        len(rows),
        regions=len(d),
        missing=missing,
        source=URL,
        attribution="Humanitarian partners, UNOCHA, HDX Ukraine Humanitarian Needs 2025, CC BY. Filtered and transformed for simulation.",
        totals={k: sum(x[k] for x in d.values()) for k in FIELDS},
    )
