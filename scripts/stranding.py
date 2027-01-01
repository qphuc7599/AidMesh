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


from aidmesh.protocol.durable_transfer import DurableTransferSite
from aidmesh.protocol.terminal_recovery import DurableTerminalReplica
from tempfile import TemporaryDirectory
from contextlib import ExitStack
import random, pandas as pd
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def transfer(seed, a):
    rng = random.Random(seed)
    qty = rng.randint(1, 3)
    path = rng.random()
    chances = [[rng.random() for i in range(4)] for view in range(2)]
    lost = rng.random() < 0.1
    members = tuple(f"w{i}" for i in range(4))
    keys = {m: Ed25519PrivateKey.generate() for m in (*members, "s", "d")}

    def sign(m, d):
        return keys[m].sign(bytes.fromhex(d)).hex()

    def verify(m, d, s):
        keys[m].public_key().verify(bytes.fromhex(s), bytes.fromhex(d))
        return True

    tid = f"{seed}-{a}"
    with TemporaryDirectory() as folder, ExitStack() as stack:

        def keep(x):
            stack.callback(x.close)
            return x

        s, d = [
            keep(
                DurableTransferSite(
                    Path(folder) / (m + ".db"),
                    site=m,
                    domain="synthetic",
                    epoch=1,
                    initial=10 if m == "s" else 0,
                    sites=("s", "d"),
                    witnesses=members,
                    faults=1,
                    sign=sign,
                    verify=verify,
                )
            )
            for m in ["s", "d"]
        ]
        payload = s.begin(tid, "d", qty)
        assert s.balance() + d.balance() + qty == 10
        events = [(0, "locked", qty)]

        def end(reason, t=10):
            locked = qty if reason not in ("accept", "reclaim") else 0
            assert s.balance() + d.balance() + locked == 10
            events.append((t, reason, locked))
            return dict(
                id=tid,
                seed=seed,
                availability=a,
                amount=qty,
                source=s.balance(),
                destination=d.balance(),
                locked=locked,
                terminal=reason,
                duration=t,
                events=json.dumps(events),
            )

        if path < 0.05:
            return end("unsent")
        events.append((1, "send"))
        if path < 0.15:
            return end("no_contact")
        if path < 0.25:
            return end("dropped")
        events.append((2, "delivered"))
        rules = d.recovery_rules(payload)
        replicas = [
            keep(DurableTerminalReplica(Path(folder) / (m + ".db"), rules, m, sign))
            for m in members
        ]
        for view, draws in enumerate(chances):
            live = [r for r, v in zip(replicas, draws) if v < a]
            t = 3 + 3 * view
            events.append((t, "reachable", len(live)))
            reports = None
            if view:
                reports = [r.change_view(view) for r in live]
                events.append((t, "view-change", len(reports)))
                if len(live) < 3:
                    return end("no_quorum")
                if replicas[1] not in live:
                    return end("leader_offline")
            if len(live) < 3 or replicas[view] not in live:
                continue
            decision = "accept" if not view else "reclaim"
            proposal = replicas[view].propose(view, decision, reports)
            prepared = [r.prepare(proposal) for r in live]
            commits = [r.commit(prepared) for r in live]
            rules.certificate(commits, "commit")
            events.extend([(t, "prepare", len(prepared)), (t + 1, "decision", decision)])
            if lost:
                return end("decision_lost")
            s.finalize(payload, commits)
            assert s.balance() + d.balance() + (qty if decision == "accept" else 0) == 10
            d.finalize(payload, commits)
            return end(decision, t + 2)
        raise AssertionError()


if __name__ == "__main__":
    root, out = map(Path, sys.argv[1:])
    src = root / "results/external_validity_three_family_20260928/bow_primary_runs.csv"
    assert sha(src) == "f4b7112de46814445d20c88d3308488af29f2f63661b6c2c0b190243ac49de93"
    begin(out, "B6", [src])
    d = pd.read_csv(src)
    d[d.policy == "adatransfer"].groupby("family")[
        ["transfers_started", "transfers_stranded", "transfers_locked_final"]
    ].sum().to_csv(out / "historical.csv")
    rows = [transfer(s, a) for s in range(1703141000, 1703141030) for a in (0.6, 0.7)]
    table(out, "transfers.csv", rows)
    data = pd.DataFrame(rows)
    data.groupby(["availability", "terminal"]).agg(
        n=("id", "count"),
        amount=("amount", "sum"),
        locked=("locked", "sum"),
        duration=("duration", "mean"),
    ).to_csv(out / "summary.csv")
    finish(out, len(rows), seeds=30)
