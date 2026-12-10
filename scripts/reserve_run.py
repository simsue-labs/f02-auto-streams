"""Write `f02/results/reserve.md`: the rolling reserve, run month by month.

Run from the repository root: python3 scripts/reserve_run.py
Committed; CI fails if a rerun changes it.
"""

from __future__ import annotations

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from f02.indexer.reserve import DAYS_PER_MONTH, EPOCHS_PER_DAY, Reserve  # noqa: E402
from f02.sim import budget  # noqa: E402

MONTH_EPOCHS = DAYS_PER_MONTH * EPOCHS_PER_DAY
INCOME_MONTHLY_USD = 10_500.0      # 35% of a $1k/day stream, from the sibling RFP 4 repo's bond table

# The attacker's spend to hold a full set of counted clients is not a typed number: it is
# what this repository's own model charges at the client cap — `client_cap` clients each
# settling one weekly ticket, on the network fee. Deriving it here is the point: the same
# forty keys have been quoted as $60 a month, $60 a quarter and $360 a quarter across the
# RFP 4/5 documents, and the reserve table must not add a fourth reading.
_PARAMS = budget.env_params("bootstrap")
BURN_MONTHLY_USD = _PARAMS.client_cap * _PARAMS.ticket_volume_per_day * _PARAMS.fee_rate * DAYS_PER_MONTH

HEADER = """# The rolling reserve, month by month

The sibling repository for RFP 4 (github.com/simsue-labs/sra-orchestrators) compares
bond shapes in its bond and bond-cap tables, and both end on the same mechanism — hold back
`H` months of a stream's payouts and forfeit the whole holdback on proof — because
it is the only bond shape whose strength does not depend on when a challenge lands.
This run is its ledger, `f02/indexer/reserve.py`, over a stream that earns $10,500 a
month (35% of a $1k/day stream) and burns fee on forty counted clients — the
client cap of `f02/sim/budget.py` at the $100/week ticket, which is $86 a month — to
hold the score.

"""


def stream_table(months: int = 6, horizon: int = 12) -> str:
    lines = ["| caught at month | paid out before the challenge | holdback forfeited | fee burn | net to the attacker |",
             "| --- | --- | --- | --- | --- |"]
    income = int(round(INCOME_MONTHLY_USD * 1_000_000))
    for caught in range(1, horizon + 1):
        r = Reserve(months=months)
        for m in range(horizon):
            e = m * MONTH_EPOCHS
            r.accrue(e, income)
            r.release(e)
            if m + 1 == caught:
                break
        held = r.held()
        paid = r.released
        burn = BURN_MONTHLY_USD * caught
        net = (paid - held) / 1_000_000 - burn
        lines.append(f"| {caught} | ${paid / 1_000_000:,.0f} | ${held / 1_000_000:,.0f} "
                     f"| ${burn:,.0f} | ${net:,.0f} |")
    return "\n".join(lines)


BODY = """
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
"""


def main() -> None:
    path = ROOT / "f02" / "results" / "reserve.md"
    text = HEADER + stream_table() + "\n" + BODY
    path.write_text(text)
    print("wrote", path, len(text), "chars")


if __name__ == "__main__":
    main()
