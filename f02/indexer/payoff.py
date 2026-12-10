"""What a stream is actually paid, once the rolling reserve sits in front of it.

`reserve.py` is the ledger; this module is the payoff *plan* an operator and a
reviewer can both read. It answers three questions the FIP cannot leave implicit:

1. **How much does a stream earn per day?** Its weight share of the reward, at the
   reward rate the FIP assumes (`results/ticket.py` prices $50k / $100k / $200k a
   day; the plan takes one rate at a time rather than pretending a range is a number).
2. **What does the reserve hold, and for how long?** At steady state, `H` months of
   payouts — that is the honest operator's working capital, and it is the number a
   grant reviewer will ask about first.
3. **What does a proven challenge cost the stream?** The whole holdback at the moment
   of proof, and nothing after: a forfeited stream stops accruing, so the attacker
   cannot rebuild a second stake out of later payouts.

The scenarios are run in *days* as epochs (`epoch_per_day=1`) because the reserve's
behaviour depends on elapsed time, not on settlement granularity; `reserve.py` keeps
the real 2,880-epochs-per-day default for production use, and its own tests cover it.
"""

from __future__ import annotations

MICRO = 1_000_000          # settlement asset has 6 decimals, as in `events.py`
DAYS_PER_MONTH = 30


def payout_per_day(weight: int, weight_total: int, reward_usd_per_day: float) -> int:
    """One stream's daily payout in micro-dollars, from its share of the weight."""
    if weight_total <= 0:
        raise ValueError("a reward with no weight behind it pays nobody")
    if weight < 0:
        raise ValueError("weight cannot be negative")
    if weight > weight_total:
        raise ValueError("a stream cannot hold more weight than the pool pays out")
    return int(round(weight / weight_total * reward_usd_per_day * MICRO))


def plan(weight: int, weight_total: int, reward_usd_per_day: float, *, months: int = 6,
         horizon_months: int = 18, challenge_month: int | None = None,
         drain: bool = True) -> dict:
    """Run the reserve over `horizon_months` and report the cash it holds back.

    `challenge_month` is the month (1-based) in which a challenge is proven; the
    whole holdback is forfeited then and no later payout is released or accrued.

    With `drain`, the stream stops earning at the horizon and the reserve keeps
    releasing for `months` longer, the way a terminated rail is paid out. That is what
    makes `fully_released` a meaningful check: an honest stream that ends is paid
    every cent it earned, only later than it earned it.
    """
    from .reserve import Reserve

    if months < 0:
        raise ValueError("a holdback cannot be negative")
    if horizon_months <= 0:
        raise ValueError("the plan needs a horizon")
    if challenge_month is not None and not 1 <= challenge_month <= horizon_months:
        raise ValueError("the challenge must fall inside the horizon")

    per_day = payout_per_day(weight, weight_total, reward_usd_per_day)
    reserve = Reserve(months=months, epoch_per_day=1)
    challenge_day = None if challenge_month is None else challenge_month * DAYS_PER_MONTH

    rows = []
    months_table = []
    month_earned = month_released = 0
    released_total = 0
    for day in range(horizon_months * DAYS_PER_MONTH):
        if challenge_day is not None and day == challenge_day:
            reserve.forfeit()
            reserve.check()
        if challenge_day is None or day < challenge_day:
            reserve.accrue(day, per_day)
            month_earned += per_day
        got = reserve.release(day)
        released_total += got
        month_released += got
        reserve.check()
        if (day + 1) % DAYS_PER_MONTH == 0:
            months_table.append({
                "month": day // DAYS_PER_MONTH + 1,
                "earned_usd": month_earned / MICRO,
                "released_usd": month_released / MICRO,
                "held_usd": reserve.held() / MICRO,
            })
            month_earned = month_released = 0

    held_at_horizon = reserve.held()
    if drain and months:
        for extra in range(months * DAYS_PER_MONTH):
            reserve.release(horizon_months * DAYS_PER_MONTH + extra)
            reserve.check()

    out = {
        "weight_share": weight / weight_total if weight_total else 0.0,
        "reward_usd_per_day": reward_usd_per_day,
        "payout_usd_per_day": per_day / MICRO,
        "months": months,
        "horizon_months": horizon_months,
        "challenge_month": challenge_month,
        "earned_usd": reserve.earned / MICRO,
        "released_usd": reserve.released / MICRO,
        "forfeited_usd": reserve.forfeited / MICRO,
        "held_usd": reserve.held() / MICRO,
        # An honest stream that runs past the holdback period receives everything it
        # earned; the reserve only shifts *when* it is paid.
        "fully_released": reserve.released == reserve.earned,
        "held_at_horizon_usd": held_at_horizon / MICRO,
        "steady_state_months_of_payout": (
            held_at_horizon / per_day / DAYS_PER_MONTH if per_day else 0.0),
        # `I x (L - 2H)` in `results/reserve.md`: a holdback of H months is caught
        # for free only after 2H, because the attacker loses H months of holdback and
        # has been paid L - H months.
        "breakeven_detection_months": 2 * months if months else 0,
        "months_table": months_table,
    }
    return out


def compare(weight: int, weight_total: int, reward_usd_per_day: float, *, months: int = 6,
            horizon_months: int = 18, challenge_month: int = 4) -> dict:
    """The two scenarios a reviewer checks: never challenged, and caught in `L`."""
    honest = plan(weight, weight_total, reward_usd_per_day, months=months,
                  horizon_months=horizon_months)
    caught = plan(weight, weight_total, reward_usd_per_day, months=months,
                  horizon_months=horizon_months, challenge_month=challenge_month)
    return {
        "honest": honest,
        "caught": caught,
        "challenge_month": challenge_month,
        "attacker_net_usd": caught["released_usd"] - 0.0,   # bond/fee burn not modelled here
        "forfeited_usd": caught["forfeited_usd"],
    }
