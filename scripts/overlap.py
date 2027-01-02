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
    prereg = git("log", "-1", "--format=%H", "--", "configs/todo_202701/" + tid + "/independent.md")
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
from dataclasses import replace
import heapq, math
import numpy as np, pandas as pd
from aidmesh.experiments.matched_receipt_queue import QueueJob

CFG = Path("configs/postreview_20260910/matched_receipt_controller.json")


def stream(c, s, l, p, f):
    cells = list(product(c["loadFactors"], c["partitionHours"], c["invalidPriorityFractions"]))
    if len(cells) != 12 or not 1703153000 <= s < 1703153030:
        raise ValueError("unexpected grid or block")
    return 1703153000 + 12 * (s - 1703153000) + cells.index((l, p, f))


def jobs(c, s, l, p, f, *, independent=False):
    rng = np.random.default_rng(stream(c,s,l,p,f) if independent else
                                s + int(l * 1000) + int(p * 10) + int(f * 100))
    rb = c["receiptWireBytesPerCopy"] * c["copyAllowance"]
    bg = np.array(c["backgroundWireBytesPerCopy"]) * c["copyAllowance"]
    duration = c["horizonHours"] * 3600
    n = int(
        l
        * (c["bandwidthBps"] * duration / 8)
        / (c["receiptFraction"] * rb + (1 - c["receiptFraction"]) * bg.mean())
    )
    js = []
    for j, t in enumerate(np.sort(rng.uniform(0, duration, n))):
        receipt = rng.random() < c["receiptFraction"]
        if receipt and rng.random() < f:
            continue
        js.append(
            QueueJob(
                f"S{s}-{j:06d}",
                float(t),
                float(max(t, p * 3600)),
                float(t + 3600),
                rb if receipt else int(rng.choice(bg)),
                "receipt" if receipt else "background",
            )
        )
    return js, n - len(js)


def queue(js, policy, rate):
    # Inputs are ordered by ready time then job ID.
    waiting = []
    t = 0
    j = 0
    while waiting or j < len(js):
        if not waiting:
            t = max(t, js[j].ready_s)
        while j < len(js) and js[j].ready_s <= t:
            job = js[j]
            k = (job.ready_s, job.job_id)
            if policy != "fifo":
                k = (job.deadline_s,) + k
            if policy == "receipt_priority":
                k = (job.packet_class != "receipt",) + k
            heapq.heappush(waiting, (k, j))
            j += 1
        a = js[heapq.heappop(waiting)[1]]
        t += math.ceil(a.wire_bytes * 8 / rate * 1e6) / 1e6
        yield a, t


def run(task):
    out, code, s, l, p, f = task
    path = out / f"{s}-{l}-{p}-{f}.json"
    if path.exists():
        saved = json.loads(path.read_text())
        assert (
            saved["code"] == code
            and len(saved["rows"]) == 24
            and saved["digest"] == digest(saved["rows"])
        )
        return saved["rows"]
    c = json.loads(CFG.read_text())
    base, invalid = jobs(c, s, l, p, f, independent=True)
    rows = []
    for bg, rt in product([1, 2, 3, 6], [2, 4]):
        js = [
            replace(j, deadline_s=j.created_s + 3600 * (rt if j.packet_class == "receipt" else bg))
            for j in base
        ]
        h = digest([j.__dict__ for j in js])
        for policy in c["policies"]:
            row = dict(
                seed=s,
                load=l,
                partition=p,
                invalid=f,
                background_ttl=bg,
                receipt_ttl=rt,
                policy=policy,
                workload=h,
                rng_seed=stream(c,s,l,p,f),
                admission_drops=invalid,
                wire_bytes=sum(j.wire_bytes for j in js),
            )
            stats = {"receipt": [], "background": []}
            for j, end in queue(js, policy, c["bandwidthBps"]):
                stats[j.packet_class].append((end - j.created_s, end <= j.deadline_s))
            for cls, values in stats.items():
                delays, ok = zip(*values)
                med, tail = np.quantile(delays, [0.5, 0.95])
                row.update(
                    {
                        cls + "_" + k: v
                        for k, v in dict(
                            n=len(ok),
                            median=med,
                            p95=tail,
                            on_time=sum(ok) / len(ok),
                            missed=len(ok) - sum(ok),
                            queue_drops=0,
                        ).items()
                    }
                )
            rows.append(row)
    tmp = path.with_suffix(".part")
    tmp.write_text(json.dumps(dict(code=code, digest=digest(rows), rows=rows)))
    tmp.replace(path)
    return rows


def digest(x):
    return hashlib.sha256(json.dumps(x, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


if __name__ == "__main__":
    out = Path(sys.argv[1])
    code = begin(out, "B5", [CFG])
    c = json.loads(CFG.read_text())
    tasks = [
        (out, code, *x)
        for x in product(
            range(1703153000, 1703153030),
            c["loadFactors"],
            c["partitionHours"],
            c["invalidPriorityFractions"],
        )
    ]
    rows = []
    with ProcessPoolExecutor(4) as pool:
        for i, v in enumerate(pool.map(run, tasks)):
            rows += v
            if i % 20 == 0:
                print(i + 1, now(), flush=True)
    d = pd.DataFrame(rows)
    cols = list(d.columns[:6])
    assert len(rows) == 8640 and d.groupby(cols).workload.nunique().eq(1).all()
    assert d.rng_seed.nunique()==360 and d.groupby("rng_seed").size().eq(24).all()
    table(out, "runs.csv", rows)
    stats = []
    rng = np.random.default_rng(1703160001)
    indices = rng.integers(0, 30, (20000, 30))
    fields = [
        k for k in d if k.endswith(("_median", "_p95", "_on_time", "_missed", "_queue_drops"))
    ]
    for metric in fields:
        t = d.pivot(index=cols, columns="policy", values=metric)
        assert len(t) == 2880 and not t.isna().any().any()
        for other in ["edf", "fifo"]:
            v = t.receipt_priority - t[other]
            for key, x in [("all", v), *v.groupby(level=cols[1:])]:
                z = x.groupby(level="seed").mean().to_numpy()
                a, b = np.quantile(z[indices].mean(axis=1), [0.025, 0.975])
                signed = x if metric.endswith("_on_time") else -x
                stats.append(
                    dict(
                        condition=str(key),
                        metric=metric,
                        other=other,
                        delta=z.mean(),
                        lo=a,
                        hi=b,
                        win=int(sum(signed > 0)),
                        tie=int(sum(signed == 0)),
                        loss=int(sum(signed < 0)),
                    )
                )
    table(out, "contrasts.csv", stats)
    finish(out, len(rows), workloads=2880, seed_clusters=30)
