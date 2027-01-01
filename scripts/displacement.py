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


from dataclasses import replace
from unittest.mock import patch
from concurrent.futures import ProcessPoolExecutor
from aidmesh.simulator.experiment import (
    _world,
    _integer,
    _uniform,
    _reachable_witnesses,
    run_experiment,
)
from aidmesh.config import load_scenario
from collections import defaultdict

CORE = Path("configs/confirmatory/core_w08_p24.yaml")


def classify(x, y, q):
    if max(len(x), len(y)) >= q:
        return "quorum"
    if x and y and len(x | y) >= q:
        return "split"
    return "insufficient"


def run(args):
    seed, rate, code = args
    c = load_scenario(CORE)
    c["seed"] = seed
    p = c["population"]
    n = p["beneficiaries"]
    m = p["sites"]
    moved = set(sorted(range(n), key=lambda i: _uniform(seed, "move", i))[: n * rate // 100])
    attempts = []
    for a in _world(c):
        i = a.beneficiary
        site = i % m
        if i in moved:
            site = (site + 1 + _integer(seed, m - 1, "other", i)) % m
        if a.adversarial_duplicate:
            site = (site + 1 + _integer(seed, m - 1, "duplicate-site", i)) % m
        attempts.append(replace(a, site=site, cell=site % p["risk_cells"]))
    released = []
    from aidmesh.simulator.experiment import Release

    def capture(*a, **kw):
        r = Release(*a, **kw)
        released.append(r)
        return r

    with (
        patch("aidmesh.simulator.experiment._world", return_value=tuple(attempts)),
        patch("aidmesh.simulator.experiment.Release", capture),
    ):
        result = run_experiment(c, "aidmesh_transferable_rights", software_commit=code)
    assert len(released) == result.accepted_releases
    by_id = {r.request_id: r for r in released}
    events = defaultdict(list)
    for a in attempts:
        events[a.beneficiary].append(a)
    pairs = []
    groups = defaultdict(list)
    for i, items in events.items():
        a = items[0]
        ok = [by_id[t.request_id] for t in items if t.request_id in by_id]
        if len(items) == 2:
            b = items[1]
            x = set(_reachable_witnesses(c, a))
            y = set(_reachable_witnesses(c, b)) - (
                x - set(range(c["adversary"]["byzantine_witnesses"]))
            )
            for t, u in [(a, x), (b, y)]:
                r = by_id.get(t.request_id)
                assert (len(u) >= 5) == bool(r and r.path == "quorum")
            pairs.append(
                dict(
                    seed=seed,
                    rate=rate,
                    tag=a.nullifier,
                    home=i % m,
                    a=a.request_id,
                    b=b.request_id,
                    site_a=a.site,
                    site_b=b.site,
                    ta=a.created_us,
                    tb=b.created_us,
                    near=b.created_us - a.created_us <= 600000000,
                    shares_a=len(x),
                    shares_b=len(y),
                    intersection=len(x & y),
                    before=classify(x, y, 5),
                    after_a=by_id[a.request_id].path if a.request_id in by_id else "denied",
                    after_b=by_id[b.request_id].path if b.request_id in by_id else "denied",
                )
            )
        r = by_id.get(a.request_id)
        for group in ["all", "moved" if i in moved else "home"] + (
            ["replay"] if len(items) == 2 else []
        ):
            groups[group].append(
                (
                    bool(ok),
                    not r,
                    sum(q.path == "fallback" for q in ok),
                    a.value * max(0, len(ok) - 1),
                    r.released_us - a.created_us if r else None,
                )
            )
    metrics = []
    for k in ["all", "home", "moved", "replay"]:
        v = groups[k]
        totals = [sum(x[j] for x in v) for j in range(4)]
        latency = [x[4] for x in v if x[4] != None]
        metrics.append(
            dict(
                seed=seed,
                rate=rate,
                group=k,
                n=len(v),
                covered=totals[0],
                coverage=totals[0] / len(v) if v else None,
                primary_denied=totals[1],
                denial_rate=totals[1] / len(v) if v else None,
                fallback=totals[2],
                duplicate_units=totals[3],
                mean_primary_us=sum(latency) / len(latency) if latency else None,
                checksum=result.event_checksum,
            )
        )
    assert (
        metrics[0]["covered"] == result.completed_requests
        and metrics[0]["duplicate_units"] == result.physical_duplicate_exposure
    )
    return pairs, metrics


if __name__ == "__main__":
    out = Path(sys.argv[1])
    code = begin(out, "B7", [CORE])
    pairs, rows = [], []
    with ProcessPoolExecutor(4) as pool:
        for pair, row in pool.map(
            run, [(s, r, code) for s in range(1703161000, 1703161030) for r in [0, 10, 30]]
        ):
            pairs += pair
            rows += row
    table(out, "pairs.csv", pairs)
    table(out, "groups.csv", rows)
    near = [r for r in pairs if r["near"] and not r["rate"]]
    finish(
        out,
        len(rows) // 4,
        near=len(near),
        both_below=sum(r["before"] != "quorum" for r in near),
        split=sum(r["before"] == "split" for r in near),
    )
