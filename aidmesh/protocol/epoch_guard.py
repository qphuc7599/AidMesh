"""Single-issuer SQLite reissue gate with a private entitlement alias."""

from pathlib import Path
import hmac, json, sqlite3
from contextlib import closing
from aidmesh.analysis.prefix_exposure import audit_prefix_exposure
from aidmesh.common.canonical import canonical_bytes
from aidmesh.protocol.release import ReleaseStatus


class EpochGuard:
    def __init__(self, path, key):
        self.path = Path(path).resolve()
        if len(key) < 32:
            raise ValueError("issuer key required")
        self.key = key

    def tag(self, value):
        return hmac.digest(self.key, canonical_bytes(value), "sha256").hex()

    def create(self, cap):
        # Provisioning only. Restart never creates a replacement.
        with self.path.open("xb"):
            pass
        with closing(self.connect()) as db, db:
            db.execute(
                "create table state(id integer primary key check(id=1), data text not null, tag text not null)"
            )
            self.save(db, [dict(kind="cap", cap_id="pool", amount=cap)])

    def connect(self):
        db = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=5)
        try:
            db.execute("pragma synchronous=FULL")
        except sqlite3.Error:
            db.close()
            raise
        return db

    def save(self, db, events):
        for n, e in enumerate(events):
            e["event_id"] = str(n)
        audit_prefix_exposure(events)
        db.execute(
            "insert or replace into state values(1,?,?)",
            (json.dumps(events), self.tag(["journal", events])),
        )

    def read(self, db):
        row = db.execute("select data,tag from state where id=1").fetchone()
        if not row:
            raise ValueError("missing journal")
        events = json.loads(row[0])
        if not hmac.compare_digest(self.tag(["journal", events]), row[1]):
            raise ValueError("untrusted journal")
        audit_prefix_exposure(events)
        return events

    def export(self):
        with closing(self.connect()) as db:
            return self.read(db)

    def binding(self, e, old, new, value):
        # Called only inside trusted issuer after checking eligibility.
        return self.tag(["permit", e, old, new, value])

    def remember(self, e, record, value):
        if record.status != ReleaseStatus.AMBIGUOUS:
            raise ValueError("old intent required")
        with closing(self.connect()) as db, db:
            db.execute("begin immediate")
            events = self.read(db)
            alias = self.tag(["alias", e])
            rid = record.release_intent_id
            events.extend(
                [
                    dict(
                        kind="authorize",
                        entitlement=alias,
                        value=value,
                        release_id=rid,
                        mode="quorum",
                        slot=self.tag(record.slot_key),
                    ),
                    dict(kind="intent", release_id=rid),
                    dict(kind="ambiguous", release_id=rid),
                ]
            )
            self.save(db, events)

    def claim(self, e, old, new, value, permit, *, before_commit=None):
        if (
            not hmac.compare_digest(permit, self.binding(e, old, new, value))
            or new.epoch <= old.epoch
            or old.nullifier == new.nullifier
        ):
            raise ValueError("binding")
        with closing(self.connect()) as db, db:
            db.execute("begin immediate")
            events = self.read(db)
            alias = self.tag(["alias", e])
            prior = [r for r in events if r.get("entitlement") == alias]
            if not prior or prior[-1]["value"] != value or prior[-1]["slot"] != self.tag(old):
                raise ValueError("stale or absent predecessor")
            rid = self.tag(["release", new])
            if any(r.get("slot") == self.tag(new) for r in events):
                raise ValueError("slot already used")
            debit = self.tag(["debit", alias, new])
            events.extend(
                [
                    dict(kind="epoch_boundary"),
                    dict(
                        kind="authorize",
                        mode="fallback",
                        entitlement=alias,
                        slot=self.tag(new),
                        value=value,
                        release_id=rid,
                        cap_id="pool",
                        charged=value,
                        debit_id=debit,
                    ),
                    dict(kind="override", release_id=rid),
                ]
            )
            self.save(db, events)
            if before_commit:
                before_commit()
        return rid

    def observed(self, rid):
        # Independently authenticated delivery observation, never an inferred timeout.
        with closing(self.connect()) as db, db:
            db.execute("begin immediate")
            events = self.read(db)
            events.extend(
                [dict(kind="delivered", release_id=rid), dict(kind="receipt", release_id=rid)]
            )
            self.save(db, events)
