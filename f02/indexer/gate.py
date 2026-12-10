"""Verifying the load-bearing sentence: "the cap is min(40%, a bound that tracks F_honest)".

FIP §11 adopts the `P_open` gate and says the cap should be *read* that way. This
module turns that sentence into arithmetic and checks whether it holds, and the
check finds two things a reviewer would find anyway:

1. **A cap is not a defence, and a smaller cap is worse than a larger one.** For
   a fee-proportional metric the spend that reaches weight `w` is
   `w/(1-w) x F_honest` and the revenue is `w x P_open`, so

       profit(w) = w x P_open - w/(1-w) x F_honest

   which rises with `w` whenever `P_open > F_honest`: capping *lower* shrinks the
   profit in dollars but raises the return on the attacker's spend,
   `(1-w) x P_open / F_honest - 1`. Writing the cap as `min(40%, bound)` therefore
   protects nothing by itself — the gate is what has to bind, and it must bind
   *before* the attacker's spend is worth making.

2. **The 1.67% bound is the single-stream case; an owner that splits reaches the
   same weight far cheaper.** With an owner cap of 40% spread over `k` equal
   streams the spend falls to `0.4/(1-0.4/k) x F_honest` — 0.67F at k=1, 0.48F at
   k=5, and 0.40F as k grows — so the gate that keeps the split attack a wash is
   `P_open <= F_honest`, not `1.67 x F_honest`. The FIP's headline number has to
   be the split case, because `OWNER_CAP` is enforced per owner and splitting is
   free.

Both statements are exact for the fee metric. The composite is *cheaper* for the
attacker than that form, not dearer: with 40 counted clients against 25 honest
ones and full retention both sides, the swarm's score is 1.26x the honest one at
equal fees, so the spend that buys weight `w` is `0.625 x (w/(1-w))^2 x F` — less
than `w/(1-w) x F` for every `w < 40%`. The closed-form profit below is therefore a
**lower bound**: the composite makes a sub-cap attack cheaper, which is the same
breadth-is-cheap finding the attribution run made.

All amounts USD per day; weights are fractions of `P_open`.
"""

from __future__ import annotations

import math

CAP_FRAC = 0.40        # FIP §8: per-stream cap, and OWNER_CAP, both 40% of P_open
DUST = 0.0001          # a weight below this earns nothing


def cost_to_weight(weight: float, honest_fee_usd_per_day: float) -> float:
    """Spend per day that buys `weight` of a fee-proportional stream.

    The metric is proportional to fees, so holding weight `w` against honest
    fees `F` costs `w/(1-w) x F`: the attacker has to out-spend the remainder of
    the market in the same ratio it wants to own.
    """
    if not 0.0 <= weight < 1.0:
        raise ValueError("weight is a fraction below 1")
    return weight / (1.0 - weight) * honest_fee_usd_per_day


def revenue(weight: float, pool_usd_per_day: float) -> float:
    return weight * pool_usd_per_day


def profit(weight: float, pool_usd_per_day: float, honest_fee_usd_per_day: float) -> float:
    return revenue(weight, pool_usd_per_day) - cost_to_weight(weight, honest_fee_usd_per_day)


def return_on_spend(weight: float, pool_usd_per_day: float,
                    honest_fee_usd_per_day: float) -> float:
    """Profit per dollar spent. The number a small cap maximises."""
    spend = cost_to_weight(weight, honest_fee_usd_per_day)
    if spend <= 0:
        return float("inf") if pool_usd_per_day > 0 else 0.0
    return profit(weight, pool_usd_per_day, honest_fee_usd_per_day) / spend


def split_cost(total_weight: float, streams: int, honest_fee_usd_per_day: float) -> float:
    """Spend per day for `total_weight` split over `streams` equal streams.

    Each stream holds `total_weight/streams`, so each costs its own ratio; the
    sum is strictly cheaper than one stream at the same total, which is the whole
    reason the owner cap exists.
    """
    if streams < 1:
        raise ValueError("need at least one stream")
    if not 0.0 <= total_weight < streams:
        raise ValueError("a stream's weight is a fraction")
    per = total_weight / streams
    return streams * cost_to_weight(per, honest_fee_usd_per_day)


def split_profit(total_weight: float, streams: int, pool_usd_per_day: float,
                 honest_fee_usd_per_day: float) -> float:
    return revenue(total_weight, pool_usd_per_day) - split_cost(
        total_weight, streams, honest_fee_usd_per_day)


def gate_pool(honest_fee_usd_per_day: float, total_weight: float = CAP_FRAC,
              streams: int = 1) -> float:
    """The largest envelope at which a split attack of `weight` is a wash.

    `P_open <= F_honest / (1 - weight/streams)`. At one stream and 40% this is
    1.67 x F (the FIP's number); at many streams it tends to 1.0 x F.
    """
    if streams < 1:
        raise ValueError("need at least one stream")
    if not 0.0 <= total_weight / streams < 1.0:
        raise ValueError("weight per stream is a fraction")
    return honest_fee_usd_per_day / (1.0 - total_weight / streams)


def gate_ok(pool_usd_per_day: float, honest_fee_usd_per_day: float,
            total_weight: float = CAP_FRAC, streams: int = 1) -> bool:
    return pool_usd_per_day <= gate_pool(honest_fee_usd_per_day, total_weight, streams)


def widest_gate_streams(pool_usd_per_day: float, honest_fee_usd_per_day: float,
                        total_weight: float = CAP_FRAC, limit: int = 200) -> int | None:
    """The fewest streams at which the gate still holds, or None if it never does.

    The gate is *hardest* to pass at large k, so a pool above `F_honest` fails it
    for any split; this returns None as soon as one stream already fails.
    """
    for k in range(1, limit + 1):
        if not gate_ok(pool_usd_per_day, honest_fee_usd_per_day, total_weight, k):
            return k if k > 1 else None
    return None


# ------------------------------------------------------------ the composite
def swarm_profit(weight: float, pool_usd_per_day: float, honest_fee_usd_per_day: float,
                 key_fee_usd_per_day: float | None = None,
                 clients: int = 40, client_cap: int = 40,
                 honest_clients: int = 25) -> dict:
    """The same attack scored by the composite, to check the closed form.

    The attacker must out-score the honest remainder to own `weight`:
    `sqrt(f_a) x sqrt(C_a) x (1+r_a)` vs `sqrt(F) x sqrt(25) x 2`. With full
    retention on both sides and a full key swarm (`C_a = C_CAP`) the score ratio
    is `sqrt(f_a/F) x sqrt(C_CAP/25)`, so the spend that buys `weight` is

        f_a = (weight/(1-weight))^2 x F x 25 / C_CAP

    — quadratic in the ratio but discounted by the client advantage, so at any
    sub-cap weight it is *below* the fee-linear `w/(1-w) x F`. The composite
    therefore makes the attack cheaper, not dearer, and the closed-form profit is
    a lower bound on what a real swarm earns.
    """
    if not 0.0 <= weight < 1.0:
        raise ValueError("weight is a fraction below 1")
    if honest_clients < 1 or client_cap < 1:
        raise ValueError("client counts must be positive")
    ratio = weight / (1.0 - weight)
    spend = ratio ** 2 * honest_fee_usd_per_day * honest_clients / min(clients, client_cap)
    earn = weight * pool_usd_per_day
    linear = ratio * honest_fee_usd_per_day
    return {
        "weight": weight,
        "spend_usd_per_day": round(spend, 2),
        "earn_usd_per_day": round(earn, 2),
        "profit_usd_per_day": round(earn - spend, 2),
        "return_on_spend": round((earn - spend) / spend, 3) if spend else None,
        "closed_form_spend": round(linear, 2),
        "composite_is_cheaper": spend <= linear,
    }


def report(honest_fee_usd_per_day: float = 1_000.0,
           ratios=(0.5, 1.0, 1.67, 2.0, 3.0),
           caps=(0.10, 0.20, 0.30, 0.40, 0.50)) -> str:
    """Two tables: profit/return by cap at five P/F ratios, and the split case."""
    out = [f"Honest fee base F = ${honest_fee_usd_per_day:,.0f}/day. "
           "Cells are profit $/day at that cap and pool ratio.",
           "",
           "| P_open / F | " + " | ".join(f"CAP {c:.0%}" for c in caps) + " |",
           "| --- | " + " | ".join("---" for _ in caps) + " |"]
    for r in ratios:
        pool = r * honest_fee_usd_per_day
        out.append(f"| {r:.2f}x | " + " | ".join(
            f"{profit(c, pool, honest_fee_usd_per_day):,.0f}" for c in caps) + " |")

    out += ["", "Return on the attacker's spend (profit / spend), same grid:", "",
            "| P_open / F | " + " | ".join(f"CAP {c:.0%}" for c in caps) + " |",
            "| --- | " + " | ".join("---" for _ in caps) + " |"]
    for r in ratios:
        pool = r * honest_fee_usd_per_day
        out.append(f"| {r:.2f}x | " + " | ".join(
            f"{return_on_spend(c, pool, honest_fee_usd_per_day):.2f}"
            for c in caps) + " |")

    out += ["", "The same 40% of the envelope, split over k streams:", "",
            "| streams k | spend $/day | profit at P=1x | profit at P=1.67x | gate allows P up to |",
            "| --- | --- | --- | --- | --- |"]
    for k in (1, 2, 3, 5, 10, 50):
        spend = split_cost(CAP_FRAC, k, honest_fee_usd_per_day)
        out.append(
            f"| {k} | {spend:,.0f} | "
            f"{split_profit(CAP_FRAC, k, honest_fee_usd_per_day, honest_fee_usd_per_day):,.0f} | "
            f"{split_profit(CAP_FRAC, k, 1.67 * honest_fee_usd_per_day, honest_fee_usd_per_day):,.0f} | "
            f"{gate_pool(honest_fee_usd_per_day, CAP_FRAC, k) / honest_fee_usd_per_day:.3f}x F |")
    return "\n".join(out)


if __name__ == "__main__":
    print(report())
