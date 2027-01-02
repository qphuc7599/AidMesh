# A3 measurement dictionary

The primary key is context, overlay seed and policy. The design fixes a single profile and computes the integer rights cap from generated request count before policy evaluation. The registered grid names the three keys only. The supplementary realized_cells table joins the realized cap, profile and input hashes after execution. It is an audit of the locked rule, not a new registration. Run python -m scripts.trace_coverage results/A3_20270102_main NEW_OUTPUT from the checkout root.

|Output|Meaning|
|---|---|
|requests, entitlements|All generated attempts, distinct generated rights|
|completed, coverage|Distinct rights served by deadline, divided by entitlements for the rate|
|handoffs, duplicate_count|Every unit release, then handoffs minus completed|
|physical_duplicate_exposure, excess_per_1000|Excess unit releases, also scaled by 1000 / entitlements|
|receipt_arrivals, settled, conflicts|Delivered receipts, unique winning settlements, other arriving receipts|
|settled_per_entitlement, settled_per_release, settled_per_served|Winning settlements over entitlements, handoffs or completed respectively|
|grants_without_release|Reserved approvals without handoff for online-only|
|fallback, transfers, delivered_transfers|Fallback handoffs, transfers started and transfers reaching destination|
|accepted_transfers, reclaimed, locked_value|Credited transfers, reclaimed units and unresolved units at observation end|
|bytes, bytes_by_class|Forwarded bytes including copies, summed and stratified by message class|
|dropped_copies, expired, peak_buffer|Queue diagnostics and simultaneous network-wide buffered bytes at peak|

The simulator checks each node against 98,304 bytes at runtime. The published aggregate peak is bounded by node count times that limit. The original input inventory used Windows CRLF, hashed as d93f07ac6566d62d87b24dd2a964e90f2876c540d94786a96827631035e46418. Git stores LF, hashed as 8f581c3e222c78437e5a785eb819dd1e50d42a8e58102acbad9c851760e8e64e. The audit verifies both byte representations and the original per-context digest column. Each raw input is checked when read by prepare().

A blank rate denotes a zero denominator. Missing outcomes are never counted as zero. coverage.csv records defined denominators and zero completions. The empty failure register indicates no missing or failed final key. It does not imply successful delivery. The controller's internal assertions check event order, authorization, balances and link capacity during execution. Only counters and event hashes persist in the public shards. Reconstructing individual event sequences requires local replay with licensed inputs.
