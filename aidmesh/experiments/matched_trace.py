"""Matched unit-entitlement contact experiment. See configs/todo_202701/A3."""

import hashlib
import json
from dataclasses import replace, asdict
from pathlib import Path
from functools import lru_cache
from aidmesh.experiments import bow_temporal as bow
from aidmesh.experiments.temporal_frontier import _calibration_roles, generate_heldout_requests
from aidmesh.simulator.dtn import HOUR_US, load_contacts_csv
from aidmesh.simulator.shared_queue import (
    MessageClass as M,
    SharedBundleSpec as Bundle,
    SharedTemporalContactSimulator,
)

POLICIES = (
    "online_only",
    "seen_1h",
    "seen_6h",
    "equal_static",
    "optimized_static",
    "adatransfer",
    "reclaimable_transfer_v2",
)


def digest(x):
    return hashlib.sha256(json.dumps(x, sort_keys=True, default=asdict).encode()).hexdigest()


class Matched(bow._CausalAuthorizationController):
    def __init__(self, policy, requests, sites, config, reliability):
        if policy not in POLICIES or len(set(config.witnesses)) != len(config.witnesses):
            raise ValueError("policy or roster")
        self.method = policy
        # Baselines share receipt accounting only, never invoke quorum admission.
        super().__init__(
            requests=requests,
            sites=sites,
            config=replace(config, policy="quorum_only" if policy in POLICIES[:3] else policy),
            path_reliability=reliability,
        )
        self.period = {"seen_1h": HOUR_US, "seen_6h": 6 * HOUR_US}.get(policy)
        self.terminal_times = {}
        self.last_time = -1

    def timers(self, start, end):
        if self.period:
            for t in range(start + self.period, end + 1, self.period):
                for site in self.sites:
                    yield Bundle(f"tick:{site}:{t}", M.LOCAL_TIMER, site, site, t, 1, 1)

    def _finalize_transfer(self, transfer, *, decision, now_us):
        if transfer.terminal is None:
            self.terminal_times[transfer.transfer_id] = now_us
        return super()._finalize_transfer(transfer, decision=decision, now_us=now_us)

    def on_delivery(self, record, bundle, snapshot):
        t = record.delivered_us
        assert t >= self.last_time
        self.last_time = t
        if self.method not in POLICIES[:3] or bundle.message_class == M.RECEIPT:
            return super().on_delivery(record, bundle, snapshot)
        site = bundle.destination
        if bundle.message_class == M.REQUEST:
            rid = bundle.bundle_id
            req = self.requests[rid]
            self.states[rid] = bow._RequestState(req, t, digest(req))
            if self.period:
                return self._accept(rid, t, "seen")
            if t >= bundle.expires_us:
                return ()
            return (
                Bundle(
                    "query:" + rid,
                    M.PERIODIC_SYNC,
                    site,
                    self.config.gateway,
                    t,
                    bundle.expires_us - t,
                    640,
                    correlation_id=rid,
                    payload=(("tag", req.nullifier),),
                ),
            )
        if self.period:
            if bundle.message_class == M.LOCAL_TIMER:
                tags = tuple(sorted(self.local_seen[site]))
                if not tags:
                    return ()
                return tuple(
                    Bundle(
                        f"snapshot:{site}:{other}:{t}",
                        M.PERIODIC_SYNC,
                        site,
                        other,
                        t,
                        self.period,
                        64 + 32 * len(tags),
                        payload=(("tags", json.dumps(tags)),),
                    )
                    for other in self.sites
                    if site != other
                )
            assert bundle.message_class == M.PERIODIC_SYNC
            self.local_seen[site].update(json.loads(bundle.payload_dict()["tags"]))
            return ()
        assert bundle.message_class == M.PERIODIC_SYNC
        rid = bundle.correlation_id
        msg = bundle.payload_dict()
        if "tag" in msg:
            if t >= bundle.expires_us:
                return ()
            grant = msg["tag"] not in self.sync_seen
            self.sync_seen.add(msg["tag"])
            return (
                Bundle(
                    "reply:" + rid,
                    M.PERIODIC_SYNC,
                    site,
                    bundle.source,
                    t,
                    bundle.expires_us - t,
                    640,
                    correlation_id=rid,
                    payload=(("grant", str(int(grant))),),
                ),
            )
        return self._accept(rid, t, "authority") if msg["grant"] == "1" else ()


def ratio(n, d):
    return n / d if d else None


def evaluate(policy, contacts, requests, sites, cfg, reliability, start, end):
    c = Matched(policy, requests, sites, cfg, reliability)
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
    ent = len({r.nullifier for r in requests})
    released = len(c.accepted)
    unique = len({row[1] for row in c.accepted})
    settled = len(c.settled_nullifiers)
    receipt_ids = {d.correlation_id for d in net.deliveries if d.message_class == "receipt"}
    assert receipt_ids <= {x[0] for x in c.accepted}
    assert {c.requests[x].nullifier for x in receipt_ids} == c.settled_nullifiers
    assert len(receipt_ids) == settled + c.settlement_conflicts == c.receipts_delivered
    assert (
        net.forwarded_bytes
        == sum(net.forwarded_bytes_by_class.values())
        == sum(net.contact_used_bytes.values())
    )
    assert all(n <= net.contact_capacity_bytes[k] for k, n in net.contact_used_bytes.items())
    assert all(v <= cfg.buffer_bytes for v in net.peak_buffer_bytes_by_node.values())
    assert all(
        c.states[row[0]].arrived_us <= row[3] <= c.requests[row[0]].bundle.expires_us
        for row in c.accepted
    )
    assert all(
        len(c.states[row[0]].shares) >= cfg.quorum_threshold
        for row in c.accepted
        if row[4] == "quorum"
    )
    transferred = (
        len(c.transfer_terminal_accepted)
        if policy in bow.RECLAIMABLE_POLICIES
        else len(c.transfer_delivered)
    )
    locks = len(c.transfer_started) - transferred - len(c.transfer_reclaimed)
    fallback = sum(row[4] != "quorum" for row in c.accepted) if policy not in POLICIES[:3] else 0
    if policy in POLICIES[:3]:
        assert not net.created_by_class.get("quorum_request", 0) and not c.transfer_started
    else:
        assert (
            min(c.balances.values()) >= 0 and sum(c.balances.values()) + fallback + locks == cfg.cap
        )
        assert released - unique <= fallback
    assert locks >= 0 and not c.transfer_terminal_accepted.intersection(c.transfer_reclaimed)
    assert released == net.created_by_class.get("receipt", 0)
    return dict(
        policy=policy,
        requests=len(requests),
        entitlements=ent,
        completed=unique,
        coverage=ratio(unique, ent),
        handoffs=released,
        duplicate_count=released - unique,
        physical_duplicate_exposure=released - unique,
        excess_per_1000=ratio((released - unique) * 1000, ent),
        settled=settled,
        settled_per_entitlement=ratio(settled, ent),
        settled_per_release=ratio(settled, released),
        settled_per_served=ratio(settled, unique),
        receipt_arrivals=c.receipts_delivered,
        conflicts=c.settlement_conflicts,
        grants_without_release=len(c.sync_seen) - released if policy == "online_only" else None,
        fallback=fallback,
        transfers=len(c.transfer_started),
        delivered_transfers=len(c.transfer_delivered),
        accepted_transfers=transferred,
        reclaimed=len(c.transfer_reclaimed),
        locked=locks,
        locked_value=locks,
        bytes=net.forwarded_bytes,
        bytes_by_class=json.dumps(net.forwarded_bytes_by_class, sort_keys=True),
        dropped_copies=net.dropped,
        expired=net.expired,
        peak_buffer=net.peak_buffer_bytes,
        event_hash=net.event_checksum,
    )


@lru_cache(maxsize=1)
def prepare(file, sha):
    if hashlib.sha256(Path(file).read_bytes()).hexdigest() != sha:
        raise ValueError("trace hash")
    contacts = load_contacts_csv(Path(file))
    start = min(x.start_us for x in contacts)
    end = max(x.end_us for x in contacts)
    cut = start + round(0.4 * (end - start))
    clipped = tuple(replace(x, end_us=min(x.end_us, cut)) for x in contacts)
    roles = _calibration_roles(clipped, cut)
    reliability = bow.calibration_path_reliability(clipped, sites=roles["sites"], cutoff_us=cut)
    suffix = tuple(x for x in contacts if x.start_us >= cut)
    return suffix, roles, cut, end, reliability


def world(root, entry, seed):
    suffix, roles, cut, end, rel = prepare(str(Path(root) / entry["path"]), entry["sha256"])
    requests = generate_heldout_requests(
        suffix, roles, context=entry["context"], seed=seed, cutoff_us=cut
    )
    cfg = bow.CausalCampaignConfig(
        cap=max(4, round(0.4 * len(requests))),
        policy="quorum_only",
        gateway=roles["relays"][0],
        witnesses=roles["relays"] + roles["sites"],
        quorum_threshold=5,
        quorum_availability=1,
        transfer_witness_availability=1,
        adatransfer_gate_mode="expected_value",
        experiment_id=f"{entry['context']}:{seed}",
    )
    return (suffix, requests, roles["sites"], cfg, rel, cut, end)
