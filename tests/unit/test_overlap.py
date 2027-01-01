from scripts.overlap import queue, jobs, CFG, QueueJob
from aidmesh.experiments.matched_receipt_queue import schedule
import json


def test_priority_overlap_and_invalid():
    for ttl in (1, 2, 4):
        js = [QueueJob("a", 0, 2, ttl, 5, "background"), QueueJob("b", 0, 2, 2, 5, "receipt")]
        for method in ["fifo", "edf", "receipt_priority"]:
            assert [(r.job_id, t) for r, t in queue(js, method, 8)] == [
                (r["job_id"], r["finish_s"]) for r in schedule(js, policy=method, bandwidth_bps=8)
            ]
    js, n = jobs(json.loads(CFG.read_text()), 31, 0.65, 2, 1)
    assert n > 0 and all(j.packet_class == "background" for j in js)
