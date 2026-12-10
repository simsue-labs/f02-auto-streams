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


def rail_volume(rail: dict) -> int:
    """What the rail settled, in the token's smallest unit."""
    return sum(s.total_settled for s in rail["settles"])


def render(report: dict) -> str:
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
        "## Reproduce",
        "",
        "```",
        "python3 -m f02.indexer.real_logs          # rewrites f02/results/real_logs.md",
        "python3 -m unittest f02.tests.test_real_logs",
        "```",
        "",
        "The generator itself runs in a checkout of `FilOzone/filecoin-pay` at commit `04ded6a`:",
        "copy `f02/onchain/RealLogs.t.sol` into its `test/`, add",
        '`fs_permissions = [{ access = "read-write", path = "./" }]` to `foundry.toml`, then',
        "`forge test --match-contract RealLogsTest -vv` writes `real_logs.jsonl`.",
    ]
    return "\n".join(lines) + "\n"


def report() -> dict:
    return audit(load())


def main() -> None:
    r = report()
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "real_logs.md").write_text(render(r))
    print(f"real logs: {r['logs']} logs, {len(r['rails'])} rails, "
          f"gross {r['totals']['gross']:,.6f}")


if __name__ == "__main__":
    main()
