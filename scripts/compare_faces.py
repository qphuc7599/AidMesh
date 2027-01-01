"""Recover published floating support choices on their own sequence of LPs."""

import csv, json, gzip, sys, time
from pathlib import Path
from unittest.mock import patch
from concurrent.futures import ProcessPoolExecutor
from scripts.exact_faces import git, legacy, world, sha, now, lexicographic_full_box
from aidmesh.allocator.verify_face import check


def previous(p, first):
    with patch(
        "aidmesh.allocator.full_box._dual_bottlenecks",
        lambda c, a: legacy(dict(c, active=sorted(a))),
    ):
        return lexicographic_full_box(p, utility_first=first)


def compare(path):
    d = json.loads(gzip.decompress(path.read_bytes()))
    a, b, c = d["key"].split("/")
    p = world(int(a), float(b), float(c))
    rows = []
    for i, q in enumerate(d["proofs"]):
        for cert in q["certificates"]:
            check(cert)
        start = time.perf_counter()
        old = previous(p, bool(i))
        elapsed = time.perf_counter() - start

        def stages(cs):
            return [(r["level"], r["fixed"]) for r in cs if "fixed" in r]

        before = stages(old.certificates)
        after = stages(q["certificates"])
        rows.append(
            dict(
                key=d["key"],
                profile=d["summary"][i]["profile"],
                old=json.dumps(before),
                exact=json.dumps(after),
                changed_stages=before != after,
                changed_levels=sorted(set(x[0] for x in before))
                != sorted(set(x[0] for x in after)),
                changed_vector=json.loads(json.dumps(old.ratios, default=str)) != q["ratios"],
                changed_matrix=json.loads(json.dumps(old.amounts, default=str)) != q["amounts"],
                seconds=elapsed,
            )
        )
    return rows


if __name__ == "__main__":
    src, out = map(Path, sys.argv[1:])
    t = now()
    for line in (src / "SHA256SUMS").read_text().splitlines():
        h, f = line.split()
        if sha(src / f) != h:
            raise ValueError(f)
    with ProcessPoolExecutor(4) as pool:
        rows = [
            r
            for pair in pool.map(compare, sorted((src / "stage_certificates").glob("*.gz")))
            for r in pair
        ]
    if len(rows) != 540:
        raise ValueError("grid")
    out.mkdir()
    with (out / "diff.csv").open("x", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)
    meta = dict(
        json.loads((src / "manifest.json").read_text()),
        code=git("rev-parse", "HEAD"),
        start=t,
        end=now(),
        input=sha(src / "SHA256SUMS"),
        changes={k: sum(r[k] for r in rows) for k in rows[0] if k.startswith("changed")},
    )
    (out / "manifest.json").write_text(json.dumps(meta, indent=2))
    (out / "SHA256SUMS").write_bytes(
        "".join(f"{sha(f)}  {f.name}\n" for f in sorted(out.iterdir())).encode()
    )
    print(meta["changes"])
