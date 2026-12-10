"""What the minimum ticket can and cannot do — the arithmetic behind §11.

The attribution run shows a Sybil swarm of 40 minimum-ticket keys taking the
per-stream cap for about $3/day of network fee. It is tempting to answer that with
a bigger ticket. This module works out what a bigger ticket would actually buy,
and it is less than it looks, because the composite is **concave in fees**:
doubling an attacker's spend multiplies its score by 1.41, so its revenue grows
more slowly than its cost, and a floor under the cost does not remove the profit
at the margin — it only removes the near-free version of it.

The three quantities a FIP has to keep apart:

| lever | what it controls | where it is enforced |
| --- | --- | --- |
| `MIN_TICKET` | the price of *client breadth* (the `sqrt(C)` term) | admission / counting |
| the `P_open` gate | how much the market pays in total, against honest demand | §7, quarterly |
| the bond `B_min` | the capital a stream must lock to hold a weight | admission |

`cap_value_per_day`, `breakeven_ticket`, `gate_max_p_open` and
`bond_for_weight` are the four numbers below, and `report()` puts them in one
table for three plausible reward sizes.
"""

from __future__ import annotations

import math

from ..sim.fixed import SCALE
from .attrib import Params


def cap_value_per_day(reward_usd_per_day: float, params: Params | None = None) -> float:
    """What one stream's full share of the envelope pays, in USD per day."""
    params = params or Params()
    return reward_usd_per_day * (params.pool / SCALE) * (params.cap_frac / 10)


def breakeven_ticket(reward_usd_per_day: float, fee_rate: float = 0.005,
                     period_days: int = 7, params: Params | None = None,
                     margin: float = 1.0) -> float:
    """The ticket at which `C_CAP` clients cost as much as the cap earns.

    Below it, a swarm of `C_CAP` minimum-ticket keys can hold the per-stream cap
    for less than the cap pays: the near-free version of the attack. At it, the
    attack is a wash (before the bond, which makes it worse than a wash).
    `margin` > 1 prices it above break-even.
    """
    params = params or Params()
    payments = params.retention_days / period_days
    # total spend over the window = keys x ticket x fee_rate x payments
    # spend per day = that / retention_days
    spend_per_dollar_of_ticket = (params.client_cap * fee_rate * payments
                                  / params.retention_days)
    return cap_value_per_day(reward_usd_per_day, params) * margin / spend_per_dollar_of_ticket


def gate_max_p_open(honest_fee_usd_per_day: float, reward_usd_per_day: float,
                    params: Params | None = None) -> float:
    """The largest envelope the gate (§7) allows for a given honest fee base.

        P_open <= F_honest / (1 - CAP) / reward

    This is the load-bearing defence: it stops the market paying more than honest
    demand justifies, which is what keeps the cap's value bounded at all.
    """
    params = params or Params()
    return honest_fee_usd_per_day / (1 - params.cap_frac / 10) / reward_usd_per_day


def bond_for_weight(reward_usd_per_day: float, weight_fraction: float = 0.4,
                    params: Params | None = None, days: int = 30) -> float:
    """The bond `B_min` implied by a weight, in USD (SPEC §2.1).

    `B_min = days x w x R̄`. Whatever an attacker earns from a weight, it must
    lock this much for at least `days`. The bond is what turns "buy a share" into
    "lend the protocol capital for a month", and unlike the ticket it is
    *proportional* to the weight captured, so it does not fall out of reach of
    small honest operators the way a ticket priced to the cap does.
    """
    params = params or Params()
    w = params.pool / SCALE * weight_fraction
    return reward_usd_per_day * w * days


def attack_roi(reward_usd_per_day: float, honest_fee_usd_per_day: float,
               ticket: float, keys: int = 40, fee_rate: float = 0.005,
               period_days: int = 7, retention: float = 1.0,
               params: Params | None = None) -> dict:
    """Profit per day of a minimum-ticket swarm that wants the per-stream cap."""
    params = params or Params()
    payments = params.retention_days / period_days
    attacker_fees = keys * ticket * fee_rate * payments
    spend_per_day = attacker_fees / params.retention_days
    honest_fees = honest_fee_usd_per_day * params.retention_days
    honest_score = math.sqrt(honest_fees) * math.sqrt(25) * 2.0        # 25 clients, full retention
    attacker_score = math.sqrt(attacker_fees) * math.sqrt(min(keys, params.client_cap)) * (1 + retention)
    share = min(params.cap_frac / 10, attacker_score / (attacker_score + honest_score))
    earn = share * reward_usd_per_day * (params.pool / SCALE)
    return {
        "keys": keys,
        "ticket_usd": round(ticket, 2),
        "attacker_fee_usd_per_day": round(spend_per_day, 2),
        "share_of_pool": round(share, 4),
        "earn_usd_per_day": round(earn, 2),
        "profit_usd_per_day": round(earn - spend_per_day, 2),
        "honest_score": round(honest_score, 1),
        "attacker_score": round(attacker_score, 1),
    }


def report(reward_levels=(50_000, 100_000, 200_000),
           honest_fee_usd_per_day: float = 1_000.0) -> dict:
    """The table §11 quotes: four levers at three reward sizes."""
    params = Params()
    rows = []
    for reward in reward_levels:
        gate_p = gate_max_p_open(honest_fee_usd_per_day, reward, params)
        rows.append({
            "reward_usd_per_day": reward,
            "cap_value_usd_per_day": round(cap_value_per_day(reward, params), 2),
            "breakeven_ticket_usd": round(breakeven_ticket(reward, params=params), 0),
            "gate_max_p_open": round(gate_p, 4),
            "bond_for_cap_usd": round(bond_for_weight(reward, params=params), 0),
            "roi_at_100_usd": attack_roi(reward, honest_fee_usd_per_day, 100.0, params=params),
            "roi_at_breakeven": attack_roi(
                reward, honest_fee_usd_per_day, breakeven_ticket(reward, params=params),
                params=params),
        })
    return {"rows": rows, "params": {"honest_fee_usd_per_day": honest_fee_usd_per_day}}
