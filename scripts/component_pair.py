"""Run from the C4 worktree. Never redistribute the upstream build or its keys."""

import time, subprocess, shutil, sys, json, os, hashlib, platform, statistics
from pathlib import Path
from datetime import datetime, timezone
import psutil, numpy as np
from py_ecc.bls import G2ProofOfPossession as BLS
from aidmesh.crypto.aggregate_certificate import AggregateRoster
from aidmesh.protocol.model import Voucher, witness_request_for
from aidmesh.protocol.campaign import SafetyDomain
from aidmesh.common.canonical import canonical_bytes
from aidmesh.crypto.evm_wire import proof_domain


def now():
    return datetime.now(timezone.utc).isoformat()


def git(w, *a):
    return subprocess.check_output(["git", "-C", str(w), *a], text=True).strip()


def bench(args, cwd, log):
    t = time.monotonic()
    with log.open("xb") as f:
        p = subprocess.Popen(args, cwd=cwd, stdout=f, stderr=f)
        peak = 0
        proc = psutil.Process(p.pid)
        proc.cpu_affinity([0])
        while p.poll() is None:
            try:
                peak = max(peak, proc.memory_info().rss)
            except psutil.NoSuchProcess:
                pass
            if time.monotonic() - t > 1200:
                p.kill()
                p.wait()
                raise TimeoutError()
            time.sleep(0.05)
    if p.returncode:
        raise ValueError(log.name)
    return dict(seconds=time.monotonic() - t, sampled_rss_bytes=peak)


def main(root, repo, go, tmp, out):
    head = git(repo, "rev-parse", "HEAD")
    if head != "49e7a56b116ba23ac7d841e4c5a242d6202d6b0a" or git(
        repo, "status", "--porcelain", "--untracked-files=no"
    ):
        raise ValueError("source drift")
    os.environ.update(GOMAXPROCS="1", OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1")
    tmp.mkdir()
    out.mkdir()
    meta = dict(
        code=git(".", "rev-parse", "HEAD"),
        source=head,
        prereg=git(".", "rev-parse", "872ba36"),
        amendment=git(".", "rev-parse", "de5e299"),
        timer="QueryPerformanceCounter / Node performance.now",
        start=now(),
        cpu=platform.processor(),
        host="lab-win-01",
        ram_bytes=16873545728,
        os=platform.platform(),
        python=platform.python_version(),
        go=subprocess.check_output([go, "version"], text=True).strip(),
        node=subprocess.check_output(["node", "--version"], text=True).strip(),
    )
    m = out / "manifest.json"
    m.write_text(json.dumps(meta, indent=2))
    build = tmp / "local"
    shutil.copytree(
        repo / "paxpay-go-no-regulation", build, ignore=shutil.ignore_patterns("*.exe", "_run")
    )
    v = build / "validator.go"
    v.write_text(
        v.read_text()
        .replace('net.Listen("tcp", "")', 'net.Listen("tcp", "127.0.0.1:0")')
        .replace('"[::]:"+port', '"127.0.0.1:"+port')
    )
    f = build / "paxpay_benchmark.go"
    src = (
        f.read_text()
        .split('log.Info().Msg("benchmark verification")')[0]
        .replace('"math"', '"fmt"\n"syscall"\n"unsafe"')
        .replace(
            "func BenchmarkPrimitives() {", "func BenchmarkPrimitives() {\n setupStart:=time.Now()"
        )
    )
    f.write_text(
        src
        + """
    pub,err:=witness_.Public()
    if err!=nil {panic(err)}
    if err=groth16.Verify(proof,zk_vk,pub);err!=nil {panic(err)}
    fmt.Printf("SETUP %d\\n",time.Since(setupStart).Nanoseconds())
    kernel:=syscall.NewLazyDLL("kernel32.dll")
    freq:=kernel.NewProc("QueryPerformanceFrequency")
    counter:=kernel.NewProc("QueryPerformanceCounter")
    var hz int64
    if ok,_,_:=freq.Call(uintptr(unsafe.Pointer(&hz)));ok==0 || hz<=0 {panic("frequency")}
    tick:=func() int64 {
        var current int64
        if ok,_,_:=counter.Call(uintptr(unsafe.Pointer(&current)));ok==0 {panic("clock")}
        return current
    }
    ns:=func(t int64) int64 {return int64(float64(t)*1e9/float64(hz))}
    for i:=0;i<10;i++ {
        start:=tick()
        proof,err=groth16.Prove(ccs,zk_pk,witness)
        if err!=nil {panic(err)}
        mid:=tick()
        if err=groth16.Verify(proof,zk_vk,pub);err!=nil {panic(err)}
        elapsed:=tick()-mid
        buf:=new(bytes.Buffer)
        if _,err=proof.WriteTo(buf);err!=nil {panic(err)}
        fmt.Printf("ROW %d %d %d %d\\n", i,ns(mid-start),ns(elapsed),buf.Len())
    }
}
"""
    )
    subprocess.run([go, "build", "-o", "local.exe", "."], cwd=build, check=True)
    log = tmp / "pax.log"
    meta["pax_process"] = bench([build / "local.exe", "benchmark"], build, log)
    lines = log.read_text(errors="replace").splitlines()
    meta["pax_setup_with_warmup_ms"] = (
        int(next(l for l in lines if l.startswith("SETUP ")).split()[1]) / 1e6
    )
    rows = [
        dict(
            system="PaxPay",
            trial=int(i),
            generate_ms=int(g) / 1e6,
            verify_ms=int(v) / 1e6,
            proof_bytes=int(b),
        )
        for _, i, g, v, b in (l.split() for l in lines if l.startswith("ROW "))
    ]
    meta["p1_process"] = bench(
        ["node", "scripts/p1_component.mjs", root, tmp / "p1.json"], Path.cwd(), tmp / "p1.log"
    )
    p1 = json.loads((tmp / "p1.json").read_text())
    meta["p1_setup_ms"] = p1["setup"]
    psutil.Process().cpu_affinity([0])
    start = time.perf_counter()
    keys = [BLS.KeyGen(os.urandom(32)) for _ in range(4)]
    roster = AggregateRoster(
        [BLS.SkToPk(k) for k in keys],
        [BLS.PopProve(k) for k in keys],
        threshold=3,
        context=hashlib.sha256(b"C4").digest(),
    )
    meta["roster_setup_ms"] = (time.perf_counter() - start) * 1000
    for r in p1["rows"]:
        pub = list(map(int, r["publicSignals"]))
        domain = SafetyDomain(proof_domain(pub).hex(), pub[1], 1, roster.roster_hash.hex())
        voucher = Voucher(
            domain,
            str(pub[2]),
            "food",
            pub[4],
            1,
            str(pub[7]),
            str(pub[5]),
            canonical_bytes([r["proof"], pub]),
        )
        statement = bytes.fromhex(witness_request_for(voucher, "site-A").digest)
        start = time.perf_counter()
        cert = roster.aggregate(
            statement, {i: BLS.Sign(keys[i], roster.message(statement)) for i in range(3)}
        )
        mid = time.perf_counter()
        if not roster.verify_native(statement, cert):
            raise ValueError("certificate")
        end = time.perf_counter()
        if r["i"]:
            rows.append(
                dict(
                    system="P1",
                    trial=r["i"] - 1,
                    generate_ms=r["generate_ms"],
                    verify_ms=r["verify_ms"],
                    proof_bytes=r["proof_bytes"],
                    aggregate_ms=(mid - start) * 1000,
                    aggregate_verify_ms=(end - mid) * 1000,
                    certificate_bytes=len(cert),
                )
            )
    assert len(rows) == 20
    meta.update(
        end=now(),
        actual=len(rows),
        summary={
            k: {
                f: np.quantile([r[f] for r in rows if r["system"] == k], [0.5, 0.95]).tolist()
                for f in ["generate_ms", "verify_ms", "proof_bytes"]
            }
            for k in ["P1", "PaxPay"]
        },
    )
    (out / "trials.json").write_text(json.dumps(rows, indent=2))
    m.write_text(json.dumps(meta, indent=2))
    (out / "SHA256SUMS").write_bytes(
        "".join(
            f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n"
            for f in sorted(out.iterdir())
        ).encode()
    )
    print(meta["summary"])


if __name__ == "__main__":
    main(*[Path(p).resolve() for p in sys.argv[1:]])
