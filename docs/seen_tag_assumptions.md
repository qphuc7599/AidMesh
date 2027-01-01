# Seen-tag reconstruction audit

B. Wang, W. Lueks, J. Sukaitis, V. Graf Narbel and C. Troncoso, *Not Yet Another Digital ID: Privacy-Preserving Humanitarian Aid Distribution*, IEEE S&P 2023, pp. 645–663. [Publisher identifier](https://doi.org/10.1109/SP46215.2023.10179306). [Author PDF, §8, Multiple Registration and Distribution Stations, PDF p.18](https://wangboya.org/assets/pdf/icrc-paper.pdf#page=18). Metadata checked via Crossref and [CISPA](https://cispa.de/en/research/publications/76117-not-yet-another-digital-id-privacy-preserving-humanitarian-aid-distribution). The multi-site discussion is prose. No specific numbered synchronization algorithm was identified there.

|Question|Source §8 and open choice|T13 simulator|A3 trace model (35ded30)|Sensitivity or risk|
|---|---|---|---|---|
|Connectivity|Internet or physically transported copies. Fixed assignment is a separate option.|No merge before reconnection.|Contact-constrained snapshots.|C1 changes partition duration.|
|Period|No interval prescribed.|1, 6, 24 h, starting at reconnect.|1 or 6 h, first tick one interval into evaluation.|C1 extends the grid.|
|Transport|No queue specified.|Instantaneous global replication.|Whole bundles subject to shared contact capacity, limited copies and buffers.|Shared congestion can delay receipts.|
|Merge order|Local knowledge of earlier requests is needed. Concurrency rule open.|Union before the next request, including equality.|Union on delivery in simulator event order.|Simultaneous redemptions may both succeed.|
|Freshness|Per-period household tag. Cache policy unspecified for multiple sites.|Locally issued tags retained throughout campaign.|Local and delivered tags retained for run.|No cross-period eviction evidence.|
|Sizing|Transport framing unspecified.|32 bytes per missing tag-site copy, excludes headers.|64 bytes plus 32 per tag per snapshot before forwarding.|Accounting differs by design.|
|Delay and loss|Connectivity may fail.|No post-recovery delay or link loss for merge.|Bundle TTL one period, drops and expiry possible.|Trace-dependent reversals possible.|
|Retry|No acknowledgement protocol specified.|Next merge.|Resend full snapshot on next tick, no separate app acknowledgement.|Can repeat bytes.|
|Conflict|Goal is prevention across sites.|Prior release irreversible, track physical and settled exposure.|Same distinction, receipts can expire.|Do not infer zero duplicates from zero conflicts.|

Source inspection and comparison on 2027-01-02 local. See docs/T13_WANG_SEEN_TAG_BASELINE_20260929_VI.md, aidmesh/simulator/experiment.py and the A3 branch's aidmesh/experiments/matched_trace.py. Periods, wire sizes, queue discipline and Bloom filtering are experimental assumptions of the respective reconstructions.
