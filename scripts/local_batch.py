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


import time, os, socket


def validate(r):
    assert r["credits"] == [100, 50] and r["escrow"] == 0
    assert len(r["stageTransactions"]) == 5 and r["maxGas"] < 2**24
    assert (
        sum(x["gasUsed"] for x in r["stageTransactions"]) + r["finalize"]["gasUsed"]
        == r["totalGas"]
    )
    assert set(r["failedControlGas"]) == {"invalid_value", "incomplete", "finalize_replay"}


if __name__ == "__main__":
    root, out = map(Path, sys.argv[1:])
    source = root / "results/value_admission_atomic100_attackmatrix_final4_20260910"
    run = root / "results/geth_eip7825_atomic100_attackmatrix_final4_20260910"
    verifier = root / "zk/build_v3/AidMeshGroth16Verifier.sol"
    geth = next((root / "external/geth_v1.17.5/bin").glob("*/geth.exe"))
    solc = root / "tools/solc/solc-windows-v0.8.36.exe"
    os.environ["AIDMESH_SOLC"] = str(solc)
    begin(
        out,
        "C3",
        [
            run / "packets.json",
            source / "fresh_proofs.json",
            verifier,
            geth,
            solc,
            run / "summary.json",
        ],
    )
    with socket.socket() as s:
        s.bind(("127.0.0.1", 28697))
    node = subprocess.Popen(
        [
            str(geth),
            "--dev",
            "--dev.gaslimit",
            "60000000",
            "--nodiscover",
            "--maxpeers",
            "0",
            "--ipcdisable",
            "--http",
            "--http.addr",
            "127.0.0.1",
            "--http.port",
            "28697",
            "--http.api",
            "eth,net,web3",
            "--authrpc.port",
            "28698",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        time.sleep(3)
        if node.poll() != None:
            raise ValueError("local dev startup")
        target = out / "measurements.json"
        subprocess.run(
            [
                sys.executable,
                "scripts/packed20.py",
                str(source),
                str(run),
                "http://127.0.0.1:28697",
                str(verifier),
                str(target),
            ],
            check=True,
            timeout=480,
        )
        result = json.loads(target.read_text())
        validate(result)
        old = json.loads((run / "summary.json").read_text())
        finish(
            out,
            100,
            gas_per_item=result["totalGas"] / 100,
            original=old["gasUsed"] / 100,
            change=result["totalGas"] - old["gasUsed"],
        )
    finally:
        if node.poll() == None:
            node.terminate()
        node.wait(timeout=20)
