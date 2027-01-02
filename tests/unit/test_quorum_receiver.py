"""Quorum-mode gate and independent receiver using a synthetic verifier fixture."""
import json
from types import SimpleNamespace

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

from scripts.intent_path import (
    AggregateRoster, BLS, SafetyDomain, proof_domain, Voucher, Receipt,
    QuorumCertificate, RedemptionPath, WitnessShare, canonical_bytes, received,
    witness_request_for, quorum_proof,
)


def test_fallback_and_input_gate():
    for window in ([1, 1, 2], [0, 1, 0], [0, 0, 2]):
        v = [1]*8 + window + [1]*6
        with pytest.raises(ValueError, match="quorum P1"):
            quorum_proof(None, dict(a=[], b=[], c=[], public=v), v)


def test_independent_receiver():
    h = SimpleNamespace(web3=SimpleNamespace(eth=SimpleNamespace(chain_id=1)),
                        gateway=SimpleNamespace(address="0x2"), settlement=SimpleNamespace(address="0x3"),
                        verifier=SimpleNamespace(functions=SimpleNamespace(
                            verifyProof=lambda *args: SimpleNamespace(call=lambda: True))))
    v = [1]*8 + [0,0,0,1,2,3,4,5,6]
    proof = canonical_bytes(dict(a=[],b=[],c=[],public=v))
    keys = [BLS.KeyGen(bytes([j])*32) for j in (1,2)]
    roster = AggregateRoster([BLS.SkToPk(k) for k in keys], [BLS.PopProve(k) for k in keys],
                             threshold=2,context=bytes(32))
    domain = SafetyDomain(proof_domain(v).hex(), 1, 1, roster.roster_hash.hex())
    voucher = Voucher(domain,"1","1",1,1,"1","1",proof)
    intent = witness_request_for(voucher,"site-A")
    digest = bytes.fromhex(intent.digest)
    shares = {j:BLS.Sign(k,roster.message(digest)) for j,k in enumerate(keys)}
    wire = roster.aggregate(digest,shares)
    qc = QuorumCertificate(domain,"1",intent.digest,
        tuple(WitnessShare(str(j),domain,"1",intent.digest,s.hex()) for j,s in shares.items()),
        intent.release_intent_id,intent.receipt_skeleton_hash)
    key = Ed25519PrivateKey.generate()
    receipt = Receipt(voucher,"site-A",RedemptionPath.QUORUM,qc,1).signed(
        lambda _,d:key.sign(bytes.fromhex(d)).hex())
    raw = canonical_bytes(dict(id="t1",receipt=receipt,aggregate=wire))
    def check(packet):
        received(h,packet,"t1",v,roster,key.public_key())
    check(raw)
    with pytest.raises(ValueError):
        check(raw + b" ")
    for change in ("repeat", "short", "id", "value", "epoch", "link"):
        packet = json.loads(raw)
        r = packet["receipt"]
        ss = r["evidence"]["shares"]
        if change == "repeat":
            ss[1] = ss[0]
        if change == "short":
            ss.pop()
        if change == "id":
            packet["id"] = "t2"
        if change == "value":
            r["voucher"]["value"] = 2
        if change == "epoch":
            r["voucher"]["domain"]["epoch"] = 2
        if change == "link":
            r["release_intent_id"] = "unbound"
        with pytest.raises(ValueError):
            check(canonical_bytes(packet))
