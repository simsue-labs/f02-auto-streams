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

from .attrib import Params, attribute_logs, attributed_logs, owner_shares, weights
from .payoff import compare as payoff_compare
from .ticket import report as ticket_report
from .events import Attributed, decode_log
from .fixtures import PAYMENTS, default_chain
from .railmap import RailRegistry
from .replay import LogStore

ROOT = pathlib.Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results"
FIXTURES = ROOT / "fixtures"

# The reserve the bond analysis recommends: six months held back, and a challenge
# proven four months in (the case that costs the attacker everything).
HOLDBACK_MONTHS = 6
CHALLENGE_MONTH = 4
# One reward rate at a time; `results/ticket.py` prices 50k / 100k / 200k a day and
# this table uses the middle one rather than a range that hides the number.
REWARD_USD_PER_DAY = 100_000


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

    # What the reserve in `reserve.py` does to these weights: an honest stream is paid
    # H months late, and a challenge proven inside the holdback takes the whole thing.
    reward = REWARD_USD_PER_DAY
    total_weight = sum(w.values())
    reserve_rows = {}
    for a in result.streams:
        c = payoff_compare(w[a.stream_id], total_weight, reward,
                           months=HOLDBACK_MONTHS, horizon_months=18,
                           challenge_month=CHALLENGE_MONTH)
        assert c["honest"]["fully_released"], (
            f"stream {a.stream_id}: an honest stream must be paid everything it earned")
        assert c["caught"]["released_usd"] == 0, (
            f"stream {a.stream_id}: a forfeited stream must not be paid")
        assert abs(c["caught"]["forfeited_usd"]
                   - CHALLENGE_MONTH * 30 * c["honest"]["payout_usd_per_day"]) < 1e-6, (
            f"stream {a.stream_id}: forfeited holdback != the months accrued")
        reserve_rows[str(a.stream_id)] = c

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
        "reserve": {
            "holdback_months": HOLDBACK_MONTHS,
            "challenge_month": CHALLENGE_MONTH,
            "reward_usd_per_day": reward,
            "streams": reserve_rows,
        },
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
    rsv = out["reserve"]
    lines += [
        "",
        "## What the reserve pays, and what a challenge costs",
        "",
        f"`f02/indexer/payoff.py` puts the `Reserve` ledger in front of these weights: {rsv['holdback_months']} months "
        f"of a stream's payouts are held back, released in order, and forfeited whole when self-dealing is proven. "
        f"At ${rsv['reward_usd_per_day']:,} a day of reward:",
        "",
        "| stream | payout $/day | holdback held at 18 months | caught in month "
        f"{rsv['challenge_month']} — forfeited | paid to the attacker |",
        "| --- | --- | --- | --- | --- |",
    ]
    for s in out["streams"]:
        c = rsv["streams"][str(s["stream_id"])]
        lines.append(
            f"| {s['stream_id']} | ${c['honest']['payout_usd_per_day']:,.2f} | "
            f"${c['honest']['held_at_horizon_usd']:,.0f} | ${c['caught']['forfeited_usd']:,.0f} | "
            f"${c['caught']['released_usd']:,.0f} |")
    top = max(out["streams"], key=lambda s: out["weights"][str(s["stream_id"])])
    topc = rsv["streams"][str(top["stream_id"])]
    lines += [
        "",
        f"The heaviest stream (stream {top['stream_id']}, "
        f"{topc['honest']['weight_share']:.2%} of the pool) is paid "
        f"${topc['honest']['payout_usd_per_day']:,.0f} a day and holds "
        f"${topc['honest']['held_at_horizon_usd']:,.0f} at steady state — "
        f"{topc['honest']['steady_state_months_of_payout']:.1f} months of its own payouts, "
        "which is the honest operator's working capital, stated rather than implied.",
        "",
        f"Every stream in the table is **paid in full** when it is honest (the reserve "
        f"only moves *when*, not *whether*), and **paid nothing** when a challenge lands "
        f"inside the holdback: the attacker loses the {rsv['challenge_month']} months it "
        f"accrued and the stream stops accruing afterwards. That is why the break-even "
        f"detection latency is `2 x H` = "
        f"{topc['honest']['breakeven_detection_months']} months, not `H` "
        "(`f02/results/reserve.md` derives it as `I x (L - 2H)`).",
        "",
        "The bond and the reserve are the same money written two ways: a posted bond is "
        "refundable while the attacker is undetected, a reserve is not. A FIP that wants "
        "strength quotes the reserve; one that wants capital quotes the bond. Both must "
        "state the six-month burden on honest operators.",
    ]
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
        "## What the ticket can and cannot do",
        "",
        "Stream 6 in the fixture is 40 keys paying exactly the minimum ticket; it takes the",
        "whole per-stream cap (40% of the envelope) for " +
        f"${out['streams'][3]['fee_usd'] / 90:,.2f} a day of network fee. The obvious answer is a",
        "bigger ticket. `f02/indexer/ticket.py` works out what that would buy, and it is less",
        "than it looks: the composite is concave in fees, so a floor under the attacker's",
        "spend removes the near-free version of the attack, not the profit at the margin.",
        "",
        "| reward $/day | cap earns $/day | break-even ticket (weekly, 0.5%, 40 keys) | "
        "gate's max `P_open` at $1,000/day honest fees | bond to hold the cap |",
        "| --- | --- | --- | --- | --- |",
    ]
    from .ticket import report as _tr
    ticket = _tr()
    for row in ticket["rows"]:
        lines.append(f"| {row['reward_usd_per_day']:,} | {row['cap_value_usd_per_day']:,.0f} | "
                     f"${row['breakeven_ticket_usd']:,.0f}/week | {row['gate_max_p_open']:.2%} | "
                     f"${row['bond_for_cap_usd']:,.0f} for 30 days |")
    lines += [
        "",
        f"At today's ${out['params']['min_ticket_usd']:g} ticket the near-free attack earns about "
        f"${ticket['rows'][1]['roi_at_100_usd']['profit_usd_per_day']:,.0f} a day at a $100k/day reward "
        "and $1k/day of honest fees; at the break-even ticket the same attack earns nothing and",
        "still holds the cap. Three levers, and only one of them is a ticket:",
        "",
        "* **`MIN_TICKET`** prices *breadth* (the `sqrt(C)` term). Priced to the cap it is",
        "  $21k–84k a week, which no honest data provider would pay: that ticket is a bond, not",
        "  a ticket, and it would empty the market it is meant to protect.",
        "* **the `P_open` gate** bounds what the market pays at all: with $1k/day of honest fees",
        "  the gate holds `P_open` at 1.67% of a $100k/day reward, not 3%. This is the",
        "  load-bearing defence, and it is quarterly, not per-stream.",
        "* **the bond** is proportional to the weight captured ($36k locked for 30 days to hold",
        "  the cap at those numbers), which prices the arbitrage as capital rather than as fees",
        "  and does not fall out of reach of small honest operators.",
        "",
        "The honest conclusion for the FIP: keep `MIN_TICKET` modest and say it prices breadth",
        "only; do not present it as the Sybil defence. The defence is the gate plus the bond,",
        "and the cap should be read as `min(40%, something that tracks F_honest)`.",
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
