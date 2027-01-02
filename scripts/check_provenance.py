"""Audit published aggregates and the retrospective replay results without private inputs."""

from pathlib import Path
import csv, hashlib, json, sys
from collections import Counter

OUT = Path("results/A6_20270102_replay")
DOC = Path("docs/provenance_202701.csv")
BASE = "7e6f824ca113dfbf9374df82de535e9c7c2eda48"


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def read(p):
    with p.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def mapping():
    rows = []

    def row(label, n, description, source="", tool="manual", panels="all"):
        p = Path("results") / source if source else None
        rows.append(
            dict(
                label=label,
                number=n,
                panels=panels,
                metric_selection_and_unit=description,
                source=str(p.as_posix()) if p else "manual",
                sha256=digest(p) if p else "NA",
                analysis=tool,
                command="python scripts/check_provenance.py" if p else "manual",
                experiment_commit="unknown" if p else "NA",
                publication=BASE if p else "NA",
                status="provisional",
            )
        )

    row("fig:overview", 1, "architecture")
    for i, k in enumerate(
        "sota trust recovery-map complexity signals evidence hypotheses sim-parameters policies units".split(),
        1,
    ):
        row("tab:" + k, i, "author synthesis: " + k)
    for profile in ("replay", "holdout"):
        row(
            "fig:h1-envelope",
            2,
            profile + "; registered paired completion differences and limits by scenario",
            "postreview_original_registry_20260910/"
            + profile
            + "_analysis/confirmatory_registered_contrasts.csv",
            "scripts/run-compressed-confirmatory-registry-20260910.py",
            profile,
        )
    row(
        "tab:wang-seentag",
        11,
        "paired completion and physical duplicate exposure by interval and scenario",
        "t13_wang_seen_tag_matched_20260929/analysis/confirmatory_registered_contrasts.csv",
        "configs/postreview_20260929/t13_wang_seen_tag_matched_physical_v2.yaml",
    )
    row(
        "tab:frontier-holdout",
        12,
        "holdout mean_difference ci_low ci_high holm_adjusted_p_value by quorum_family; settled",
        "postreview_original_registry_20260910/holdout_frontier/frontier_hypervolume_contrasts.csv",
        "aidmesh/analysis/frontier.py",
    )
    row(
        "fig:external-validity",
        3,
        "three trace families; paired coverage by comparator over overlay seeds",
        "external_validity_three_family_20260928/fixed_analysis.json",
        "aidmesh.experiments.independent_trace_campaign",
    )
    row(
        "fig:receipt-priority",
        4,
        "median receipt delay vs FIFO by load, partition and invalid fraction",
        "matched_receipt_controller_20260910/summary.json",
        "scripts/run-matched-receipt-controller-20260910.py",
    )
    for name in ("summary", "original_contract_analysis"):
        row(
            "fig:allocation-evidence",
            5,
            "640 paired seed means, utility loss and upper limit",
            "h3_fixed_replication_20260928/" + name + ".json",
            "scripts/run-h3-fixed-replication-20260928.py"
            if name == "summary"
            else "scripts/analyze-h3-original-contract-20260928.py",
            name,
        )
    row(
        "tab:crash-matrix",
        13,
        "outcomes per boundary; 30 local process failures each",
        "release_crash_matrix_20260926_py312/summary.json",
        "scripts/run-release-crash-matrix-20260926.py",
    )
    for name in ("summary", "aggregate_pipeline_benchmark"):
        row(
            "fig:proof-settlement",
            6,
            "batch of 100: gas and credits"
            if name == "summary"
            else "committee timing; 100 trials per profile",
            "geth_eip7825_atomic100_attackmatrix_final4_20260910/" + name + ".json",
            "scripts/run-integrated-recovery-batch.py"
            if name == "summary"
            else "scripts/benchmark-final-aggregate-pipeline-20260910.py",
            "c" if name == "summary" else "a,b",
        )
    row(
        "tab:settlement-ablation",
        14,
        "paired reconciliation on same 100 receipts",
        "no_ledger_reconciliation_ablation_20260910_v1/comparison.json",
        "scripts/run-no-ledger-reconciliation-ablation-20260910.py",
    )
    row("tab:policy", 15, "deployment assumptions")
    row("tab:threats", 16, "scope analysis")
    return rows


def write(p, rows):
    with p.open("x", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)


def check(build=False):
    if not __debug__:
        raise ValueError("enable checks")
    for line in (OUT / "SHA256SUMS").read_text().splitlines():
        h, name = line.split()
        assert digest(OUT / name) == h
    c = read(OUT / "cells.csv")
    assert len(c) == len({(r["scenario_id"], r["method"], r["seed"]) for r in c}) == 2650
    assert all(r["release_match"] == r["replay_current"] == r["both_reverse"] == "1" for r in c)
    assert sum(bool(r["changes"]) for r in c) == 2500
    assert not any("completion_rate" in r["changes"] for r in c)
    ctrl = read(OUT / "controller.csv")
    assert len(ctrl) == 360 and all(r["beats_FIFO"] == r["ties_EDF"] == "True" for r in ctrl)
    counts = []
    for key in ("method", "scenario_id"):
        for k in sorted({r[key] for r in c}):
            cells = [r for r in c if r[key] == k]
            counts.append(
                dict(
                    group=key,
                    name=k,
                    cells=len(cells),
                    changed=sum(bool(r["changes"]) for r in cells),
                    fields=json.dumps(
                        Counter(f for r in cells for f in r["changes"].split("|") if f),
                        sort_keys=True,
                    ),
                )
            )
    if build:
        write(DOC, mapping())
        write(OUT / "breakdown.csv", counts)
    for p, rows in [(DOC, mapping()), (OUT / "breakdown.csv", counts)]:
        assert read(p) == [{k: str(v) for k, v in r.items()} for r in rows]
    print("22 provisional labels; 2650 release/terminal maps and 360 matched workloads verified")


if __name__ == "__main__":
    check("--build" in sys.argv)
