"""Single-clock benchmark for isolated local signed handoffs. No RPC endpoint."""

import csv, hashlib, json, sys, os, platform, subprocess, time, tarfile
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from py_ecc.bls import G2ProofOfPossession as BLS
from aidmesh.common.canonical import canonical_bytes
from aidmesh.protocol.campaign import SafetyDomain
from aidmesh.protocol.model import (
    Voucher,
    witness_request_for,
    Receipt,
    QuorumCertificate,
    WitnessShare,
    RedemptionPath,
)
from aidmesh.crypto.evm_wire import proof_domain
from aidmesh.crypto.aggregate_certificate import AggregateRoster
from aidmesh.experiments.semantic_e2e_campaign import _Harness


def now():
    return datetime.now(timezone.utc).isoformat()


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def linux(p):
    p = p.resolve().as_posix()
    return "/mnt/" + p[0].lower() + p[2:]


def confirm(intent, receipt, raw, wire, roster, key, expected):
    if (
        raw != expected
        or receipt.release_intent_id != intent.release_intent_id
        or receipt.evidence.request_digest != intent.digest
        or witness_request_for(receipt.voucher, receipt.site_id) != intent
    ):
        raise ValueError("receipt link")
    key.verify(bytes.fromhex(receipt.site_signature), bytes.fromhex(receipt.signing_digest))
    if not roster.verify_native(bytes.fromhex(intent.digest), wire):
        raise ValueError("aggregate")


def quorum_proof(h, obj, provisioned):
    a, b, c, v = (obj[name] for name in ("a", "b", "c", "public"))
    if (len(v) != 17 or any(type(x) is not int for x in v)
            or v != provisioned or v[8:11] != [0, 0, 0]
            or v[11:14] != [h.web3.eth.chain_id, int(h.gateway.address, 16), int(h.settlement.address, 16)]
            or not h.verifier.functions.verifyProof(a, b, c, v).call()):
        raise ValueError("quorum P1")
    return v


def received(h, raw, correlation, provisioned, roster, key):
    packet = json.loads(raw)
    if packet["id"] != correlation or canonical_bytes(packet) != raw:
        raise ValueError("encoding or correlation")
    r = packet["receipt"]
    proof = bytes.fromhex(r["voucher"]["proof"]["$bytes_hex"])
    obj = json.loads(proof)
    v = quorum_proof(h, obj, provisioned)
    if set(obj) != {"a", "b", "c", "public"} or canonical_bytes(obj) != proof:
        raise ValueError("proof encoding")
    domain = SafetyDomain(proof_domain(v).hex(), v[1], 1, roster.roster_hash.hex())
    voucher = Voucher(domain, str(v[2]), str(v[3]), v[4], 1, str(v[7]), str(v[5]), proof)
    intent = witness_request_for(voucher, "site-A")
    shares = {}
    for s in r["evidence"]["shares"]:
        j = int(s["signer_id"])
        if j in shares:
            raise ValueError("duplicate share")
        shares[j] = bytes.fromhex(s["signature"])
    statement = bytes.fromhex(intent.digest)
    wire = bytes.fromhex(packet["aggregate"]["$bytes_hex"])
    if roster.aggregate(statement, shares) != wire:
        raise ValueError("aggregate mismatch")
    qc = QuorumCertificate(
        domain, voucher.nullifier, intent.digest,
        tuple(WitnessShare(str(j),domain,voucher.nullifier,intent.digest,s.hex()) for j,s in shares.items()),
        intent.release_intent_id, intent.receipt_skeleton_hash)
    if type(r["released_at"]) is not int:
        raise ValueError("tick")
    receipt = Receipt(voucher, "site-A", RedemptionPath.QUORUM, qc,
                      r["released_at"], site_signature=r["site_signature"])
    expected = canonical_bytes(dict(id=correlation,receipt=receipt,aggregate=wire))
    confirm(intent, receipt, raw, wire, roster, key, expected)


def trial(h, row, k, q, i, roster, keys, site, binpath, folder, times):
    start = last = time.perf_counter_ns()

    def lap(name):
        nonlocal last
        end = time.perf_counter_ns()
        times[name] = (end - last) / 1e6
        last = end

    p = row["proof"]
    v = list(map(int, row["publicSignals"]))
    a = list(map(int, p["pi_a"][:2]))
    b = [[int(p["pi_b"][j][1]), int(p["pi_b"][j][0])] for j in range(2)]
    c = list(map(int, p["pi_c"][:2]))
    quorum_proof(h,dict(a=a,b=b,c=c,public=v),v)
    lap("P1_ms")
    domain = SafetyDomain(proof_domain(v).hex(), v[1], 1, roster.roster_hash.hex())
    proof = canonical_bytes(dict(a=a, b=b, c=c, public=v))
    voucher = Voucher(domain, str(v[2]), str(v[3]), v[4], 1, str(v[7]), str(v[5]), proof)
    intent = witness_request_for(voucher, "site-A")
    statement = bytes.fromhex(intent.digest)
    lap("intent_ms")
    shares = {j: BLS.Sign(keys[j], roster.message(statement)) for j in range(q)}
    wire = roster.aggregate(statement, shares)
    lap("shares_aggregate_ms")
    if not roster.verify_native(statement, wire):
        raise ValueError("permission")
    lap("verify_ms")
    with (folder / "claim.json").open("xb") as f:
        f.write(canonical_bytes(dict(release=intent.release_intent_id, units=1)))
        f.flush()
        os.fsync(f.fileno())
    lap("actuator_ms")
    qc = QuorumCertificate(
        domain,
        voucher.nullifier,
        intent.digest,
        tuple(
            WitnessShare(str(j), domain, voucher.nullifier, intent.digest, sig.hex())
            for j, sig in shares.items()
        ),
        intent.release_intent_id,
        intent.receipt_skeleton_hash,
    )
    receipt = Receipt(voucher, "site-A", RedemptionPath.QUORUM, qc, i).signed(
        lambda _, d: site.sign(bytes.fromhex(d)).hex()
    )
    expected = canonical_bytes(dict(id=times["id"], receipt=receipt, aggregate=wire))
    path = folder / "sent.json"
    path.write_bytes(expected)
    lap("receipt_ms")
    result = subprocess.run(
        [
            "wsl",
            "--exec",
            "bash",
            linux(Path("testbed/run-signed-evidence.sh")),
            linux(binpath),
            linux(path),
            linux(folder / "bpv7"),
        ],
        capture_output=True,
        timeout=70,
    )
    if result.returncode:
        raise RuntimeError(f"BPv7 status {result.returncode}")
    raw = (folder / "bpv7/received.json").read_bytes()
    lap("bpv7_ms")
    received(h, raw, times["id"], list(map(int, row["publicSignals"])), roster, site.public_key())
    lap("receiver_ms")
    times.update(
        total_ms=(last - start) / 1e6,
        packet_bytes=len(expected),
        proof_with_inputs_bytes=len(proof),
        certificate_bytes=len(wire),
        digest=hashlib.sha256(raw).hexdigest(),
        success=True,
    )


def main(root, out, scratch):
    code = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    archive = root / "tmp/dtn7rs-v0.21.0/dtn7.tar.gz"
    digest = hashlib.sha512(archive.read_bytes()).hexdigest()
    if digest not in Path("scripts/bootstrap-dtn7rs-testbed.ps1").read_text():
        raise ValueError("distribution")
    bp = archive.parent / "dtn7-0.21.0/bin"
    with tarfile.open(archive) as tar:
        for name in ["dtnd", "dtnsend", "dtnrecv"]:
            member = next(m for m in tar if m.name.endswith("/bin/" + name))
            if tar.extractfile(member).read() != (bp / name).read_bytes():
                raise ValueError("binary")
    source = root / "results/comprehensive_revision_20260906/multi/fresh_proofs.json"
    if sha(source) != "c8817a2c486fb0b9a6b44a30dbf87d78a93d413e990c2726db8f099ce5bcb986":
        raise ValueError("source")
    proofs = [r for r in json.loads(source.read_text()) if r["mode"] == 0][:6]
    if len(proofs) != 6 or subprocess.check_output(["git","status","--porcelain","--untracked-files=no"]):
        raise ValueError("require six inputs and a clean worktree")
    out.mkdir()
    scratch.mkdir()
    m = out / "manifest.json"
    meta = dict(
        start=now(),
        code=code,
        prereg=subprocess.check_output(["git","rev-parse","ffea58b"],text=True).strip(),
        profile="quorum, receiver rechecks P1 and reconstructs receipt from canonical packet",
        input=sha(source),
        archive_sha512=digest,
        host="lab-win-01",
        cpu=platform.processor(),
        os=platform.platform(),
        python=platform.python_version(),
        ram_bytes=16873545728,
        setup_ms={},
        transport="3 WSL processes, 3s delayed relay, no app retry",
    )
    m.write_text(json.dumps(meta, indent=2))
    start = time.perf_counter()
    h = _Harness(Path.cwd())
    meta["setup_ms"]["evm"] = (time.perf_counter() - start) * 1000
    rows = []
    for k, q in [(4, 3), (7, 5), (10, 7)]:
        t = time.perf_counter()
        keys = [BLS.KeyGen(os.urandom(32)) for _ in range(k)]
        site = Ed25519PrivateKey.generate()
        roster = AggregateRoster(
            [BLS.SkToPk(x) for x in keys],
            [BLS.PopProve(x) for x in keys],
            threshold=q,
            context=hashlib.sha256(f"B8/{k}/{q}".encode()).digest(),
        )
        meta["setup_ms"][str(k)] = (time.perf_counter() - t) * 1000
        for i, row in enumerate(proofs):
            label = f"trial-{k}-{i}"
            folder = scratch / label
            folder.mkdir()
            times = dict(id=label, k=k, q=q, warmup=i == 0, success=False, utc=now(), error="")
            t = time.perf_counter()
            try:
                trial(h, row, k, q, i, roster, keys, site, bp, folder, times)
            except Exception as e:
                times.update(error=type(e).__name__, elapsed_ms=(time.perf_counter() - t) * 1000)
                print(label, type(e).__name__, str(e)[:110], flush=True)
            rows.append(times)
            (out / (label + ".json")).write_text(json.dumps(times, indent=2))
            print(label, times["success"], now(), flush=True)
            if i == 0 and not times["success"]:
                raise RuntimeError("failed warmup")
    with (out / "trials.csv").open("x", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        w.writeheader()
        w.writerows(rows)
    summary = {}
    for k in [4, 7, 10]:
        v = [r["total_ms"] for r in rows if r["k"] == k and not r["warmup"] and r["success"]]
        summary[k] = dict(
            n=len(v), median_p95_ms=np.quantile(v, [0.5, 0.95]).tolist() if v else None
        )
    m.write_text(json.dumps(dict(meta, end=now(), actual=len(rows), summary=summary), indent=2))
    (out / "SHA256SUMS").write_bytes(
        "".join(f"{sha(p)}  {p.name}\n" for p in sorted(out.iterdir())).encode()
    )


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
