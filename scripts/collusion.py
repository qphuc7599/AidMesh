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


from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.exceptions import InvalidSignature
from aidmesh.common.canonical import canonical_bytes, stable_hash
import random, statistics

MODES = (
    "clean",
    "false_count",
    "omission",
    "duplicate",
    "reorder",
    "stale",
    "noise",
    "offline",
    "collusion",
)


def record(key, body):
    return dict(body=body, signature=key.sign(canonical_bytes(body)).hex())


def valid(key, row):
    try:
        key.verify(bytes.fromhex(row["signature"]), canonical_bytes(row["body"]))
    except (ValueError, InvalidSignature):
        return False
    return True


def examine(log, cp, sensor, site, anchor, observer, prior, count, session):
    h = prior
    total = 0
    names = set()
    for i, r in enumerate(log, 1):
        b = r["body"]
        if (
            not valid(site, r)
            or b["seq"] != i
            or b["session"] != session
            or b["event"] in names
            or b["prev"] != h
            or type(b["amount"]) != int
            or b["amount"] <= 0
        ):
            return "integrity"
        names.add(b["event"])
        h = stable_hash(r)
        total += b["amount"]
    if (
        not valid(anchor, cp)
        or cp["body"] != dict(session=session, count=count, head=h)
        or len(log) != count
    ):
        return "checkpoint"
    if sensor is None:
        return "unavailable"
    if (
        not valid(observer, sensor)
        or sensor["body"]["count"] != count
        or sensor["body"]["session"] != session
    ):
        return "sensor_auth"
    return "inventory" if abs(sensor["body"]["dispensed"] - total) > 1 else "ok"


def fixture(seed, mode):
    rng = random.Random(seed)
    keys = [Ed25519PrivateKey.generate() for _ in range(3)]
    site, anchor, sensor = keys
    public = [x.public_key() for x in keys]
    session = str(seed)
    initial = stable_hash(["genesis", session])
    h = initial
    rows = []
    actual = 0
    reason = "ok"
    first = None
    size = 0
    last = None
    for i in range(1, 21):
        amount = rng.randint(1, 4)
        actual += amount
        reported = amount + (3 if i == 7 and mode in ("false_count", "offline", "collusion") else 0)
        r = record(site, dict(seq=i, event=f"event-{i}", amount=reported, prev=h, session=session))
        rows.append(r)
        size += len(canonical_bytes(r))
        h = stable_hash(r)
        if i % 5:
            continue
        cp = record(anchor, dict(session=session, count=i, head=h))
        submitted = rows.copy()
        if i >= 10:
            if mode == "omission":
                submitted.pop(6)
            if mode == "duplicate":
                submitted.insert(6, rows[6])
            if mode == "reorder":
                submitted[6], submitted[7] = submitted[7], submitted[6]
        seen = actual
        if i >= 10 and mode == "collusion":
            seen += 3
        if i >= 10 and mode == "noise":
            seen += rng.choice([-2, -1, 0, 1, 2])
        reading = (
            record(sensor, dict(session=session, count=i, dispensed=seen))
            if i < 10 or mode != "offline"
            else None
        )
        check = examine(
            submitted,
            last if i >= 10 and mode == "stale" else cp,
            reading,
            *public,
            initial,
            i,
            session,
        )
        last = cp
        size += len(canonical_bytes(cp)) + len(canonical_bytes(reading))
        if first is None and check != "ok":
            first = i
            reason = check
    fault = mode not in ("clean", "noise")
    flagged = reason not in ("ok", "unavailable")
    return dict(
        seed=seed,
        mode=mode,
        reason=reason,
        detected=int(flagged and fault),
        false_alarm=int(flagged and not fault),
        unavailable=int(reason == "unavailable"),
        lag_ticks=first - 7 if flagged and fault else None,
        serialized_bytes=size,
    )


if __name__ == "__main__":
    out = Path(sys.argv[1])
    begin(out, "C8")
    rows = [fixture(s, m) for s in range(1703251000, 1703251030) for m in MODES]
    table(out, "fixtures.csv", rows)
    stats = []
    for m in MODES:
        v = [r for r in rows if r["mode"] == m]
        delays = [r["lag_ticks"] for r in v if r["lag_ticks"] != None]
        stats.append(
            dict(
                mode=m,
                n=len(v),
                detection=sum(r["detected"] for r in v),
                false_alarm=sum(r["false_alarm"] for r in v),
                unknown=sum(r["unavailable"] for r in v),
                median_delay=statistics.median(delays) if delays else None,
                mean_bytes=statistics.mean(r["serialized_bytes"] for r in v),
            )
        )
    table(out, "summary.csv", stats)
    finish(out, len(rows), seeds=30, observations="simulated")
