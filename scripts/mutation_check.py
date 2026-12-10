#!/usr/bin/env python3
"""Mutation check for the f02 stream-table model.

A suite that cannot fail proves nothing. Each mutant is one plausible bug in the
guardrail code; the check applies it, runs the suite that must notice, and restores the
source. A mutant declared `equivalent` is expected to survive and says why.

This mirrors the criterion in the RFP 5 milestone 1 acceptance test: a reviewer can break
an invariant in a fork and watch a test fail.

Usage: python3 scripts/mutation_check.py [--verbose]
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# name -> (file, old, new, unittest target, expectation, why)
MUTANTS = {
    "weights-may-exceed-one": (
        "f02/sim/fixed.py",
        "    if total > budget:\n        raise InvariantError(",
        "    if False:  # mutant: the guardrail no longer rejects sum(w) > 1\n        raise InvariantError(",
        "f02.tests.test_invariants",
        "caught",
        "the header guardrail stops rejecting an over-budget table",
    ),
    "increase-ignores-timelock": (
        "f02/sim/mechanism.py",
        "activate=self.epoch + self.cfg.timelock, **kw)",
        "activate=self.epoch, **kw)  # mutant",
        "f02.tests.test_invariants",
        "caught",
        "a weight increase takes effect immediately instead of after the timelock",
    ),
    "forfeit-keeps-the-holdback": (
        "f02/indexer/reserve.py",
        "        lost = self.held()",
        "        lost = 0  # mutant: a proven challenge takes nothing back",
        "f02.tests.test_reserve",
        "caught",
        "a forfeited stream would keep its holdback and be paid it later",
    ),
    "payoff-ignores-the-challenge": (
        "f02/indexer/payoff.py",
        "        if challenge_day is not None and day == challenge_day:",
        "        if False:  # mutant: the challenge never forfeits",
        "f02.tests.test_payoff",
        "caught",
        "a challenge inside the holdback would still pay the attacker",
    ),
    "owner-cap-disabled": (
        "f02/sim/mechanism.py",
        "        if self.cfg.owner_cap_frac <= 0 or not targets:",
        "        if True:  # mutant: the per-owner cap is never applied",
        "f02.tests.test_owner_cap",
        "caught",
        "one owner's streams together can exceed the 40% pool cap",
    ),
    "breadth-unbounded": (
        "f02/sim/budget.py",
        "    return max(1, min(p.client_cap, int(math.floor(fees / p.ticket_fee_per_day))))",
        "    return max(1, int(math.floor(fees / p.ticket_fee_per_day)))  # mutant",
        "f02.tests.test_budget",
        "caught",
        "a funded attacker buys unlimited counted clients, so C_CAP stops binding",
    ),
    "retention-is-free": (
        "f02/sim/budget.py",
        "                * (1.0 + max(0.0, min(1.0, retention))))",
        "                * 2.0)  # mutant: retention never moves the score",
        "f02.tests.test_budget",
        "caught",
        "a patient wash attacker would cost the same as a brand-new one",
    ),
    "gate-ignores-the-caps-share": (
        "f02/sim/budget.py",
        'return honest(env, p)["fees"] / (1.0 - p.cap)',
        'return honest(env, p)["fees"]  # mutant: the cap share is ignored',
        "f02.tests.test_budget",
        "caught",
        "the gate would admit an envelope the honest fees cannot support",
    ),
    "ticket-priced-per-day": (
        "f02/sim/budget.py",
        "        return self.ticket_usd / self.ticket_period_days",
        "        return self.ticket_usd  # mutant: the period is ignored",
        "f02.tests.test_budget",
        "caught",
        "a ticket meant for a week becomes a daily one and breadth costs 7x more",
    ),
}


def run(test: str, verbose: bool = False) -> int:
    cmd = [sys.executable, "-m", "unittest", test]
    return subprocess.run(cmd, cwd=Path(__file__).resolve().parents[1],
                          capture_output=not verbose, text=True).returncode


def main() -> int:
    verbose = "--verbose" in sys.argv
    failures = 0
    # A mutant that changes a generator will rewrite f02/results while the suite
    # runs (the budget test regenerates the table on purpose). Snapshot the
    # directory so a mutant cannot leave generated files behind as if they were
    # the model's output -- silent pollution of exactly the kind this project
    # publishes, so the harness restores it after every mutant.
    results = Path(__file__).resolve().parents[1] / "f02" / "results"
    snapshot = Path(tempfile.mkdtemp(prefix="f02-mutant-results-"))
    for name, (path, old, new, test, expectation, why) in MUTANTS.items():
        p = Path(__file__).resolve().parents[1] / path
        backup = p.with_suffix(p.suffix + ".bak")
        src = p.read_text()
        if old not in src:
            print(f"SKIP      {name}: anchor not found in {path}")
            failures += 1
            continue
        shutil.copyfile(p, backup)
        pristine = snapshot / "results"
        if not pristine.exists():
            shutil.copytree(results, pristine)
        try:
            p.write_text(src.replace(old, new, 1))
            status = run(test, verbose)
        finally:
            shutil.move(backup, p)
            shutil.rmtree(results)
            shutil.copytree(pristine, results)
        if status != 0 and expectation == "caught":
            print(f"caught      {name}  ({test})")
        elif status == 0 and expectation == "equivalent":
            print(f"equivalent  {name}  — survives as expected: {why}")
        elif status == 0:
            print(f"SURVIVED    {name}  ({test}) — not covered")
            failures += 1
        else:
            print(f"caught      {name}  (unexpected: declared equivalent)")
    if failures:
        print(f"{failures} mutant(s) not caught")
        return 1
    print("mutation check passed: every non-equivalent mutant caught")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
