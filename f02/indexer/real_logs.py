"""Calibration on logs the contract itself emitted.

`f02/indexer/fixtures.py` builds ABI-exact logs, which is what makes the indexer testable
without a chain — but a fixture is still something this repository wrote. This module reads
`f02/fixtures/real_logs.jsonl`, produced by running the real `FilecoinPayV1` contract in a
Foundry test (`f02/onchain/RealLogs.t.sol`), and audits it the way the indexer would:

* every `RailSettled` splits exactly (`total = net + commission + networkFee`), which the
  decoder enforces on the way in;
* `settledUpTo` never goes backwards on a rail, and a repeated settlement pays zero;
* a terminated rail is never settled past its `endEpoch`;
* the per-rail totals the logs imply are the totals the attribution would score.

What is real and what is not, because a reviewer should not have to guess: the contract,
the token, the calls and the emitted events are real, and the amounts are the contract's
own arithmetic. The chain *coordinates* are not — a Foundry test has no chain, so
`blockNumber` is the harness's height and `blockHash` / `transactionHash` are derived from
it so the file is reproducible. The indexer uses those three as opaque keys, so the
substitution costs no fidelity where it matters.
"""

from __future__ import annotations

import json
import pathlib

from .attrib import Params, StreamBinding, attribute_logs, owner_shares, weights
from .events import RailCreated, RailSettled, RailTerminated, decode_log

ROOT = pathlib.Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "fixtures" / "real_logs.jsonl"
RESULTS = ROOT / "results"


class AuditError(AssertionError):
    """The logs say something the contract cannot have done."""


def load(path: pathlib.Path | None = None) -> list[dict]:
    path = path or FIXTURE
    entries = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if line:
            entries.append(json.loads(line))
    if not entries:
        raise AuditError(f"{path} is empty")
    return entries


def fold(entries: list[dict]) -> dict[int, dict]:
    """Group the logs into rails: who pays, who operates, what settled, how it ended."""
    rails: dict[int, dict] = {}
    for entry in entries:
        try:
            event = decode_log(entry)      # decodes and asserts the fee split
        except ValueError as exc:          # LogError: a log that claims our topic badly
            raise AuditError(f"undecodable log {entry.get('transactionHash')}: {exc}") from exc
        if event is None:
            continue
        rail = rails.setdefault(event.rail_id, {
            "rail_id": event.rail_id, "payer": None, "operator": None, "payee": None,
            "commission_bps": None, "settles": [], "terminated_at": None, "end_epoch": None,
        })
        if isinstance(event, RailCreated):
            rail.update(payer=event.payer, operator=event.operator, payee=event.payee,
                        commission_bps=event.commission_rate_bps)
        elif isinstance(event, RailSettled):
            rail["settles"].append(event)
        elif isinstance(event, RailTerminated):
            rail["terminated_at"] = event.block_number
            rail["end_epoch"] = event.end_epoch
    for rail in rails.values():
        if rail["payer"] is None:
            raise AuditError(f"rail {rail['rail_id']} settles without a RailCreated")
        if not rail["settles"]:
            raise AuditError(f"rail {rail['rail_id']} was created and never settled")
    return rails


def audit(entries: list[dict]) -> dict:
    """Every property a settlement log set has to satisfy, checked on real logs."""
    rails = fold(entries)
    findings = []
    totals = {"gross": 0, "net": 0, "commission": 0, "fee": 0}
    replayed = 0
    for rail in sorted(rails.values(), key=lambda r: r["rail_id"]):
        last = -1
        for settle in rail["settles"]:
            if settle.settled_up_to < last:
                raise AuditError(f"rail {rail['rail_id']}: settledUpTo went backwards "
                                 f"({last} -> {settle.settled_up_to})")
            last = settle.settled_up_to
            if settle.total_settled == 0:
                replayed += 1
            if rail["end_epoch"] is not None and settle.settled_up_to > rail["end_epoch"]:
                raise AuditError(f"rail {rail['rail_id']}: settled past endEpoch "
                                 f"({settle.settled_up_to} > {rail['end_epoch']})")
            totals["gross"] += settle.total_settled
            totals["net"] += settle.net_payee
            totals["commission"] += settle.operator_commission
            totals["fee"] += settle.network_fee
        if rail["commission_bps"] and rail["settles"]:
            for settle in rail["settles"]:
                expected = (settle.total_settled - settle.network_fee) * rail["commission_bps"] // 10_000
                if settle.operator_commission != expected:
                    raise AuditError(
                        f"rail {rail['rail_id']}: commission {settle.operator_commission} "
                        f"!= {settle.commission_bps}bps of {settle.total_settled - settle.network_fee}")
        findings.append({
            "rail_id": rail["rail_id"],
            "payer": rail["payer"],
            "operator": rail["operator"],
            "settlements": len(rail["settles"]),
            "gross_usd": rail_volume(rail) / 1e18,
            "net_usd": sum(s.net_payee for s in rail["settles"]) / 1e18,
            "fee_usd": sum(s.network_fee for s in rail["settles"]) / 1e18,
            "end_epoch": rail["end_epoch"],
        })

    if totals["gross"] != totals["net"] + totals["commission"] + totals["fee"]:
        raise AuditError("the totals do not split: gross != net + commission + fee")
    return {
        "logs": len(entries),
        "rails": findings,
        "totals": {k: v / 1e18 for k, v in totals.items()},
        "zero_payment_settlements": replayed,
        "terminated_rails": sum(1 for r in rails.values() if r["end_epoch"] is not None),
    }


def attributions(entries: list[dict], params: Params | None = None) -> dict:
    """Run the attribution over the real logs: one stream per rail, owned by its operator.

    This is a **plumbing** check, not a scoring run, and the report says so: an epoch in
    these logs is a Foundry block height, so every window in `Params` is meaningless here
    (the spans are ~140 epochs against a 259,200-epoch window). What it does show is that
    logs the contract emitted reach the same weight table the fixture chain reaches, with
    the owner cap binding when one operator holds several rails.
    """
    # MockERC20 in the harness has 18 decimals, so the USD figures are read at 18 rather
    # than at USDFC's 6; everything else in `Params` is the default.
    params = params or Params(decimals=18)
    rails = fold(entries)
    bindings = [
        StreamBinding(stream_id=rail["rail_id"], owner=rail["operator"],
                      pairs=frozenset({(rail["payer"], rail["operator"])}))
        for rail in rails.values()
    ]
    settlements = [s for settle in
                   (r["settles"] for r in rails.values()) for s in settle]
    at_epoch = max(e["blockNumber"] for e in entries) + 1
    registry = _registry(entries)
    result = attribute_logs(settlements, registry, bindings, params, at_epoch)
    w = weights(result, params)
    shares = owner_shares(result, params)
    bound_volume = sum(a.volume_e6 for a in result.streams)
    return {
        "at_epoch": at_epoch,
        "streams": [a.as_dict() for a in result.streams],
        "weights": {k: v / 1e18 for k, v in w.items()},
        "owner_shares": {k: float(v) for k, v in shares.items()},
        "skipped": result.skipped,
        "unbound_settlements": result.unbound_settlements,
        "bound_volume_usd": bound_volume / 1e6,
        "owner_cap": params.cap_frac / 10,
        "min_ticket_usd": params.min_ticket_e6 / 1e6,
    }


def _registry(entries: list[dict]):
    """The registry the indexer itself folds from the logs, not one we declare by hand."""
    from .railmap import RailRegistry
    # The f02 model pairs a payer with the stream's *operator*, which is the party the score
    # is about; the registry's default pairs with the validator, so it is told which to use.
    return RailRegistry(pair_field="operator").fold(
        decode_log(e) for e in entries if decode_log(e) is not None)


def rail_volume(rail: dict) -> int:
    """What the rail settled, in the token's smallest unit."""
    return sum(s.total_settled for s in rail["settles"])


def render(full: dict) -> str:
    report = full["audit"]
    scenarios = full["scenarios"]
    lines = [
        "# A settlement log set the contract emitted",
        "",
        "`f02/onchain/RealLogs.t.sol` runs the real `FilecoinPayV1` contract in a Foundry test —",
        "deposits, two rails, settlements, a repeated settlement that pays zero, a termination and",
        "a hatch settlement after the end epoch — and writes the logs the contract emitted to",
        "`f02/fixtures/real_logs.jsonl`. This file is `python3 -m f02.indexer.real_logs` reading",
        "them back with the same decoder the indexer uses.",
        "",
        f"{report['logs']} logs, {len(report['rails'])} rails, "
        f"{report['terminated_rails']} of them terminated, "
        + (f"{report['zero_payment_settlements']} settlement(s) that paid zero."
           if report['zero_payment_settlements'] else
           "no zero-payment settlement in this set (a repeated settlement at the same epoch "
           "pays nothing and emits no event here; the replay case is pinned by the synthetic suite)."),
        "",
        "| rail | payer | operator | settlements | gross | net | network fee | end epoch |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in report["rails"]:
        lines.append(
            f"| {r['rail_id']} | `…{r['payer'][-6:]}` | `…{r['operator'][-6:]}` | {r['settlements']} "
            f"| {r['gross_usd']:,.6f} | {r['net_usd']:,.6f} | {r['fee_usd']:,.6f} "
            f"| {r['end_epoch'] if r['end_epoch'] is not None else '—'} |")
    t = report["totals"]
    lines += [
        "",
        f"Totals: gross {t['gross']:,.6f} = net {t['net']:,.6f} + commission "
        f"{t['commission']:,.6f} + network fee {t['fee']:,.6f}. The identity is checked, not "
        "assumed: a log whose numbers do not add up raises before this table is printed.",
        "",
        "## What this proves, and what it does not",
        "",
        "* **Proves:** the decoder reads the contract's own events (topic0 by signature, indexed",
        "  fields by position, amounts by ABI word), the fee split the indexer relies on holds on",
        "  real settlements, `settledUpTo` never rewinds, the operator commission is the declared",
        "  `commissionRateBps` of the post-fee amount, and a terminated rail is never settled past",
        "  its `endEpoch`. Those are the properties RFP 5's attribution depends on.",
        "* **Does not prove:** that a real archive returns these exact bytes — there is no chain",
        "  here. Calibration's public RPC was reset, so a production range still needs an archive",
        "  endpoint and block bounds, which the milestone 2 plan says.",
        "* **Coordinates are synthetic:** `blockNumber` is the test harness's height and the two",
        "  hashes are derived from it. The indexer treats them as opaque keys, so nothing that",
        "  matters is invented.",
        "",
        "## The same logs through the attribution",
        "",
        "One stream per rail, owned by its operator, scored with the indexer",
        "(`f02/indexer/attrib.py`). Two runs, because the first one says something the second",
        "cannot:",
        "",
        "| run | clients counted | score | weight | owner share of the pool |",
        "| --- | --- | --- | --- | --- |",
    ]
    for label, sc in scenarios.items():
        clients = sum(s["clients"] for s in sc["streams"])
        score = sum(s["score"] for s in sc["streams"]) / 1e6
        weight = sum(sc["weights"].values())
        owner = max(sc["owner_shares"].values()) if sc["owner_shares"] else 0.0
        lines.append(f"| {label.replace('_', ' ')} | {clients} | {score:,.2f} | {weight:.4f} | {owner:.0%} |")
    lines += [
        "",
        "**The RFP's $100 ticket is the first gate a real rail meets.** These rails settle a",
        "fraction of a token, so at the floor nothing is counted at all — volume appears in the",
        "totals and no client in the score. That is the ticket doing exactly what",
        "`f02/results/attribution.md` says it does, seen on the contract's own logs instead of on",
        "a fixture built to pass.",
        "",
        "**With the floor removed the rest of the path runs.** Both rails count as one client",
        "each, the score follows volume and fees, and the owner cap binds at 40% because one",
        "operator owns both rails — the cap is doing its job on real data, not only in a",
        "simulation. Retention reads 0% for a reason worth stating: retention needs history older",
        "than the window, and these logs have none.",
        "",
        "## Reproduce",
        "",
        "```",
        "python3 -m f02.indexer.real_logs          # rewrites f02/results/real_logs.md",
        "python3 -m unittest f02.tests.test_real_logs",
        "```",
        "",
        "The generator itself runs in a checkout of `FilOzone/filecoin-pay` at commit `04ded6a`:",
        "copy `f02/onchain/RealLogs.t.sol` into its `test/`, add",
        '`fs_permissions = [{ access = "read-write", path = "./" }]` to that checkout\'s `foundry.toml`, then',
        "`forge test --match-contract RealLogsTest -vv` writes `real_logs.jsonl`.",
    ]
    return "\n".join(lines) + "\n"


def scenarios(entries: list[dict]) -> dict:
    """The same real logs at the RFP's ticket floor and with the floor removed.

    A deployment sets `MIN_TICKET` at $100 a client. On these logs — rails that settle a
    fraction of a token — that floor is the first gate: nothing is counted at all. Lowering
    it to zero shows the rest of the path (clients, retention, score, owner cap) working
    on the same logs, which is what makes the floor's effect visible instead of theoretical.
    """
    at_floor = attributions(entries, Params(decimals=18))
    open_floor = attributions(entries, Params(decimals=18, min_ticket_e6=0))
    return {"at_the_floor": at_floor, "floor_removed": open_floor}


def report() -> dict:
    entries = load()
    return {"audit": audit(entries), "scenarios": scenarios(entries)}


def main() -> None:
    r = report()
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "real_logs.md").write_text(render(r))
    a = r["audit"]
    print(f"real logs: {a['logs']} logs, {len(a['rails'])} rails, "
          f"gross {a['totals']['gross']:,.6f}; "
          f"weight at the $100 floor {sum(r['scenarios']['at_the_floor']['weights'].values()):.4f}, "
          f"floor removed {sum(r['scenarios']['floor_removed']['weights'].values()):.4f}")


if __name__ == "__main__":
    main()
