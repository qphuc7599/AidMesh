from pathlib import Path
import json, sys, tempfile, os, sqlite3, hashlib, subprocess, platform
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from aidmesh.protocol.release import (
    SQLiteReleaseStore,
    ReleaseStatus,
    ReleaseRecord,
    ReleaseSlotKey,
)
from aidmesh.protocol.epoch_guard import EpochGuard, audit_prefix_exposure


def exercise(root):
    path = root / "guard.db"
    key = os.urandom(32)
    e = "fixture-E"
    store = SQLiteReleaseStore(root / "slots.db")
    old = ReleaseRecord(
        "r1", "domain", 1, "n1", "site", "auth", "skeleton", "reserve", ReleaseStatus.AUTHORIZED
    )
    store.authorize(old)
    store.persist_intent(old.slot_key)
    store.mark_ambiguous(old.slot_key)
    store.close_store()
    store = SQLiteReleaseStore(root / "slots.db")
    record = store.read(old.slot_key)
    store.close_store()
    g = EpochGuard(path, key)
    g.create(4)
    g.remember(e, record, 3)
    g = EpochGuard(path, key)
    new = ReleaseSlotKey("domain2", 2, "n2", "site")
    token = g.binding(e, old.slot_key, new, 3)
    attempts = []

    def rejected(name, f):
        try:
            f()
        except (sqlite3.Error, ValueError, InterruptedError):
            attempts.append(name)
            return
        raise AssertionError(name)

    def stop():
        raise InterruptedError()

    rejected("before commit", lambda: g.claim(e, old.slot_key, new, 3, token, before_commit=stop))
    rejected("wrong link", lambda: g.claim("wrong", old.slot_key, new, 3, token))
    assert audit_prefix_exposure(g.export())[-1]["charged"] == 0

    def spend(_):
        try:
            return EpochGuard(path, key).claim(e, old.slot_key, new, 3, token)
        except ValueError:
            return None

    with ThreadPoolExecutor(2) as pool:
        claims = list(pool.map(spend, range(2)))
    assert claims.count(None) == 1
    g = EpochGuard(path, key)
    rejected("retry after restart", lambda: g.claim(e, old.slot_key, new, 3, token))
    third = ReleaseSlotKey("domain3", 3, "n3", "site")
    rejected("budget", lambda: g.claim(e, new, third, 3, g.binding(e, new, third, 3)))
    g.observed(next(filter(bool, claims)))
    g.observed("r1")
    events = g.export()
    prefix = audit_prefix_exposure(events)
    for r in prefix:
        r["remaining"] = r["issued_cap"] - r["charged"]
    assert prefix[-1]["physical_duplicate_value"] == 3 and prefix[-1]["remaining"] == 1
    rejected("wrong journal key", lambda: EpochGuard(path, os.urandom(32)).export())
    broken = root / "partial.db"
    broken.write_bytes(path.read_bytes()[:128])
    rejected("truncated journal", lambda: EpochGuard(broken, key).export())
    rejected("missing journal", lambda: EpochGuard(root / "absent", key).export())
    return dict(events=events, prefix=prefix, blocked=attempts, successful_workers=1)


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.mkdir()
    start = datetime.now(timezone.utc).isoformat()
    with tempfile.TemporaryDirectory() as d:
        result = exercise(Path(d))
    p = out / "ledger.json"
    p.write_text(json.dumps(result, indent=2))
    m = out / "manifest.json"
    m.write_text(
        json.dumps(
            dict(
                code=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
                prereg="6e48ab2",
                host="lab-win-01",
                cpu=platform.processor(),
                ram_bytes=16873545728,
                os=platform.platform(),
                python=platform.python_version(),
                sqlite=sqlite3.sqlite_version,
                start=start,
                end=datetime.now(timezone.utc).isoformat(),
                actual=1,
                seed=None,
            ),
            indent=2,
        )
    )
    (out / "SHA256SUMS").write_bytes(
        "".join(
            f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n" for f in [p, m]
        ).encode()
    )
