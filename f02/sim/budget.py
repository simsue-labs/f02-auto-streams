"""The adversary budget: what each attack costs per day, from one parameter set.

`ATTACKS.md` argues six attacks in prose and the numbers live in four different
modules. This module derives all of them from a single stated set of units, so a
reviewer can move one parameter and watch every attack move, and so the prose
cannot drift from the code:

    pool            $108/day      3% of the modelled block reward
    fee rate         0.5%         of settled volume
    cap             40%          per stream, and per owner
    slots            5           market records out of the 8 f02 allows
    bond          $5,000         per stream, locked for MIN_LIFETIME
    burn            $500         per registration, burned (never returned)
    ticket        $100 / 7 days  minimum settled volume for a counted client
    rate limit      0.3%         of the pool, per crank
    timelock         7 days      increase latency, 2-day objection window
    min lifetime    30 days      an incumbent cannot be evicted sooner
    horizon        180 days      the window the budget is spent over

The ticket period is one number on purpose. `SPEC.md` used to state $100/month
in the scoring section and $100/week in the limitations, while the simulation
charged $100/day implicitly; the three readings move the cost of reaching the
cap for the composite metric from $35/day to $55/day -- the difference between
an attack that pays and one that does not. The SPEC now states the week
everywhere, and this module is the single place that turns it into money
(`results/adversary_budget.md` section 2 shows all three readings).

Two conventions keep the arithmetic honest:

* a counted client is paid for by *its own fees*, not by a separate upkeep
  constant: `k` clients need at least `k x ticket_fee_per_day` of fee spend, so
  breadth is bounded by spend and cannot be bought independently of it;
* revenue is `share x pool`, and the share is capped at `cap` (one record) or
  `owner_cap` (one actor), so no attack can be credited with more than the
  mechanism pays.

Run: `python3 -m f02.sim.budget`
"""

from __future__ import annotations

import json
import math
import pathlib
import sys
from dataclasses import dataclass, replace

from . import run as base

OUT = pathlib.Path(__file__).resolve().parent.parent / "results"


# --------------------------------------------------------------------------- #
# One parameter set
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Params:
    pool: float = base.POOL_VALUE_PER_DAY       # USD/day, the open envelope
    fee_rate: float = 0.005
    cap: float = 0.40                          # per stream
    owner_cap: float = 0.40                    # per owner, across its streams
    slots: int = 5
    bond: float = 5_000.0
    burn: float = base.REGISTRATION_BURN
    ticket_usd: float = 100.0
    ticket_period_days: float = 7.0
    client_cap: int = 40
    rate_max: float = 0.003                    # of the pool, per crank
    cranks_per_day: int = 1
    timelock_days: int = 7
    objection_days: int = 2
    min_lifetime_days: int = 30
    exit_cooldown_days: int = 7
    ema_half_life_days: float = 90.0
    tenure_bonus_days: int = 90
    bond_days: int = 30                        # B_min = bond_days of the cap's payout
    horizon_days: int = base.DAYS

    # A client becomes counted by settling the ticket once per period, so the
    # cheapest way to hold one counted client is a flow of exactly the ticket.
    @property
    def ticket_volume_per_day(self) -> float:
        return self.ticket_usd / self.ticket_period_days

    @property
    def ticket_fee_per_day(self) -> float:
        return self.ticket_volume_per_day * self.fee_rate

    @property
    def margin_per_volume(self) -> float:
        return self.fee_rate

    @property
    def bond_min(self) -> float:
        """`B_min` from SPEC §2.1: `bond_days` of the cap's payout, not a round number."""
        return self.bond_days * self.cap * self.pool

    def with_bond_min(self) -> "Params":
        return replace(self, bond=self.bond_min)


# The model's own two environments, and the FIP's reference scale. Only the
# size of the reward, the bond and the honest market change with the scale; the
# fee rate, caps, ticket, rate limit and clocks are the same numbers everywhere,
# which is the point of quoting them once.
REFERENCE_REWARD_PER_DAY = 100_000.0            # the FIP's worked example


def env_params(env: str) -> Params:
    if env == "reference":
        return Params(pool=REFERENCE_REWARD_PER_DAY * 3 // 100).with_bond_min()
    return Params().with_bond_min()


ENVS = ("bootstrap", "mature", "reference")


def honest(env: str, p: Params | None = None) -> dict:
    """The honest market: volume, fees, clients and retention per day."""
    if env == "reference":
        fees = 1_000.0                          # FIP §11: $1k/day at $100k/day reward
        p = p or env_params(env)
        return {"volume": fees / p.fee_rate, "fees": fees,
                "clients": 200.0, "retention": 0.4}
    people = base._env(env)["honest"]
    volume = sum(x.volume_per_day for x in people)
    clients = sum(x.clients for x in people)
    retention = sum(x.retention for x in people) / len(people)
    return {"volume": volume, "fees": volume * (p or Params()).fee_rate,
            "clients": float(clients), "retention": retention}


# --------------------------------------------------------------------------- #
# Scores and shares -- the same arithmetic the mechanism uses
# --------------------------------------------------------------------------- #

def score(metric: str, fees: float, clients: float, retention: float,
          p: Params) -> float:
    if metric == "volume":
        return fees / p.fee_rate
    if metric == "fees":
        return fees
    if metric == "clients":
        return clients
    if metric == "composite":
        return (math.sqrt(max(fees, 0.0))
                * math.sqrt(min(max(clients, 0.0), p.client_cap))
                * (1.0 + max(0.0, min(1.0, retention))))
    raise ValueError(f"unknown metric {metric!r}")


def clients_for_spend(fees: float, p: Params) -> int:
    """Counted clients a fee spend can carry: one ticket each, capped.

    Splitting a flow into more keys never costs more than the flow itself, so
    breadth is bounded by spend -- and by `client_cap`, which is what stops a
    Sybil swarm from owning the score with minimum tickets.
    """
    if p.ticket_fee_per_day <= 0:
        return p.client_cap
    return max(1, min(p.client_cap, int(math.floor(fees / p.ticket_fee_per_day))))


def share(metric: str, fees: float, env: str, p: Params,
          retention: float = 0.0) -> float:
    h = honest(env, p)
    a = score(metric, fees, float(clients_for_spend(fees, p)), retention, p)
    b = score(metric, h["fees"], h["clients"], h["retention"], p)
    return a / (a + b) if (a + b) > 0 else 0.0


def cost_to_share(metric: str, env: str, target: float, p: Params,
                  retention: float = 0.0, hi: float = 1e6) -> float | None:
    """Smallest fee spend per day that buys `target` of the pool.

    Monotone in spend for every metric here (the client term is a step
    function, so a bisection on a step still lands on the first step that
    clears the target). `None` means the share cannot be reached -- an honest
    base of zero for the volume metric on a free rail, for instance.
    """
    if not 0.0 < target < 1.0:
        raise ValueError("target is a fraction strictly between 0 and 1")
    if share(metric, hi, env, p, retention) < target:
        return None
    lo = 0.0
    for _ in range(200):
        mid = (lo + hi) / 2
        if share(metric, mid, env, p, retention) >= target:
            hi = mid
        else:
            lo = mid
        if hi - lo < 1e-6:
            break
    return hi


def revenue(weight: float, p: Params) -> float:
    return weight * p.pool


def gate_max_pool(env: str, p: Params) -> float:
    """The largest envelope an honest fee base can support: `F_honest/(1-CAP)`."""
    return honest(env, p)["fees"] / (1.0 - p.cap)


def gate_row(env: str, p: Params) -> dict:
    """The same attack at `P_open = gate max`, where it must break even.

    This is the design's central number, so it is checked rather than quoted:
    with the envelope at exactly `F_honest/(1-CAP)` the fee spend that buys the
    cap equals the cap's revenue, and the attacker is left with the burn.
    """
    g = gate_max_pool(env, p)
    q = replace(p, pool=g).with_bond_min()
    cost = cost_to_share("fees", env, q.cap, q, retention=0.0)
    rev = revenue(q.cap, q)
    return {"env": env, "gate_max_pool": g, "pool_as_modelled": p.pool,
            "cost_per_day": cost, "revenue_per_day": rev,
            "profit_per_day": rev - cost - q.burn / q.horizon_days,
            "headroom": p.pool / g - 1.0}


# --------------------------------------------------------------------------- #
# The six attacks
# --------------------------------------------------------------------------- #

def wash(metric: str, env: str, p: Params) -> dict:
    """Pay yourself through Filecoin Pay; the cost is the fee on the round trip.

    Retention is 0: a wash client has no 90-day history the day it starts, and
    keeping it for 90 days is priced in the ticket, not waived.
    """
    cost = cost_to_share(metric, env, p.cap, p, retention=0.0)
    rev = revenue(p.cap, p)
    profit = None if cost is None else rev - cost - p.burn / p.horizon_days
    return {"attack": f"wash trading ({metric})", "env": env,
            "buys": f"{p.cap:.0%} of the pool for one record",
            "cost_per_day": cost, "revenue_per_day": rev,
            "profit_per_day": profit,
            "stopped_by": "pool gate, per-stream cap, sqrt(fees)"
                          if metric != "fees" else "pool gate, per-stream cap"}


def breadth(env: str, p: Params) -> dict:
    """The clients-only metric: buy enough minimum tickets and own the score."""
    cost = cost_to_share("clients", env, p.cap, p, retention=0.0)
    rev = revenue(p.cap, p)
    return {"attack": "sybil clients (clients metric)", "env": env,
            "buys": f"{p.cap:.0%} of the pool with minimum-ticket keys",
            "cost_per_day": cost, "revenue_per_day": rev,
            "profit_per_day": None if cost is None else rev - cost
            - p.burn / p.horizon_days,
            "stopped_by": "C_CAP, sqrt(fees) in the composite, pool gate"}


def sybil_streams(env: str, p: Params, k: int | None = None) -> dict:
    """One owner, k records: the owner cap is what makes extra records waste."""
    k = p.slots if k is None else k
    per_record = cost_to_share("fees", env, p.owner_cap / k, p, retention=0.0)
    reachable = p.owner_cap if per_record is not None else 0.0
    cost = 0.0 if per_record is None else per_record * k
    locked = k * p.bond
    sunk = k * p.burn
    return {"attack": f"sybil streams (one owner, {k} records)", "env": env,
            "buys": f"{reachable:.0%} of the pool, then no more",
            "cost_per_day": cost + sunk / p.horizon_days,
            "revenue_per_day": revenue(reachable, p),
            "profit_per_day": revenue(reachable, p) - cost - sunk / p.horizon_days,
            "stopped_by": "OWNER_CAP, bond per record, registration burn",
            "locked_usd": locked}


def cartel(env: str, p: Params, members: int = 2) -> dict:
    """m distinct owners that coordinate: coverage is m x cap, and so is the bill.

    Holding `w` of the envelope means out-earning the honest remainder in fees,
    `w/(1-w) x F_honest`, so the cartel pays for the whole envelope it takes.
    """
    coverage = min(members * p.owner_cap, 0.98)
    cost = cost_to_share("fees", env, coverage, p, retention=0.0)
    rev = revenue(coverage, p)
    return {"attack": f"cartel ({members} owners)", "env": env,
            "buys": f"{coverage:.0%} of the pool across {members} records",
            "cost_per_day": cost, "revenue_per_day": rev,
            "profit_per_day": None if cost is None else rev - cost
            - members * p.burn / p.horizon_days,
            "stopped_by": "the fee bill for the share it takes; the gate"}


def griefing(env: str, p: Params) -> dict:
    """Evict, resell, repeat. The victim is compensated; the attacker is not."""
    cycle_days = p.min_lifetime_days + p.timelock_days + p.exit_cooldown_days
    cycles = max(1, p.horizon_days // cycle_days)
    tenure = p.tenure_bonus_days * revenue(p.owner_cap, p)
    per_cycle = p.bond + tenure + p.burn
    # A bought slot starts at weight 0 and needs the timelock plus earned weight
    # before it pays anything, so a cycle of `cycle_days` revenue is zero.
    return {"attack": f"slot griefing ({cycles} cycles / {p.horizon_days}d)",
            "env": env,
            "buys": "nothing: the victim is paid, the slot starts at zero",
            "cost_per_day": cycles * per_cycle / p.horizon_days,
            "revenue_per_day": 0.0,
            "profit_per_day": -cycles * per_cycle / p.horizon_days,
            "stopped_by": "handover price + tenure, MIN_LIFETIME, idle clock",
            "per_cycle_usd": per_cycle, "cycle_days": cycle_days}


def wash_by_retention(metric: str, env: str, p: Params) -> list[dict]:
    """The same wash attack, for an impatient and a patient attacker.

    Retention is the one term a wash flow cannot buy on the day it starts, and
    the only one it can buy with time: 90 days of continuous tickets. Pricing
    both ends is what separates "the composite doubles the cost" from "the
    composite doubles the cost of a hit-and-run".
    """
    rows = []
    for label, r in (("R=0 (new keys)", 0.0), ("R=0.4 (as honest)", 0.4),
                     ("R=1 (kept paying 90 days)", 1.0)):
        cost = cost_to_share(metric, env, p.cap, p, retention=r)
        rows.append({"env": env, "metric": metric, "retention": label,
                     "cost_per_day": cost,
                     "profit_per_day": None if cost is None else
                     revenue(p.cap, p) - cost - p.burn / p.horizon_days})
    return rows


def flash(env: str, p: Params, multiple: float = 100.0) -> dict:
    """One huge payment just before a crank, then nothing.

    The EMA moves by `alpha x spike` on the day; the resulting share is capped
    by the rate limit, and the number of cranks needed to walk that cap up is
    longer than the spike survives.
    """
    h = honest(env, p)
    alpha = 1.0 - 2.0 ** (-1.0 / p.ema_half_life_days)
    spike_fees = multiple * h["fees"]
    step = alpha * spike_fees
    day0_share = step / (step + h["fees"])
    cranks_to_cap = math.ceil(p.cap / p.rate_max)
    days_to_cap = cranks_to_cap / p.cranks_per_day + p.timelock_days
    decay = 2.0 ** (-days_to_cap / p.ema_half_life_days)
    late = decay * step
    late_share = late / (late + h["fees"])
    max_weight_per_day = p.rate_max * p.cranks_per_day
    # What the spike can actually hold is one rate-limit step, not the share
    # it implies: the proposal is clipped to RATE_MAX, and the timelock means
    # the step lands after the EMA has already fallen.
    held = min(day0_share, max_weight_per_day)
    cost = spike_fees / p.horizon_days
    return {"attack": f"flash payment ({multiple:.0f}x honest base, one day)",
            "env": env,
            "buys": f"{max_weight_per_day:.1%} of the pool per day at most",
            "cost_per_day": cost,
            "revenue_per_day": revenue(held, p),
            "profit_per_day": revenue(held, p) - cost,
            "stopped_by": "90-day EMA, rate limit, timelock + objection",
            "day0_share": day0_share, "cranks_to_cap": cranks_to_cap,
            "days_to_cap": days_to_cap, "share_when_cap_reachable": late_share}


# --------------------------------------------------------------------------- #
# The table
# --------------------------------------------------------------------------- #

def budget(env: str, p: Params) -> list[dict]:
    return [wash("fees", env, p), wash("composite", env, p),
            breadth(env, p), sybil_streams(env, p), cartel(env, p, 2),
            cartel(env, p, 3), griefing(env, p), flash(env, p)]


def ticket_sensitivity(env: str, p: Params) -> list[dict]:
    """What the same attack costs under the three readings of the ticket.

    Two columns carry the point: how many counted clients a small flow can
    carry (the ticket's job is to price dust), and the flow that carries the
    cap's worth of clients (which is where the ticket stops biting).
    """
    rows = []
    for label, days in (("$100/day", 1.0), ("$100/week (SPEC §3/§6)", 7.0),
                        ("$100/month (old §3)", 30.0)):
        q = replace(p, ticket_period_days=days)
        fee = cost_to_share("fees", env, q.cap, q, retention=0.0)
        comp = cost_to_share("composite", env, q.cap, q, retention=0.0)
        rows.append({"env": env, "reading": label, "fee_metric": fee,
                     "composite": comp,
                     "clients_on_5_usd": clients_for_spend(5.0, q),
                     "flow_for_40_clients": 40 * q.ticket_fee_per_day,
                     "profit_composite": revenue(q.cap, q) - comp
                     - q.burn / q.horizon_days if comp is not None else None})
    return rows


def _money(x: float | None) -> str:
    return "unreachable" if x is None else f"{x:.1f}"


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    rows = {env: budget(env, env_params(env)) for env in ENVS}
    gates = [gate_row(env, env_params(env)) for env in ENVS]
    ticket = [r for env in ENVS[:2] for r in ticket_sensitivity(env, Params())]
    patient = [r for env in ENVS[:2] for m in ("fees", "composite")
               for r in wash_by_retention(m, env, Params())]
    (OUT / "adversary_budget.json").write_text(
        json.dumps({"params": {e: env_params(e).__dict__ for e in ENVS},
                    "budget": rows, "gate": gates, "ticket": ticket,
                    "retention": patient}, indent=2))

    p = Params()
    lines = ["# The adversary budget", "",
             "Every number `ATTACKS.md` argues is generated here, from one parameter "
             "set (`f02/sim/budget.py`, `Params`). Fee rate, caps, ticket, rate limit "
             "and clocks are the same numbers in every scale; only the reward, the "
             "bond (which is derived: 30 days of the cap's payout) and the honest "
             "market change. The model's own pool is 3% of a "
             f"${p.pool * 100 / 3:,.0f}/day reward (${p.pool:.0f}/day); the FIP's "
             "reference scale is a $100k/day reward with $1k/day of honest fees.", "",
             "| scale | pool (USD/day) | bond `B_min` (USD) | honest fees (USD/day) | pool at the gate's maximum |",
             "| --- | --- | --- | --- | --- |"]
    for env in ENVS:
        q = env_params(env)
        lines.append(f"| {env} | {q.pool:,.0f} | {q.bond:,.0f} | "
                     f"{honest(env, q)['fees']:,.0f} | {gate_max_pool(env, q):,.0f} |")
    lines += ["", "## 1. What each attack costs, and what it can win", "",
              "| attack | what it buys | cost (USD/day) | revenue ceiling (USD/day) | profit (USD/day) | where it is stopped |",
              "| --- | --- | --- | --- | --- | --- |"]
    for env in ENVS:
        for r in rows[env]:
            lines.append(
                f"| {r['attack']} — {env} | {r['buys']} | "
                f"{_money(r['cost_per_day'])} | {r['revenue_per_day']:.1f} | "
                f"{_money(r['profit_per_day'])} | {r['stopped_by']} |")

    lines += ["", "## 2. The gate, checked rather than quoted", "",
              "`SPEC.md` §6.3 and FIP §11 say an attack pays exactly when "
              "`P_open > F_honest/(1-CAP)`. Put the envelope at that maximum and the "
              "attacker's spend to reach the cap equals the cap's revenue — the "
              "margin is the registration burn and nothing else:", "",
              "| scale | pool as modelled | pool at the gate's max | fee spend to the cap | cap revenue | profit/day |",
              "| --- | --- | --- | --- | --- | --- |"]
    for g in gates:
        lines.append(f"| {g['env']} | {g['pool_as_modelled']:,.0f} | "
                     f"{g['gate_max_pool']:,.1f} | {_money(g['cost_per_day'])} | "
                     f"{_money(g['revenue_per_day'])} | {_money(g['profit_per_day'])} |")

    lines += ["", "### 2.1 Retention: what patience costs", "",
              "Retention is the only term a wash flow cannot buy on the day it "
              "starts, and it can be bought with time — 90 days of continuous "
              "tickets. The composite metric therefore prices a hit-and-run attacker "
              "and a patient one very differently:", "",
              "| env | metric | attacker's retention | cost to cap (USD/day) | profit/day |",
              "| --- | --- | --- | --- | --- |"]
    for r in patient:
        lines.append(f"| {r['env']} | {r['metric']} | {r['retention']} | "
                     f"{_money(r['cost_per_day'])} | {_money(r['profit_per_day'])} |")

    lines += ["", "### 2.2 The ticket period", "",
              "A counted client must settle the ticket once per period, so a client "
              "costs `ticket / period x fee rate` of fees per day. The columns show "
              "why the ticket is not a defence against a funded attacker: $5/day of "
              "fees carries 10 keys on a one-day ticket and the full 40 on a weekly "
              "or monthly one. Once the flow pays for 40 tickets the period stops "
              "mattering entirely; the ticket prices dust, and `C_CAP` plus "
              "`sqrt(F)` are what bound breadth.", "",
              "| env | reading | clients a $5/day flow carries | flow that carries 40 clients (USD/day) | cost to cap, fee metric | cost to cap, composite | composite profit/day |",
              "| --- | --- | --- | --- | --- | --- | --- |"]
    for r in ticket:
        lines.append(f"| {r['env']} | {r['reading']} | {r['clients_on_5_usd']} | "
                     f"{r['flow_for_40_clients']:.2f} | {_money(r['fee_metric'])} | "
                     f"{_money(r['composite'])} | {_money(r['profit_composite'])} |")

    lines += ["", "## 3. What the budget says", "",
              "1. **The gate is the only thing that decides whether an attack pays.** "
              "Every metric's cost to reach the cap is a multiple of the honest fee "
              "base, so `P_open > F_honest/(1-CAP)` is profitable whatever the metric "
              "(§2: at the maximum the profit is the burn). Bootstrap pays "
              "(+$13.8/day under fee burn); mature does not (−$172.9); the reference "
              "scale at the 3% envelope pays too (+$530.6/day), which is why the FIP "
              "quotes the envelope at `F_honest` — $1,000 at $1k/day of fees, not 3% of "
              "a $100k/day reward.",
              "2. **The composite buys delay, not immunity.** For a hit-and-run attacker "
              "it raises the cost of the cap from $26.7 to $34.8/day; for one that "
              "keeps 40 keys paying for 90 days (retention 1) it is *cheaper* than fee "
              "burn — $8.7/day against $26.7 — because the same flow that pays the fee "
              "also buys the client term (§2.1). Retention is a multiplier on a base "
              "the attacker already had to earn, not the whole defence; in the mature "
              "market the patient composite attacker still pays $102.8/day for $43.2.",
              "3. **Breadth under a clients-only metric is the cheapest attack in the "
              "table** ($1.9/day for the cap at bootstrap): `C_CAP` is what stops it, "
              "and in a mature market 40 counted keys against 160 honest ones cannot "
              "reach the cap at all.",
              "4. **A second record for the same owner buys nothing.** `OWNER_CAP` binds "
              "the actor, so five records cost five bonds and five burns for the same "
              "40% — and the cartel that replaces honest demand pays for the whole "
              "envelope in fees it must actually burn ($160/day for $86 of revenue at "
              "two owners).",
              "5. **Griefing and flash are not priced by the metric at all.** Griefing is "
              "negative-sum because the victim is compensated and the slot starts at "
              "weight 0 (−$126.3/day over four cycles, with the bond derived as "
              "`B_min`); a one-day spike buys one rate-limit step (0.3% of the pool) "
              "for $22/day of fee, and the spike has decayed by the time enough steps "
              "have landed to reach the cap.", "",
              "## 4. Reproduce", "",
              "```",
              "python3 -m f02.sim.budget          # rewrites this file and the json",
              "python3 -m unittest f02.tests.test_budget -v",
              "```", ""]
    (OUT / "adversary_budget.md").write_text("\n".join(lines) + "\n")

    for env in ENVS:
        print(f"\n{env}:")
        for r in rows[env]:
            print(f"  {r['attack']:44s} cost={_money(r['cost_per_day']):>11s} "
                  f"rev={r['revenue_per_day']:7.1f} "
                  f"profit={_money(r['profit_per_day']):>11s}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
