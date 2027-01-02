from dataclasses import replace
import pytest
from aidmesh.experiments.matched_trace import evaluate, POLICIES, bow
from aidmesh.experiments.temporal_frontier import HeldoutRequest
from aidmesh.simulator.dtn import BundleSpec, Contact, HOUR_US as H

S = ("a", "b", "c", "d")
cfg = bow.CausalCampaignConfig(
    4,
    "equal_static",
    "g",
    ("w", "x", "y", "z", "l", "m", "n"),
    5,
    quorum_availability=1,
    copy_budget=1,
)


def demand(i="r", site="a", start=0):
    return HeldoutRequest(BundleSpec(i, "client", site, start, 4 * H, 2048, 0), site, "tag")


def link(a, b, t, d=1):
    return Contact(t * 1000000, (t + d) * 1000000, a, b, 4096)


def run(method, contacts, requests=None, config=cfg):
    return evaluate(
        method,
        tuple(contacts),
        tuple(requests or [demand()]),
        S,
        config,
        {},
        0,
        max(c.end_us for c in contacts),
    )


def test_online_requires_grant_and_round_trip():
    base = [link("client", "a", 0)]
    assert run("online_only", base)["completed"] == 0
    query = base + [link("a", "g", 1)]
    assert run("online_only", query)["grants_without_release"] == 1
    got = run("online_only", query + [link("g", "a", 2), link("a", "g", 3)])
    assert got["settled"] == got["completed"] == 1
    assert got["bytes"] == 2048 + 640 * 2 + 1741
    assert run("online_only", query + [link("g", "a", 17000)])["completed"] == 0
    assert run("online_only", query, config=replace(cfg, buffer_bytes=1))["completed"] == 0


def test_only_delivered_snapshot_suppresses_duplicate():
    pair = [demand(), demand("s", "b", H)]
    links = [link("client", "a", 0), link("client", "b", 3603)]
    before = run("seen_1h", links, pair)
    assert (
        before["physical_duplicate_exposure"] == before["completed"] == 1 and before["settled"] == 0
    )
    for t, dup in [(3599, 1), (3600, 0), (3602, 1)]:
        with_sync = links + [link("a", "b", t, 4 if t == 3602 else 1)]
        assert run("seen_1h", with_sync, pair)["duplicate_count"] == dup
        assert run("seen_6h", with_sync, pair)["duplicate_count"] == 1


def test_quorum_and_zero_rights():
    links = [link("client", "a", 0)]
    for w in cfg.witnesses[:4]:
        links.extend([link("a", w, 1), link(w, "a", 2)])
    assert run("equal_static", links)["fallback"] == 1
    assert run("equal_static", links + [link("a", "l", 3), link("l", "a", 4)])["fallback"] == 0
    with pytest.raises(ValueError):
        run("equal_static", links, config=replace(cfg, witnesses=("w",) * 7))
    with pytest.raises(ValueError):
        run("equal_static", links, config=replace(cfg, cap=0))


def test_overlap_does_not_use_future_release():
    links = [
        link("client", "a", 0, 50),
        link("client", "b", 1),
        link("b", "g", 2),
        link("a", "g", 55),
    ]
    pair = [demand(), demand("s", "b")]
    assert run("seen_1h", links, pair)["conflicts"] == 1
    assert {p: run(p, links, pair) for p in POLICIES} == {
        p: run(p, links[::-1], pair) for p in reversed(POLICIES)
    }
