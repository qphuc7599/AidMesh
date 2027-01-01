import csv, sys, hashlib, platform, json, subprocess
from pathlib import Path
from datetime import datetime, timezone
from dataclasses import replace
from aidmesh.protocol.site import Site, SiteInventory, RiskRightsLedger, ValidationError
from aidmesh.protocol.campaign import SafetyDomain, CampaignHeader, CommitteeConfig
from aidmesh.protocol.model import Voucher


def run(tick, skew, case):
    domain = SafetyDomain("fixture", 1, 1, "C")
    h = CampaignHeader(
        domain=domain,
        risk_cell="z1",
        committee=CommitteeConfig("C", ("a", "b", "c", "d"), 3, 1),
        authorized_sites=("s",),
        fallback_categories=("food",),
        initial_risk_rights=(("s", 4),),
        start_tick=10,
        end_tick=20,
        verifier_id="test",
        policy_hash="policy",
    )
    v = Voucher(domain, "z1", "food", 1, 1, "n", "commit", b"proof")
    if case == "risk":
        v = replace(v, risk_cell="foreign")
    if case == "epoch":
        v = replace(v, domain=replace(domain, epoch=2))
    if case == "domain":
        v = replace(v, domain=replace(domain, campaign_id="foreign"))
    ledger = RiskRightsLedger(domain, h.risk_rights)
    stock = SiteInventory({"food": 2})
    before = stock.snapshot()
    stage = "init"
    try:
        site = Site(
            "s",
            h,
            stock,
            lambda *_: True,
            lambda *_: "test",
            risk_ledger=ledger,
            clock_skew=skew,
            trusted_header_hash=h.header_hash if case != "pin" else "other",
        )
        if case == "policy":
            site.header = replace(h, policy_hash="different")
        stage = "request"
        site.make_witness_request(v, tick=15 if case == "late" else tick)
        stage = "handoff"
        site.redeem_fallback(
            v,
            fallback_window=1,
            link_tag="tag",
            fallback_proof=b"proof",
            tick=tick,
            verify_fallback_proof=lambda *_: True,
        )
        stage = "accepted"
    except ValidationError:
        pass
    accepted = stage == "accepted"
    expected = case == "valid" and skew >= 0 and 10 - skew <= tick <= 20 + skew
    assert (
        accepted == expected
        and ledger.balance("s") == 4 - int(accepted)
        and (before != stock.snapshot()) == accepted
    )
    return dict(
        case=case, tick=tick, skew=skew, stage=stage, accepted=accepted, balance=ledger.balance("s")
    )


def grid():
    return (
        [run(t, s, "valid") for s in [0, 2] for t in (7, 8, 9, 10, 15, 20, 21, 22, 23)]
        + [run(15, 0, k) for k in ("epoch", "domain", "risk", "policy", "pin")]
        + [run(21, 0, "late"), run(15, -1, "valid")]
    )


if __name__ == "__main__":
    out = Path(sys.argv[1])
    start = datetime.now(timezone.utc).isoformat()
    rows = grid()
    out.mkdir()
    with (out / "cases.csv").open("x", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)
    (out / "manifest.json").write_text(
        json.dumps(
            dict(
                start=start,
                end=datetime.now(timezone.utc).isoformat(),
                actual=len(rows),
                code=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
                prereg="5254b6a",
                seed=None,
                host="lab-win-01",
                cpu=platform.processor(),
                ram_bytes=16873545728,
                python=platform.python_version(),
                os=platform.platform(),
            ),
            indent=2,
        )
    )
    (out / "SHA256SUMS").write_bytes(
        "".join(
            f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n"
            for f in sorted(out.iterdir())
        ).encode()
    )
