import csv, json, sys
from pathlib import Path
from fractions import Fraction as F
from collections import Counter, defaultdict
from itertools import combinations
import numpy as np
from scripts.exact_faces import sha, git, now
from scripts.h3_round import CFG


def transition(a, b, c, d):
    def sign(x, y):
        return "win" if x > y else "loss" if x < y else "tie"

    return sign(a, b) + "_to_" + sign(c, d)


def interval(values, offset):
    v = np.array(values, float)
    rng = np.random.default_rng(20260928 + offset)
    samples = np.concatenate(
        [v[rng.integers(0, len(v), (2000, len(v)))].mean(axis=1) for _ in range(25)]
    )
    lo, up, hi = np.quantile(samples, [0.025, 0.95, 0.975])
    return dict(mean=v.mean(), low=lo, high=hi, upper95=up)


def main(src, out):
    start = now()
    for line in (src / "SHA256SUMS").read_text().splitlines():
        h, p = line.split()
        if sha(src / p) != h:
            raise ValueError(p)
    data = defaultdict(dict)
    cfg = json.loads(CFG.read_text())
    methods = cfg["methods"]
    metrics = ["minimum", "weightedUtility", "fulfillment", "unused"]
    with (src / "metrics.csv").open() as f:
        for r in csv.DictReader(f):
            key = int(r["condition"]), r["method"], r["state"]
            group = data[int(r["seed"])]
            if key in group or r["feasible"] != "True":
                raise ValueError(key)
            group[key] = {m: F(r[m]) for m in metrics}
    if sorted(data) != list(range(200001, 200641)) or any(len(d) != 108 for d in data.values()):
        raise ValueError("unbalanced")
    ranks = Counter()
    means = []
    for seed, d in data.items():
        for j in range(9):
            for a, b in combinations(methods, 2):
                for metric in metrics[:3]:
                    ranks[
                        a,
                        b,
                        metric,
                        transition(
                            *(d[j, m, s][metric] for s in ("divisible", "integer") for m in (a, b))
                        ),
                    ] += 1
        for s in ("divisible", "integer"):
            target, ref = methods[:2]
            v, w = [sum(d[j, m, s]["weightedUtility"] for j in range(9)) for m in [target, ref]]
            if not w:
                raise ValueError("zero reference utility")
            means.append(
                dict(
                    seed=seed,
                    state=s,
                    loss=float((w - v) / w),
                    **{
                        m: float(
                            sum(
                                d[j, target, s]["minimum"] - d[j, m, s]["minimum"] for j in range(9)
                            )
                            / 9
                        )
                        for m in methods[2:]
                    },
                )
            )
    out.mkdir()

    def write(name, rows):
        with (out / name).open("x", newline="") as f:
            w = csv.DictWriter(f, fieldnames=rows[0])
            w.writeheader()
            w.writerows(rows)

    write("seed_means.csv", means)
    write(
        "transitions.csv",
        [dict(a=a, b=b, metric=k, transition=t, n=n) for (a, b, k, t), n in sorted(ranks.items())],
    )
    rows = [
        dict(state=s, endpoint=k, **interval([r[k] for r in means if r["state"] == s], i))
        for s in ["divisible", "integer"]
        for i, k in enumerate(["loss"] + methods[2:])
    ]
    write("intervals.csv", rows)
    info = json.loads((src / "manifest.json").read_text())
    (out / "manifest.json").write_text(
        json.dumps(
            dict(
                info,
                code=git("rev-parse", "HEAD"),
                start=start,
                end=now(),
                input=sha(src / "metrics.csv"),
            ),
            indent=2,
        )
    )
    (out / "SHA256SUMS").write_bytes(
        "".join(f"{sha(p)}  {p.name}\n" for p in sorted(out.iterdir())).encode()
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
