# Ranked selection and worker map

Baseline ec348f9. The [previous scheduling screen](checkpoint_protocol.md)
used a fixed partition that could not cover skewed targets. Following
[Letta](../docs/MOONSHIP.md#worker-collaboration), compare three arms with
the same logs, model and aggregate completion ceiling on three fresh
synthetic cases. Rotate order. Single returns two triples. Ranked workers
take first and second by risk. Peer workers select the highest remaining
risk, sharing only the first module ID when its revision and value match
the latest active record. Record duplicates, exact unordered coverage,
assignment correctness and stale or unsupported evidence separately.

Each triple contains module, numeric revision and risk. No ties. Include
out-of-order revisions, superseded high risk and void records. Use Evren
DeepSeek V4.1 Flash, temperature zero, no reasoning, one 320-token call or
two 160-token calls per task, 15 calls maximum, 240 seconds per call,
six seconds apart. Stop on provider error or missing usage, no retries.
No raw responses. Advance a pair strategy only for a strict superset of
the other two arms' exact solutions, no more invalid evidence and at
most 10% higher estimated model cost than either. No production routing
changes from this screen. Sequential calls do not measure parallel speed.

## Worker map

Follow [Argo's mission replay](mission_view.py) and [Moonship](../docs/MOONSHIP.md).
Compare the current card view with an opt-in overview on the same
snapshots. Show declared dependencies separately from delegation. Do not
infer worker messages. Require every displayed link to match the snapshot,
status and known costs to update on refresh, no invented zero prices,
keyboard navigation with a stable target across updates, no mutating
requests or page overflow at compact and wide desktop widths. Keep the
card view available. Human selection time remains unmeasured.
