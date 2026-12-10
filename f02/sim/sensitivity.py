"""Sensitivity of the attack economics to the five parameters a reviewer will
argue about: the network fee rate, the minimum ticket, the client cap, the
per-stream cap and the size of the open pool.

For each combination the module computes, for the composite metric,

    cost_to_cap        cheapest daily spend that reaches the per-stream cap
    break_even_pool    the largest P_open at which that attack still loses money

and writes them to `results/sensitivity.csv` / `.md`. The break-even pool is the
number governance actually needs: if `P_open` stays under it, a wash attacker at
the cap earns less than it spends.

Run: python3 -m f02.sim.sensitivity
"""

from __future__ import annotations

import csv
import itertools
import pathlib
import sys

OUT = pathlib.Path(__file__).resolve().parent.parent / "results"
FEE_RATES = (0.0025, 0.005, 0.01, 0.02)
TICKETS = (50.0, 100.0, 250.0, 500.0)
CLIENT_CAPS = (10, 40, 100)
STREAM_CAPS = (0.2, 0.3, 0.4, 0.5)


def honest_score(fees: float, clients: float, retention: float, client_cap: int) -> float:
    return (fees ** 0.5) * (min(clients, client_cap) ** 0.5) * (1.0 + retention)


def composite_score(fees: float, clients: float, client_cap: int) -> float:
    return (fees ** 0.5) * (min(clients, client_cap) ** 0.5)


def cost_to_cap(honest_fees: float, honest_clients: float, retention: float,
                fee_rate: float, ticket: float, client_cap: int,
                stream_cap: int) -> tuple[float | None, float]:
    """Cheapest spend/day to reach `stream_cap` of the pool, and the score ratio."""
    h = honest_score(honest_fees, honest_clients, retention, client_cap)
    need = (stream_cap / (1 - stream_cap)) * h     # attacker score needed
    client_cost = ticket * fee_rate                # fee a counted client generates
    best = None
    for clients in range(1, client_cap + 1):
        upkeep = clients * client_cost
        # solve sqrt(fees)*sqrt(clients) = need  ->  fees = need^2 / clients
        fees = (need ** 2) / clients
        spend = fees + upkeep
        if best is None or spend < best:
            best = spend
    return best, h


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    for fee_rate, ticket, client_cap, stream_cap in itertools.product(
            FEE_RATES, TICKETS, CLIENT_CAPS, STREAM_CAPS):
        # Reference environment: $40/day honest fees, 40 clients, 0.4 retention.
        honest_fees, honest_clients, retention = 40.0, 40.0, 0.4
        cost, _ = cost_to_cap(honest_fees, honest_clients, retention,
                              fee_rate, ticket, client_cap, stream_cap)
        if cost is None:
            break_even = 0.0
        else:
            break_even = cost / stream_cap    # pool value where profit = 0
        rows.append({
            "fee_rate": fee_rate, "min_ticket_usd": ticket,
            "client_cap": client_cap, "stream_cap": stream_cap,
            "cost_to_cap_usd_day": round(cost, 1) if cost else None,
            "revenue_at_cap_usd_day_if_pool_108": round(stream_cap * 108.0, 1),
            "break_even_pool_usd_day": round(break_even, 1),
        })

    with open(OUT / "sensitivity.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    # Markdown: the break-even pool for the recommended baseline, plus the
    # extremes of each parameter with the others held at the baseline.
    base = dict(fee_rate=0.005, min_ticket_usd=100.0, client_cap=40, stream_cap=0.4)
    lines = ["# Sensitivity of the break-even pool", "",
             "Reference environment: $40/day honest fees, 40 paying clients, "
             "0.4 retention, composite metric. `break_even_pool` is the largest "
             "open-pool value at which reaching the per-stream cap is unprofitable.", ""]
    for key, values in (("fee_rate", FEE_RATES), ("min_ticket_usd", TICKETS),
                        ("client_cap", CLIENT_CAPS), ("stream_cap", STREAM_CAPS)):
        lines.append(f"## {key}")
        lines.append("")
        lines.append("| value | cost to cap (USD/day) | break-even pool (USD/day) |")
        lines.append("| --- | --- | --- |")
        for v in values:
            q = dict(base)
            q[key] = v
            cost, _ = cost_to_cap(40.0, 40.0, 0.4, q["fee_rate"], q["min_ticket_usd"],
                                  q["client_cap"], q["stream_cap"])
            be = (cost / q["stream_cap"]) if cost else 0.0
            lines.append(f"| {v} | {('%.1f' % cost) if cost else 'unreachable'} | {be:.1f} |")
        lines.append("")
    (OUT / "sensitivity.md").write_text("\n".join(lines) + "\n")
    print(f"{len(rows)} rows -> {OUT/'sensitivity.csv'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
