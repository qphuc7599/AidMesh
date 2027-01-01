from dataclasses import replace
import pytest
from aidmesh.protocol.campaign import SafetyDomain
from aidmesh.protocol.model import (
    Voucher,
    witness_request_for,
    QuorumCertificate,
    Receipt,
    RedemptionPath,
)
from scripts.intent_path import confirm


def test_reject_substitution_before_verification():
    domain = SafetyDomain("c", 1, 1, "roster")
    v = Voucher(domain, "z", "food", 3, 1, "n", "c", b"synthetic")
    intent = witness_request_for(v, "s")
    qc = QuorumCertificate(
        domain, "n", intent.digest, (), intent.release_intent_id, intent.receipt_skeleton_hash
    )
    r = Receipt(v, "s", RedemptionPath.QUORUM, qc, 2)
    for other in (
        replace(intent, value=4),
        replace(intent, domain=replace(domain, epoch=2)),
        replace(intent, site_id="s2"),
        replace(intent, release_intent_id="another"),
    ):
        with pytest.raises(ValueError, match="receipt link"):
            confirm(other, r, b"raw", None, None, None, b"raw")
    with pytest.raises(ValueError, match="receipt link"):
        confirm(intent, r, b"mutated", None, None, None, b"raw")
