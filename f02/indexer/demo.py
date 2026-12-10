"""End-to-end run of the reference indexer on the fixture chain.

    python3 -m f02.indexer.demo

Writes:

    f02/results/attribution.md    the tables a reviewer reads
    f02/results/attribution.json  the same numbers, machine-readable
    f02/fixtures/sample_logs.jsonl  40 raw logs, so the format is inspectable

and checks, before writing anything:

    1. every delivery order (shuffled, paged, duplicated) gives the same answer
    2. the independent schedule count matches the indexer's volume for one stream
    3. the emitted `Attributed` logs decode back to the numbers they encode
    4. the weights obey the pool and owner caps
"""

from __future__ import annotations

import json
import pathlib

from .attrib import (Params, attribute_logs, attributed_logs, cap_earns_per_day,
                     min_ticket_to_price_the_cap, owner_shares, weights)
from .events import Attributed, decode_log
from .fixtures import PAYMENTS, default_chain
from .railmap import RailRegistry
from .replay import LogStore

ROOT = pathlib.Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results"
FIXTURES = ROOT / "fixtures"


def run() -> dict:
    chain = default_chain(history_days=180)
    params = Params()
    at = chain.at_epoch

    outcomes = {}
    for name, delivered in chain.orders().items():
        store = LogStore(PAYMENTS)
        store.ingest(delivered)
        registry = RailRegistry().fold(store.decoded())
        result = attribute_logs(store.decoded(kind=__import__("f02.indexer.events", fromlist=["RailSettled"]).RailSettled),
                               registry, chain.bindings, params, at)
        outcomes[name] = {
            "logs": len(store),
            "weights": weights(result, params),
            "volume": {a.stream_id: a.volume_e6 for a in result.streams},
        }

    baseline = outcomes["in_order"]
    for name, got in outcomes.items():
        assert got["volume"] == baseline["volume"], f"{name} volume differs"
        assert got["weights"] == baseline["weights"], f"{name} weights differ"

    store = LogStore(PAYMENTS)
    store.ingest(chain.logs)
    registry = RailRegistry().fold(store.decoded())
    from .events import RailSettled
    result = attribute_logs(store.decoded(kind=RailSettled), registry, chain.bindings, params, at)
    w = weights(result, params)
    shares = owner_shares(result, params)          # fraction of allocated weight
    pool = params.pool

    # independent check: stream 5 is one payer at $5,000 a day, days 0..179
    sched = chain.extra["schedule"][5]["pairs"][0][1]
    expected_in_window = sum(1 for d in sched if d > chain.history_days - params.window_days)
    s5 = result.by_id()[5]
    assert s5.volume_e6 == expected_in_window * 5_000 * 1_000_000, (
        f"stream 5 volume {s5.volume_e6} != {expected_in_window} payments x $5,000")
    assert s5.clients == 1

    emitted = attributed_logs(result, PAYMENTS, chain.height(chain.history_days, 9), "0x" + "99" * 32)
    decoded = [decode_log(e) for e in emitted]
    assert all(isinstance(d, Attributed) for d in decoded)
    for d in decoded:
        pr = result.by_id()[d.stream_id].pairs[(d.payer, d.operator)]
        assert d.volume_usd_e6 == pr["volume_e6"] and d.fee_usd_e6 == pr["fee_e6"]

    assert sum(w.values()) <= pool, "weights exceed the open pool"
    for a in result.streams:            # owner cap, measured against the pool
        owned = sum(w[x.stream_id] for x in result.streams if x.owner == a.owner)
        assert owned <= params.owner_cap, f"owner cap broken for {a.owner}"

    return {
        "at_epoch": at,
        "logs": len(store),
        "deliveries": {k: v["logs"] for k, v in outcomes.items()},
        "rejected": len(store.rejected),
        "rejected_reasons": [why for _, why in store.rejected],
        "registry_conflicts": registry.conflicts,
        "streams": [a.as_dict() for a in result.streams],
        "weights": {str(k): v for k, v in sorted(w.items())},
        "owner_shares_of_pool": {k: float(v) for k, v in sorted(shares.items())},
        "history_from_epoch": result.history_from_epoch,
        "unbound": {"settlements": result.unbound_settlements,
                    "volume_usd": result.unbound_volume_e6 / 1e6},
        "skipped": result.skipped,
        "notes": result.notes,
        "attributed_logs": len(emitted),
        "params": {"pool_usd_reward_frac": pool / 1e18, "cap_frac": params.cap_frac,
                   "window_days": params.window_days, "min_ticket_usd": params.min_ticket_e6 / 1e6},
    }


def render(out: dict) -> str:
    lines = [
        "# Attribution rebuilt from settlement logs (fixture chain)",
        "",
        "`python3 -m f02.indexer.demo` regenerates this file. The chain is synthetic but",
        "ABI-exact: the same `decode_log` that reads a real Filecoin Pay log reads these,",
        "and every amount split satisfies `totalSettled = net + commission + networkFee`.",
        "",
        f"Scored at epoch **{out['at_epoch']:,}** over a {out['params']['window_days']}-day window; "
        f"{out['logs']} logs accepted, {out['rejected']} rejected, "
        f"{len(out['registry_conflicts'])} railId conflict(s), "
        f"{out['unbound']['settlements']} settlements on unbound rails.",
        "",
        "## Per stream",
        "",
        "| stream | owner | volume $ | fee $ | clients | retention | score | weight |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for s in out["streams"]:
        lines.append(
            f"| {s['stream_id']} | `…{s['owner'][-6:]}` | {s['volume_usd']:,.0f} | "
            f"{s['fee_usd']:,.0f} | {s['clients']} | {s['retention_bps'] / 100:g}% | "
            f"{s['score'] / 1e6:,.2f} | {out['weights'][str(s['stream_id'])] / 1e18:.6f} |")
    lines += [
        "",
        f"Weights sum to {sum(out['weights'].values()) / 1e18:.6f} of a {out['params']['pool_usd_reward_frac']:.2f} "
        f"pool (the rest is burn). Owner share of the pool: "
        + ", ".join(f"`…{k[-6:]}` {v:.1%}" for k, v in out["owner_shares_of_pool"].items())
        + f" (cap {out['params']['cap_frac'] * 10}%).",
        "",
        f"History seen from epoch {out['history_from_epoch']:,}: retention is only meaningful "
        "for clients whose first payment is inside it.",
        "",
        "## What the run checks",
        "",
        "- the same logs delivered shuffled, in shuffled pages, and with a third of them",
        "  delivered twice give **identical** volumes and weights;",
        "- stream 5's volume equals an independent count of its schedule "
        f"({out['streams'][2]['volume_usd']:,.0f} USD);",
        f"- the {out['attributed_logs']} emitted `Attributed` logs decode back to the pair totals they encode;",
        "- every weight set stays under the pool and under the 40% owner cap.",
        "",
        "## What it refuses, and says so",
        "",
        f"- rejected logs: {out['rejected']}"
        + (" — " + out["rejected_reasons"][0] if out["rejected_reasons"] else ""),
        f"- railId conflicts kept as first-writer-wins: {len(out['registry_conflicts'])}",
        f"- settlements skipped: {out['skipped'] or 'none'}",
        f"- unbound rails (outside the market): {out['unbound']['settlements']} settlements, "
        f"${out['unbound']['volume_usd']:,.0f} — reported, never scored",
    ]
    lines += [f"- {n}" for n in out["notes"]]
    lines += [
        "",
        "## What this cannot know",
        "",
        "* **Prices.** USD assumes the settlement token is a 6-decimal stablecoin. Reading a",
        "  price oracle would make the score depend on something outside the logs.",
        "* **Ownership.** Two payers funded by one wallet are two clients here. The mechanism",
        "  prices that with the ticket floor and the fee, not with cluster analysis; the",
        "  owner cap only binds streams that declare the same owner.",
        "* **Ownership, again.** The client cap counts keys: a Sybil swarm of 40 keys at the",
        "  minimum ticket reaches the per-stream cap in this fixture, and the ticket is the",
        "  only thing that makes that expensive (below).",
        "",
    ]
    lines += [
        "",
        "## The ticket, not the client cap, is what prices the cap",
        "",
        "Stream 6 in the fixture is 40 keys paying exactly the minimum ticket; it takes the",
        "whole per-stream cap (40% of the envelope) for " +
        f"${out['streams'][3]['fee_usd'] / 90:,.2f} a day of network fee. That is the shape of the attack,",
        "so the question is what the ticket would have to be for the cap to cost what it earns.",
        "With the cap worth `0.4 x P_open x reward` a day, holding it for the retention window",
        "needs `CLIENT_CAP` clients paying `fee_rate` of the ticket each period:",
        "",
        "| reward $/day | cap earns $/day | ticket needed (weekly, 0.5%, 40 keys) |",
        "| --- | --- | --- |",
    ]
    for reward in (50_000, 100_000, 200_000):
        lines.append(f"| {reward:,} | {cap_earns_per_day(reward):,.0f} | "
                     f"${min_ticket_to_price_the_cap(reward):,.0f} |")
    lines += [
        "",
        f"The RFP's ${out['params']['min_ticket_usd']:g} ticket is two to three orders of magnitude below that.",
        "Either the ticket is indexed to the cap's value, or the client-count term stops being",
        "dominant (`CLIENT_CAP` much larger, or `sqrt(C)` replaced by something that needs",
        "breadth *and* history), or `P_open` starts far below 3%. The mechanism cannot run on a",
        "fixed dollar ticket if the reward moves against the dollar — that is the honest gap.",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    out = run()
    RESULTS.mkdir(parents=True, exist_ok=True)
    FIXTURES.mkdir(parents=True, exist_ok=True)
    (RESULTS / "attribution.json").write_text(json.dumps(out, indent=2) + "\n")
    (RESULTS / "attribution.md").write_text(render(out))
    chain = default_chain(history_days=30)
    with (FIXTURES / "sample_logs.jsonl").open("w") as fh:
        for log in chain.logs[:40]:
            fh.write(json.dumps(log, sort_keys=True) + "\n")
    print(f"attribution: {len(out['streams'])} streams, {out['logs']} logs, "
          f"{out['attributed_logs']} Attributed emitted")
    for s in out["streams"]:
        print(f"  stream {s['stream_id']}: ${s['volume_usd']:>12,.0f} volume, "
              f"{s['clients']:>2} clients, retention {s['retention_bps'] / 100:>5.1f}%, "
              f"weight {out['weights'][str(s['stream_id'])] / 1e18:.6f}")


if __name__ == "__main__":
    main()
