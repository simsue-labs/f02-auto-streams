# The rolling reserve, month by month

The sibling repository for RFP 4 (github.com/simsue-labs/sra-orchestrators) compares
bond shapes in its bond and bond-cap tables, and both end on the same mechanism — hold back
`H` months of a stream's payouts and forfeit the whole holdback on proof — because
it is the only bond shape whose strength does not depend on when a challenge lands.
This run is its ledger, `f02/indexer/reserve.py`, over a stream that earns $10,500 a
month (35% of a $1k/day stream) with $60 a month of fee burn to hold the score.

| caught at month | paid out before the challenge | holdback forfeited | fee burn | net to the attacker |
| --- | --- | --- | --- | --- |
| 1 | $0 | $10,500 | $60 | $-10,560 |
| 2 | $0 | $21,000 | $120 | $-21,120 |
| 3 | $0 | $31,500 | $180 | $-31,680 |
| 4 | $0 | $42,000 | $240 | $-42,240 |
| 5 | $0 | $52,500 | $300 | $-52,800 |
| 6 | $0 | $63,000 | $360 | $-63,360 |
| 7 | $10,500 | $63,000 | $420 | $-52,920 |
| 8 | $21,000 | $63,000 | $480 | $-42,480 |
| 9 | $31,500 | $63,000 | $540 | $-32,040 |
| 10 | $42,000 | $63,000 | $600 | $-21,600 |
| 11 | $52,500 | $63,000 | $660 | $-11,160 |
| 12 | $63,000 | $63,000 | $720 | $-720 |

## What the table says

1. **Caught inside the holdback, the attacker has been paid nothing and loses the
   whole holdback** — the loss is the holdback, not a fraction of it, and it is the
   same order as the profit they were chasing.
2. **The break-even month is `2H`, twice a posted bond of the same size.** The
   attacker loses `H` months of holdback and has been paid only `L - H` months, so
   the net is `I x (L - 2H) - burn`: at `H = 6` it turns positive in month 13, not
   month 7. A posted bond of `H` months has a break-even latency of `H`
   (sibling RFP 4 repository, bond table), so the reserve is twice as strong for the same face value —
   which is the quantitative reason to prefer it over a posted bond whose accounting
   treats the deposit as a cost only when it is slashed.
   That `2H` still has to be measured against detection latency is the point of
   SPEC §7.2: pick `H` so `2H` exceeds the p95 time to a proven challenge.
3. **The honest operator pays the holdback**, not a slash: at steady state the
   reserve holds `H` months of payouts — $63,000 for this stream at six months — and
   that is the working-capital burden the FIP has to state next to the prize.

## Where it plugs in

`f02/indexer/attrib.py` produces `Attributed(streamId, payer, operator, volumeUsd,
feeUsd, epoch)`; `Reserve.accrue(epoch, amount)` takes the payout the crank computes
for that epoch, and `release(epoch)` is what the payout transaction calls before
transferring. A `ChallengeSucceeded` event for a stream calls `forfeit()`, whose
return value is the amount to burn (or pay the challenger) under the FIP's dispute
rule. The ledger refuses a negative or out-of-order accrual and a second accrual
after forfeiture, so an implementation cannot rebuild the stake by accident.

## Reproduce

```
python3 scripts/reserve_run.py                    # rewrites this file
python3 -m unittest f02.tests.test_reserve        # 9 tests
```
