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


from aidmesh.experiments.matched_trace import (
    world,
    Matched,
    evaluate,
    M,
    Bundle,
    bow,
    digest,
    HOUR_US,
    SharedTemporalContactSimulator,
)
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
import pandas as pd


def mask(tag, bits):
    result = 0
    for i in range(4):
        result |= 1 << (
            int.from_bytes(hashlib.sha256(bytes([i]) + tag.encode()).digest()[:8], "big") % bits
        )
    return result


def merge(current, scope, payload, now, expiry):
    if scope != payload["scope"] or now > expiry:
        raise ValueError("stale or incompatible")
    b = int(payload["filter"], 16)
    if b < 0 or b.bit_length() > int(scope.split(":")[-1]):
        raise ValueError("size")
    return current | b


class Filter(Matched):
    def __init__(self, bits, *args):
        super().__init__("seen_1h", *args)
        self.bits = bits
        self.scope = f"{self.config.experiment_id}:k4:{bits}"
        self.filters = defaultdict(int)
        self.shadow = defaultdict(set)
        self.snap = {}
        self.negative = self.fp = self.false_block = self.miss = 0
        self.observed = set()

    def on_delivery(self, record, bundle, snapshot):
        site = bundle.destination
        t = record.delivered_us
        if bundle.message_class == M.RECEIPT:
            return super().on_delivery(record, bundle, snapshot)
        assert t >= self.last_time
        self.last_time = t
        if bundle.message_class == M.REQUEST:
            rid = bundle.bundle_id
            req = self.requests[rid]
            self.states[rid] = bow._RequestState(req, t, digest(req))
            tag = req.nullifier
            q = mask(tag, self.bits)
            hit = self.filters[site] & q == q
            # Audit ground truth does not enter the authorization decision.
            neg = tag not in self.shadow[site]
            self.negative += int(neg)
            self.fp += int(hit and neg)
            self.false_block += int(
                hit and neg and tag not in self.observed and t <= bundle.expires_us
            )
            if hit:
                return ()
            receipts = self._accept(rid, t, "bloom")
            if receipts:
                self.filters[site] |= q
                self.shadow[site].add(tag)
                self.miss += int(tag in self.observed)
                self.observed.add(tag)
            return receipts
        if bundle.message_class == M.LOCAL_TIMER:
            batches = []
            if self.filters[site]:
                for other in self.sites:
                    if site == other:
                        continue
                    name = f"snapshot:{site}:{other}:{t}"
                    self.snap[name] = frozenset(self.shadow[site])
                    batches.append(
                        Bundle(
                            name,
                            M.PERIODIC_SYNC,
                            site,
                            other,
                            t,
                            HOUR_US,
                            64 + self.bits // 8,
                            payload=(
                                ("scope", self.scope),
                                ("filter", format(self.filters[site], "x")),
                            ),
                        )
                    )
            return tuple(batches)
        assert bundle.message_class == M.PERIODIC_SYNC
        self.filters[site] = merge(
            self.filters[site], self.scope, bundle.payload_dict(), t, bundle.expires_us
        )
        self.shadow[site].update(self.snap[bundle.bundle_id])
        return ()


def run(task):
    root, entry, seed = task
    args = world(root, entry, seed)
    contacts, requests, sites, cfg, rel, start, end = args
    ref = evaluate("adatransfer", *args)
    base = dict(
        context=entry["context"],
        seed=seed,
        workload=digest(requests),
        entitlements=ref["entitlements"],
    )
    rows = [
        dict(
            **base,
            policy="adatransfer",
            **{
                k: ref[k] for k in ["coverage", "settled", "duplicate_count", "bytes", "event_hash"]
            },
        )
    ]
    for bits in (128, 2048):
        c = Filter(bits, requests, sites, cfg, rel)
        net = SharedTemporalContactSimulator(
            contacts=contacts,
            bundles=(
                *bow._shared_requests(requests, request_bytes=cfg.request_bytes),
                *c.timers(start, end),
            ),
            buffer_bytes=cfg.buffer_bytes,
            copy_budget=cfg.copy_budget,
            on_delivery=c.on_delivery,
            chronological=True,
        ).run()
        assert all(n <= net.contact_capacity_bytes[k] for k, n in net.contact_used_bytes.items())
        assert c.miss == len(c.accepted) - len(c.observed)
        rows.append(
            dict(
                **base,
                policy=f"bloom{bits}",
                coverage=len(c.observed) / base["entitlements"],
                duplicate_count=c.miss,
                settled=len(c.settled_nullifiers),
                bytes=net.forwarded_bytes,
                filter_bytes=net.forwarded_bytes_by_class.get("periodic_sync", 0),
                negative=c.negative,
                fp=c.fp,
                fpr=c.fp / c.negative if c.negative else None,
                wrongful_block=c.false_block,
                event_hash=net.event_checksum,
            )
        )
    return rows


if __name__ == "__main__":
    root, out = map(Path, sys.argv[1:])
    inventory = Path("configs/todo_202701/A3/inventory.json")
    begin(out, "B4", [inventory])
    jobs = [
        (root, e, s)
        for e in json.loads(inventory.read_text())
        if e["context"] in ("invs13", "dieselnet05", "ene5ai")
        for s in range(1703171000, 1703171030)
    ]
    with ProcessPoolExecutor(3) as pool:
        rows = [r for batch in pool.map(run, jobs, chunksize=10) for r in batch]
    assert len(rows) == 270
    table(out, "runs.csv", rows)
    pd.DataFrame(rows).groupby(["context", "policy"]).agg(
        coverage=("coverage", "mean"),
        settled=("settled", "sum"),
        duplicates=("duplicate_count", "sum"),
        bytes=("bytes", "sum"),
        fp=("fp", "sum"),
        negatives=("negative", "sum"),
        blocks=("wrongful_block", "sum"),
    ).to_csv(out / "summary.csv")
    finish(out, len(rows), worlds=90)
