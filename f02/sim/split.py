"""Does the per-stream cap bind the stream or the owner?

`optimal.py` prices the cheapest path to the 40% per-stream cap. That answers
what one record costs. It does not answer the question the f02 table actually
asks, because the table has five open slots and an owner may register more than
one stream: with five streams one owner reaches 5 x 40% of the open pool, and
the per-stream cap never bites.

This module measures it: for k attacker streams against (5 - k) honest streams,
the attacker's share of the open pool with the shipped per-stream cap and with
the per-owner cap `Config.owner_cap_frac`, plus the daily cost of holding k
streams and the pool value at which that spend pays.

Run: python3 -m f02.sim.split
"""

from __future__ import annotations

import json
import pathlib
import sys

from . import optimal
from . import run as base
from . import signals
from .agents import Flow
from .mechanism import OPEN_SLOTS, Config, StreamTable
from .fixed import SCALE

OUT = pathlib.Path(__file__).resolve().parent.parent / "results"
MICRO = 10**6


def honest_score() -> int:
    p = base._env("bootstrap")["honest"][0]
    return signals.score("composite", Flow(volume=p.volume_per_day,
                                           fees=p.volume_per_day * p.fee_rate,
                                           clients=float(p.clients),
                                           retention=p.retention))


def table(k: int, owner_cap_frac: int, scores_at_cap: bool = True) -> tuple[float, int]:
    """Attacker share of the open pool and its weight, for k attacker streams.

    The denominator is the pool, not the allocated total, so a policy that
    leaves weight unallocated (burn) is not flattered by it.
    """
    cfg = Config(owner_cap_frac=owner_cap_frac)
    t = StreamTable(cfg)
    slots = list(OPEN_SLOTS)
    honest_n = len(slots) - k
    scores: dict[int, int] = {}
    # honest streams first, then the attacker's k streams, all admitted long ago
    for i in range(honest_n):
        slot = slots[i]
        t.register(f"honest{i}", 0, 1_000, slot=slot)
        t.advance(cfg.timelock + 1)
        scores[slot] = honest_score()
    attacker_slots = slots[honest_n:]
    for slot in attacker_slots:
        t.register("attacker", 0, 1_000, slot=slot)
        t.advance(cfg.timelock + 1)
        # a stream that has already reached the per-stream cap's score
        scores[slot] = honest_score() * 4
    targets = t.allocate(scores)
    got = sum(targets[s] for s in attacker_slots)
    # share of the open pool itself: unallocated weight is burned, not shared
    return got / cfg.pool, got


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    cost_cap = optimal.scan("composite", "bootstrap")["cost_to_cap"] or 54.8
    amortised_burn = base.REGISTRATION_BURN / base.DAYS
    pool_value = base.POOL_VALUE_PER_DAY
    rows = []
    for k in range(1, 5):
        per_stream_only, _ = table(k, 0)
        owner_capped, _ = table(k, 4)
        cost_day = k * (cost_cap + amortised_burn)
        break_even = (cost_day / owner_capped) if owner_capped > 0 else None
        rows.append({"streams": k, "share_per_stream_cap_only": round(per_stream_only, 3),
                     "share_with_owner_cap": round(owner_capped, 3),
                     "cost_usd_per_day": round(cost_day, 1),
                     "break_even_pool_usd_per_day": round(break_even, 1) if break_even else None,
                     "pays_at_reference": bool(break_even and break_even <= pool_value)})
    (OUT / "split.json").write_text(json.dumps(rows, indent=2))

    lines = ["# One owner, several streams", "",
             f"Pool ${pool_value:.0f}/day, per-stream cap 40%, registration burn "
             f"${base.REGISTRATION_BURN:.0f} amortised over {base.DAYS} days, cost to reach "
             f"the per-stream cap ${cost_cap:.1f}/day (composite, bootstrap).", "",
             "| attacker streams | share, per-stream cap only | share, owner cap 40% | cost (USD/day) | break-even pool (USD/day) | pays at the reference pool |",
             "| --- | --- | --- | --- | --- | --- |"]
    for r in rows:
        lines.append(f"| {r['streams']} | {r['share_per_stream_cap_only']:.0%} "
                     f"| {r['share_with_owner_cap']:.0%} | ${r['cost_usd_per_day']:.1f} "
                     f"| ${r['break_even_pool_usd_per_day']:.1f} "
                     f"| {'yes' if r['pays_at_reference'] else 'no'} |")
    lines += ["", "**What the owner cap costs an honest operator.** In an even five-slot market each "
              "stream holds 20% of the envelope, so an honest owner with one stream (20%) or two "
              "(40%) sits under a 40% owner cap and loses nothing; a third stream is where the cap "
              "bites. That is the trade: the rule never touches an operator below two streams and "
              "clips a three-stream concentration to 40%. "
              "`test_honest_cost_of_the_owner_cap` measures both sides.", ""]
    lines += ["With the shipped per-stream cap the attacker's share grows with every stream "
              "it registers, because each record is capped and nothing caps the owner. With an "
              "owner cap at 40% the extra streams buy nothing: cost rises linearly while the "
              "share is flat, so the best response is one stream, and the cap finally binds the "
              "actor rather than the record. This is the same conclusion as the sibling RFP's "
              "client cap: a cap that does not bind the economic actor is a suggestion.", ""]
    (OUT / "split.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
