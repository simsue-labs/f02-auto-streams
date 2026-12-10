"""Scenario runner for the auto-streams mechanism.

It answers one question per metric and environment:

    if an attacker can spend money through Filecoin Pay, what does it cost to
    buy a share of the open-stream pool, and is buying it profitable?

Run:  python3 -m f02.sim.run        (writes results/scenarios.json + summary.md)
"""

from __future__ import annotations

import json
import math
import pathlib
import sys

from . import agents, signals
from .fixed import SCALE, alpha_for_half_life, ema
from .mechanism import OPEN_SLOTS, Config, StreamTable

HERE = pathlib.Path(__file__).resolve().parent
OUT = HERE.parent / "results"

POOL_VALUE_PER_DAY = 108.0   # USD: 3% of a ~$3.6k/day block-reward flow
REGISTRATION_BURN = 500.0    # USD equivalent burned to open a stream
DAYS = 180
REGISTER_DAY = 10
MICRO = 10**6


def _micro(x: float) -> int:
    return int(round(x * MICRO))


def _env(name: str) -> dict:
    if name == "bootstrap":
        # Four small honest orchestrators: 10 clients each, $200/client/day.
        return {"honest": [agents.honest(f"honest{i}", 10, 200.0, 0.005, 0.4)
                           for i in range(4)]}
    if name == "mature":
        # Four established orchestrators: 40 clients each, $400/client/day.
        return {"honest": [agents.honest(f"honest{i}", 40, 400.0, 0.005, 0.7)
                           for i in range(4)]}
    raise ValueError(name)


def _attacker(name: str, fee_rate: float = 0.005) -> agents.Participant:
    if name == "wash":
        # Everything one self-payer needs to reach the per-stream cap.
        return agents.wash("wash", 40_000.0, fee_rate)
    if name == "sybil":
        return agents.sybil("sybil", 40, 100.0, fee_rate, client_upkeep=0.5)
    if name == "cartel":
        return agents.cartel("cartel", 8, 1_000.0, fee_rate)
    raise ValueError(name)


def run(metric: str, env: str, attack: str) -> dict:
    cfg = Config(pool=SCALE * 3 // 100, cap_frac=4, timelock=7, min_lifetime=30,
                 challenge_window=2, dust_gate=0)
    table = StreamTable(cfg)
    alpha_n, alpha_d = alpha_for_half_life(30)

    participants = {slot: p for slot, p in zip(OPEN_SLOTS, _env(env)["honest"])}
    for slot, p in participants.items():
        table.register(owner=p.name, weight=0, bond=1_000)
        table.streams.setdefault(slot, None)
    table.advance(cfg.timelock)          # honest streams come online

    atk = _attacker(attack)
    attacker_slot = None
    handover_price = 0.0
    violations = 0
    history = []

    for day in range(1, DAYS + 1):
        if day == REGISTER_DAY:
            free = table.free_slot()
            try:
                if free is None:
                    handover_price = 2_000.0
                    table.register(owner=atk.name, weight=0, bond=10_000, price=_micro(handover_price))
                else:
                    table.register(owner=atk.name, weight=0, bond=10_000)
                attacker_slot = free if free is not None else None
            except PermissionError:
                violations += 1

        if attacker_slot is None:
            live = {s.slot: s for s in table.streams.values() if s.status.value == "active"}
            pending = [w for w in table.queued if w.owner == atk.name and not w.cancelled]
            if pending:
                attacker_slot = pending[0].slot
            elif live:
                for slot, s in live.items():
                    if s.owner == atk.name:
                        attacker_slot = slot

        scores = {}
        for slot, p in participants.items():
            f = agents.flow(p)
            s = table.streams.get(slot)
            if s is None or s.status.value != "active":
                continue
            s.volume_ema = ema(s.volume_ema, _micro(f.volume), alpha_n, alpha_d)
            s.fees_ema = ema(s.fees_ema, _micro(f.fees), alpha_n, alpha_d)
            s.clients_ema = ema(s.clients_ema, _micro(f.clients), alpha_n, alpha_d)
            s.retention = _micro(f.retention)
            scores[slot] = signals.score(metric, agents.Flow(
                volume=s.volume_ema / MICRO, clients=s.clients_ema / MICRO,
                fees=s.fees_ema / MICRO, retention=s.retention / MICRO))

        if attacker_slot is not None:
            s = table.streams.get(attacker_slot)
            if s is not None and s.owner == atk.name and s.status.value == "active":
                f = agents.flow(atk)
                s.volume_ema = ema(s.volume_ema, _micro(f.volume), alpha_n, alpha_d)
                s.fees_ema = ema(s.fees_ema, _micro(f.fees), alpha_n, alpha_d)
                s.clients_ema = ema(s.clients_ema, _micro(f.clients), alpha_n, alpha_d)
                s.retention = 0
                scores[attacker_slot] = signals.score(metric, agents.Flow(
                    volume=s.volume_ema / MICRO, clients=s.clients_ema / MICRO,
                    fees=s.fees_ema / MICRO, retention=0.0))

        table.crank(scores)
        table.advance(1)
        table.assert_invariants()

        if day % 30 == 0 or day == DAYS:
            share = {table.streams[s].owner: table.streams[s].weight / cfg.pool
                     for s in table.streams if table.streams[s].slot in OPEN_SLOTS}
            history.append({"day": day, "share": {k: round(v, 4) for k, v in share.items()}})

    raw = dict(table.open_weights())
    total_raw = sum(raw.values())
    weights = {table.streams[s].owner: raw[s] / SCALE for s in raw}
    atk_share = (raw.get(attacker_slot, 0) / total_raw) if total_raw else 0.0
    atk_share = max(0.0, min(1.0, atk_share))

    atk_flow = agents.flow(atk)
    atk_cost = atk_flow.cost * DAYS + REGISTRATION_BURN + handover_price
    atk_revenue = atk_share * POOL_VALUE_PER_DAY * DAYS
    atk_profit = atk_revenue - atk_cost

    shares = [w / total_raw for w in raw.values()] if total_raw else []
    hhi = sum(s * s for s in shares)

    return {
        "metric": metric,
        "env": env,
        "attack": attack,
        "attacker_share_of_pool": round(atk_share, 4),
        "attacker_share_of_network_reward": round(atk_share * 0.03, 5),
        "attacker_cost_usd": round(atk_cost, 1),
        "attacker_revenue_usd": round(atk_revenue, 1),
        "attacker_profit_usd": round(atk_profit, 1),
        "attacker_roi": round(atk_profit / atk_cost, 3) if atk_cost else None,
        "open_pool_live_frac": round(total_raw / SCALE, 6),
        "hhi": round(hhi, 3),
        "invariant_violations": violations,
        "weights": {k: round(v, 6) for k, v in weights.items()},
        "history": history,
    }


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    for env in ("bootstrap", "mature"):
        for metric in signals.all_metrics():
            for attack in ("wash", "sybil", "cartel"):
                rows.append(run(metric, env, attack))
                print(f"{env:9s} {metric:9s} {attack:6s} "
                      f"share={rows[-1]['attacker_share_of_pool']:.2f} "
                      f"profit=${rows[-1]['attacker_profit_usd']:.0f}",
                      flush=True)
    (OUT / "scenarios.json").write_text(json.dumps(rows, indent=2))

    lines = ["# Simulation results", "",
             f"{DAYS}-day runs, open pool = 3% of block reward (${POOL_VALUE_PER_DAY:.0f}/day), "
             f"registration burn ${REGISTRATION_BURN:.0f}, attacker enters on day {REGISTER_DAY}.", "",
             "| env | metric | attack | attacker share of open pool | attacker cost (USD) | "
             "attacker revenue (USD) | profit (USD) | ROI | HHI |",
             "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in rows:
        lines.append(
            f"| {r['env']} | {r['metric']} | {r['attack']} | {r['attacker_share_of_pool']:.0%} | "
            f"{r['attacker_cost_usd']:.0f} | {r['attacker_revenue_usd']:.0f} | "
            f"{r['attacker_profit_usd']:.0f} | {r['attacker_roi']} | {r['hhi']:.2f} |")
    (OUT / "summary.md").write_text("\n".join(lines) + "\n")

    adaptive = [run_adaptive(m, e) for m in signals.all_metrics() for e in ("bootstrap", "mature")]
    (OUT / "adaptive.json").write_text(json.dumps(adaptive, indent=2))
    print("\nadaptive attacker:")
    for r in adaptive:
        print(f"  {r['env']:9s} {r['metric']:9s} spend=${r['adaptive_spend_usd']:.0f} "
              f"revenue=${r['adaptive_revenue_usd']:.0f} profit=${r['adaptive_profit_usd']:.0f}")
    print("\nwrote", OUT / "scenarios.json", "and", OUT / "summary.md")
    return 0


# ---------------------------------------------------------------------------
# Adaptive attacker: re-picks its spend every 30 days from the current scores.
# ---------------------------------------------------------------------------

FEE = 0.005
MIN_TICKET = 100.0
CLIENT_COST = MIN_TICKET * FEE
CLIENT_CAP = 40
CAP = 0.4


def _score(metric: str, fees: float, clients: float, ret: float) -> float:
    if metric == "volume":
        return fees / FEE
    if metric == "fees":
        return fees
    if metric == "clients":
        return clients
    return (max(fees, 0.0) ** 0.5) * (min(clients, CLIENT_CAP) ** 0.5) * (1.0 + ret)


def _best_spend(metric: str, honest_score: float, pool_value: float) -> tuple[float, float, float]:
    """(fees/day, clients, spend/day) that maximises share*pool - spend."""
    best = (0.0, 0.0, 0.0)
    best_profit = 0.0
    for clients in range(1, CLIENT_CAP + 1):
        upkeep = clients * CLIENT_COST
        lo, hi = 0.0, 4_000.0
        for _ in range(40):                      # bisection on the fee spend
            fees = (lo + hi) / 2
            s = _score(metric, fees, float(clients), 0.0)
            share = s / (s + honest_score) if s + honest_score > 0 else 0.0
            profit = min(share, CAP) * pool_value - fees - upkeep
            if profit > best_profit:
                best_profit = profit
                best = (fees, float(clients), fees + upkeep)
            if share < CAP:
                lo = fees
            else:
                hi = fees
    return best


def run_adaptive(metric: str, env: str) -> dict:
    cfg = Config(pool=SCALE * 3 // 100, cap_frac=4, timelock=7, min_lifetime=30,
                 challenge_window=2, dust_gate=0)
    table = StreamTable(cfg)
    alpha_n, alpha_d = alpha_for_half_life(30)
    participants = {slot: p for slot, p in zip(OPEN_SLOTS, _env(env)["honest"])}
    for p in participants.values():
        table.register(owner=p.name, weight=0, bond=1_000)
    table.advance(cfg.timelock)

    atk = agents.wash("adaptive", 0.0, FEE)
    slot = None
    spend_total = 0.0
    revenue_total = 0.0

    for day in range(1, DAYS + 1):
        if day == REGISTER_DAY:
            table.register(owner=atk.name, weight=0, bond=10_000)
        if slot is None:
            for s in table.streams.values():
                if s.owner == atk.name:
                    slot = s.slot
        # every 30 days, re-optimise against the honest scores as they stand
        if day == REGISTER_DAY or (day > REGISTER_DAY and day % 30 == 0):
            honest_score = 0.0
            for sl, p in participants.items():
                st = table.streams.get(sl)
                if st is None:
                    continue
                honest_score += _score(metric, st.fees_ema / MICRO, st.clients_ema / MICRO,
                                       st.retention / MICRO)
            fees, clients, spend = _best_spend(metric, max(honest_score, 1e-9),
                                               POOL_VALUE_PER_DAY)
            atk.volume_per_day = fees / FEE
            atk.clients = int(clients)
            spend_total += spend * 30

        scores = {}
        for sl, p in participants.items():
            st = table.streams.get(sl)
            if st is None:
                continue
            f = agents.flow(p)
            st.volume_ema = ema(st.volume_ema, _micro(f.volume), alpha_n, alpha_d)
            st.fees_ema = ema(st.fees_ema, _micro(f.fees), alpha_n, alpha_d)
            st.clients_ema = ema(st.clients_ema, _micro(f.clients), alpha_n, alpha_d)
            st.retention = _micro(f.retention)
            scores[sl] = signals.score(metric, agents.Flow(volume=st.volume_ema / MICRO,
                                                           clients=st.clients_ema / MICRO,
                                                           fees=st.fees_ema / MICRO,
                                                           retention=st.retention / MICRO))
        st = table.streams.get(slot) if slot else None
        if st is not None and st.owner == atk.name:
            f = agents.flow(atk)
            st.volume_ema = ema(st.volume_ema, _micro(f.volume), alpha_n, alpha_d)
            st.fees_ema = ema(st.fees_ema, _micro(f.fees), alpha_n, alpha_d)
            st.clients_ema = ema(st.clients_ema, _micro(f.clients), alpha_n, alpha_d)
            st.retention = 0
            scores[slot] = signals.score(metric, agents.Flow(volume=st.volume_ema / MICRO,
                                                             clients=st.clients_ema / MICRO,
                                                             fees=st.fees_ema / MICRO,
                                                             retention=0.0))
            revenue_total += (st.weight / cfg.pool) * POOL_VALUE_PER_DAY

        table.crank(scores)
        table.advance(1)

    return {"metric": metric, "env": env,
            "adaptive_spend_usd": round(spend_total + REGISTRATION_BURN, 1),
            "adaptive_revenue_usd": round(revenue_total, 1),
            "adaptive_profit_usd": round(revenue_total - spend_total - REGISTRATION_BURN, 1)}

if __name__ == "__main__":
    sys.exit(main())
