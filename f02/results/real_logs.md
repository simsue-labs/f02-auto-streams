# A settlement log set the contract emitted

`f02/onchain/RealLogs.t.sol` runs the real `FilecoinPayV1` contract in a Foundry test —
deposits, two rails, settlements, a repeated settlement that pays zero, a termination and
a hatch settlement after the end epoch — and writes the logs the contract emitted to
`f02/fixtures/real_logs.jsonl`. This file is `python3 -m f02.indexer.real_logs` reading
them back with the same decoder the indexer uses.

23 logs, 2 rails, 1 of them terminated, no zero-payment settlement in this set (a repeated settlement at the same epoch pays nothing and emits no event here; the replay case is pinned by the synthetic suite).

| rail | payer | operator | settlements | gross | net | network fee | end epoch |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `…000001` | `…000004` | 1 | 0.500000 | 0.472625 | 0.002500 | — |
| 2 | `…000002` | `…000004` | 2 | 0.560000 | 0.529340 | 0.002800 | 1140 |

Totals: gross 1.060000 = net 1.001965 + commission 0.052735 + network fee 0.005300. The identity is checked, not assumed: a log whose numbers do not add up raises before this table is printed.

## What this proves, and what it does not

* **Proves:** the decoder reads the contract's own events (topic0 by signature, indexed
  fields by position, amounts by ABI word), the fee split the indexer relies on holds on
  real settlements, `settledUpTo` never rewinds, the operator commission is the declared
  `commissionRateBps` of the post-fee amount, and a terminated rail is never settled past
  its `endEpoch`. Those are the properties RFP 5's attribution depends on.
* **Does not prove:** that a real archive returns these exact bytes — there is no chain
  here. Calibration's public RPC was reset, so a production range still needs an archive
  endpoint and block bounds, which the milestone 2 plan says.
* **Coordinates are synthetic:** `blockNumber` is the test harness's height and the two
  hashes are derived from it. The indexer treats them as opaque keys, so nothing that
  matters is invented.

## The same logs through the attribution

One stream per rail, owned by its operator, scored with the indexer
(`f02/indexer/attrib.py`). Two runs, because the first one says something the second
cannot:

| run | clients counted | score | weight | owner share of the pool |
| --- | --- | --- | --- | --- |
| at the floor | 0 | 0.00 | 0.0000 | 0% |
| floor removed | 2 | 0.34 | 0.0120 | 40% |

**The RFP's $100 ticket is the first gate a real rail meets.** These rails settle a
fraction of a token, so at the floor nothing is counted at all — volume appears in the
totals and no client in the score. That is the ticket doing exactly what
`f02/results/attribution.md` says it does, seen on the contract's own logs instead of on
a fixture built to pass.

**With the floor removed the rest of the path runs.** Both rails count as one client
each, the score follows volume and fees, and the owner cap binds at 40% because one
operator owns both rails — the cap is doing its job on real data, not only in a
simulation. Retention reads 0% for a reason worth stating: retention needs history older
than the window, and these logs have none.

## Reproduce

```
python3 -m f02.indexer.real_logs          # rewrites f02/results/real_logs.md
python3 -m unittest f02.tests.test_real_logs
```

The generator itself runs in a checkout of `FilOzone/filecoin-pay` at commit `04ded6a`:
copy `f02/onchain/RealLogs.t.sol` into its `test/`, add
`fs_permissions = [{ access = "read-write", path = "./" }]` to that checkout's `foundry.toml`, then
`forge test --match-contract RealLogsTest -vv` writes `real_logs.jsonl`.
