"""What does a share of the open pool cost under each candidate metric?

`run.py` fixes an attacker's flow and reports the share it ends up with. That
answers "does this metric reward the same spend equally", which turns out to be
the wrong question -- and the answer is itself a finding:

    every flow pays the same network fee rate, so a share of gross volume and
    a share of fees are the same share. A fee-burn metric is NOT a stronger
    metric than FPV while the fee rate is uniform. It only separates from
    volume where some volume pays no fee (waived rails, free tiers, operator
    fee waivers), and there it is strictly better because that volume buys
    nothing.

This module scans spend and reports the cheapest way to the per-stream cap for
each metric, including the "free rail" case. The number that decides whether an
attack pays is

    cost_to_cap  vs  cap * pool_value_per_day

Run: python3 -m f02.sim.optimal
"""

from __future__ import annotations

import json
import pathlib
import sys

from . import run as base
from . import signals

OUT = pathlib.Path(__file__).resolve().parent.parent / "results"
FEE_RATE = 0.005
MIN_TICKET = 100.0
CLIENT_COST = MIN_TICKET * FEE_RATE
CLIENT_CAP = 40
CAP = 0.4


def honest(env: str) -> tuple[float, float, float, float]:
    ps = base._env(env)["honest"]
    vol = sum(p.volume_per_day for p in ps)
    fees = vol * FEE_RATE
    clients = sum(p.clients for p in ps)
    retention = sum(p.retention for p in ps) / len(ps)
    return vol, fees, clients, retention


def score(metric: str, vol: float, fees: float, clients: float, ret: float) -> float:
    return signals.score(metric, base.agents.Flow(volume=vol, fees=fees,
                                                 clients=clients,
                                                 retention=ret)) / 1e6


def attack_flow(metric: str, spend: float, free_frac: float) -> tuple[float, float, float]:
    """(volume, fees, clients) bought by `spend` USD/day."""
    if metric == "volume":
        paid_volume = spend / FEE_RATE if free_frac < 1 else float("inf")
        return paid_volume / max(1e-9, (1 - free_frac)), spend, 1.0
    if metric == "fees":
        # volume settled on a free rail costs nothing and earns nothing here
        return spend / FEE_RATE, spend, 1.0
    if metric == "clients":
        clients = spend / CLIENT_COST
        return clients * MIN_TICKET, spend, clients
    raise ValueError(metric)


def scan(metric: str, env: str, free_frac: float = 0.0) -> dict:
    h_vol, h_fees, h_clients, h_ret = honest(env)
    h_score = score(metric, h_vol, h_fees, h_clients, h_ret)
    if metric == "volume" and free_frac >= 1.0:
        return {"env": env, "metric": metric, "free_rail_frac": free_frac,
                "honest_fees_per_day": round(h_fees, 1), "honest_score": round(h_score, 1),
                "cost_to_cap": 0.0, "revenue_at_cap": round(CAP * base.POOL_VALUE_PER_DAY, 1),
                "best_spend": 0.0, "best_share": 1.0,
                "best_profit_per_day": round(CAP * base.POOL_VALUE_PER_DAY
                                             - base.REGISTRATION_BURN / base.DAYS, 2)}
    pool_value = base.POOL_VALUE_PER_DAY

    def share_for(spend: float, vol: float, fees: float, clients: float) -> float:
        a = score(metric, vol, fees, clients, 0.0)
        return a / (a + h_score) if (a + h_score) > 0 else 0.0

    best = {"profit": -1e18, "spend": 0.0, "share": 0.0}
    cost_cap = None
    s = 0.0
    while s <= 5_000:
        if metric == "composite":
            for clients in range(1, CLIENT_CAP + 1):
                upkeep = clients * CLIENT_COST
                fees = max(0.0, s - upkeep)
                sh = share_for(s, fees / FEE_RATE, fees, float(clients))
                profit = min(sh, CAP) * pool_value - s - base.REGISTRATION_BURN / base.DAYS
                if profit > best["profit"]:
                    best = {"profit": profit, "spend": s, "share": sh}
                if sh >= CAP and cost_cap is None:
                    cost_cap = s
        else:
            vol, fees, clients = attack_flow(metric, s, free_frac)
            sh = share_for(s, vol, fees, clients)
            profit = min(sh, CAP) * pool_value - s - base.REGISTRATION_BURN / base.DAYS
            if profit > best["profit"]:
                best = {"profit": profit, "spend": s, "share": sh}
            if sh >= CAP and cost_cap is None:
                cost_cap = s
        if cost_cap is not None and s > best["spend"] + 50:
            break
        s += 0.5

    return {
        "env": env,
        "metric": metric,
        "free_rail_frac": free_frac,
        "honest_fees_per_day": round(h_fees, 1),
        "honest_score": round(h_score, 1),
        "cost_to_cap": cost_cap,
        "revenue_at_cap": round(CAP * pool_value, 1),
        "best_spend": round(best["spend"], 1),
        "best_share": round(best["share"], 3),
        "best_profit_per_day": round(best["profit"], 2),
    }


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    for env in ("bootstrap", "mature"):
        for metric in signals.all_metrics():
            rows.append(scan(metric, env))
    for env in ("bootstrap", "mature"):
        rows.append(scan("volume", env, free_frac=1.0))     # unpayable rail
        rows.append(scan("fees", env, free_frac=1.0))
    (OUT / "optimal.json").write_text(json.dumps(rows, indent=2))

    lines = ["# Cheapest path to the per-stream cap", "",
             f"Pool value ${base.POOL_VALUE_PER_DAY:.0f}/day, per-stream cap {CAP:.0%}, "
             f"fee rate {FEE_RATE:.1%}, minimum ticket ${MIN_TICKET:.0f}.", "",
             "| env | metric | free rail | cost to reach cap (USD/day) | revenue at cap (USD/day) | best profit/day |",
             "| --- | --- | --- | --- | --- | --- |"]
    for r in rows:
        cost = "unreachable" if r["cost_to_cap"] is None else f"{r['cost_to_cap']:.1f}"
        lines.append(f"| {r['env']} | {r['metric']} | {r['free_rail_frac']:.0%} | {cost} | "
                     f"{r['revenue_at_cap']:.1f} | {r['best_profit_per_day']:.2f} |")
    (OUT / "optimal.md").write_text("\n".join(lines) + "\n")
    for r in rows:
        print(f"{r['env']:9s} {r['metric']:9s} free={r['free_rail_frac']:.0%} "
              f"cost_cap={r['cost_to_cap']} best_profit={r['best_profit_per_day']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
