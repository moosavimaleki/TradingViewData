# Observed gold range histories

Status: active for protected weekly BLACKBULL:XAUUSD 100R collection. Other
markets and annual/legacy collection modes retain their existing policy.

## Splice contract

Normal and server-phantom use separate raw inputs and output namespaces. Replay
of native M1 in the corresponding mode is a classifier, never a price source.
Drop the forming bar; exclude the historical/ambiguous prefix and the rest of
its final minute. Require a covered suffix with subminute evidence measured
over distinct seconds. An absent M1 reference means no primary update. A
subminute candidate is not an independent tick certificate.

Use the earliest consecutive exact UTC-ms/OHLC-in-cents/integer-volume context
(default 8). Splice only at the beginning of a whole second. Do not equate
series indexes across requests, deduplicate timestamps, or round off-grid data
into agreement. Without an anchor, append only strictly newer whole seconds as
a distinct segment. A longer capture can subsequently bridge across previous
segments only with disjoint ordered contexts on both sides. A one-sided match
can extend an isolated segment without claiming a join. Never replace a newer
tail with a shorter, stale snapshot. A phantom transition within a new segment
must open one tick beyond the preceding close in its closing direction.

New rows carry `source_capture` (archive run ID and request ID) and zero-based
`source_row` (position in that request, before cleaning). Retained pre-rollout
rows without lineage are explicitly `legacy:unknown` / -1, not re-certified.
On rollover the immutable weekly parent context takes priority over an earlier
splice. Weekly raw upload/receipt checks still gate publication. The existing
phantom Drive activation marker identifies the paired transport namespace;
the per-market decision's `join_policy` identifies the merge algorithm.

## Historical rebuild

Run from the repo root, with the collector requirements installed:

```bash
python scripts/rebuild_gold_bridges.py \
  --input /path/to/legacy/raw \
  --input /path/to/downloaded/raw-bundles \
  --output /path/to/new-gold-rebuild
```

Inputs may be individual raw bundle ZIPs or directories of immutable raw
archives/bundles. Do not supply weekly or evidence ZIPs. The output must not
exist or be under an input root. The command verifies bundle and archive
integrity, stages source snapshots on local disk, and replays successful gold
requests in capture order, including multiple depths within one job. Native
closed M1 observations from different archives can supply missing references.
This is retrospective reconstruction, not point-in-time strategy simulation.

`normal.parquet` and `phantom.parquet` contain observed, not synthesized, bars.
An unobserved mode produces no parquet. Read `range_segment` when backtesting;
do not carry trading state across an unproven gap. `decisions.jsonl` records
accepted, excluded and preserved observations. Only `complete.json` marks a
finished build. No automatic upload, replacement of old weekly bundles or
synthetic history backfill is performed.
