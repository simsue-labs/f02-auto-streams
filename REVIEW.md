# Reviewer map — RFP 5 bullet by bullet

Every item the RFP asks for, where it is answered, and what is still missing.
Written so a reviewer can check the claim instead of trusting the prose.

| RFP 5 asks for | Where | What it says |
| --- | --- | --- |
| Hard constraint: non-burn weights ≤ 1 at all times, including creation, removal, reweighting | `SPEC.md` §1, §4.1; `f02/sim/mechanism.py`; `test_invariants.py::WeightGuardrail`, `TableInvariants` | the envelope is a separate budget (`P_open`), so the header sum is true for any `w1`/`w2`; every mutation re-checks; the randomised suite runs 500 seeds × 160 ops in about two seconds |
| f02 caps streams at 8; who gets a slot, how it is freed | `SPEC.md` §1, §2.2; `mechanism.py::occupied` | 5 market slots + 1 reserve; queued registrations count toward the cap; `MIN_LIFETIME` and `IDLE_EVICT` free a slot |
| Every SWA write goes through the timelock and objection window | `SPEC.md` §4; `mechanism.py::_queue`, `challenge`, `_activate_due` | increases wait 7 days, decreases are immediate (safety-monotone), objections close 2 days after queueing |
| Opening a stream: who, at what cost (lock/bond/burn), slot allocation under the cap, closing a dead stream | `SPEC.md` §2 | bond `B_min` = 30 days of the declared weight's payout; small fixed burn; handover price with a tenure bonus; idle streams become evictable |
| Weight signal: which on-chain signal sets weights, smoothed against manipulation and flash attacks | `SPEC.md` §3; `f02/sim/signals.py` | `sqrt(fees)·sqrt(min(clients,40))·(1+retention)`; 30-day EMA; rate limit 0.3% of reward per crank |
| Normalisation: how weights are scaled so the non-burn sum never exceeds 1, and where the remainder goes | `SPEC.md` §1, §4; `fixed.py::normalise` | water-filling into the pool, each stream capped at 40%; the rounding remainder is dropped to burn, never handed out |
| Safety rails: per-stream caps, rate limits, minimum lifetime, emergency override | `SPEC.md` §6 (table), §6.4 | cap 40% of `P_open`; one increase per crank; 30-day minimum; governance may pause/cancel without a vote, never restore without the timelock |
| Migration: how existing FIP-approved streams coexist | `SPEC.md` §7 | Phase 1 streams pinned; the open pool is carved from burn, not from `w1`/`w2`; legacy streams convert when their term ends |
| Attribution: an event an observer can recompute a share from | `f02/indexer/`, `f02/results/attribution.md`; `SPEC.md` §3.1 | implemented: decodes `RailCreated`/`RailSettled`/`RailTerminated`, rebuilds F/C/retention, emits `Attributed(streamId, payer, operator, volumeUsd, feeUsd, epoch)`; identical output under shuffled, paged, duplicated delivery; reorg rolled back, not double counted; 30 tests |
| Mechanism design, spec for SWA and f02 changes, attack analysis, comparison with Bittensor dTAO/Taoflow, simulation | `SPEC.md` §7.1; `ATTACKS.md`; `BITTAENSOR.md`; `f02/sim` | all present; the Bittensor section documents the June 2026 revert, which the RFP text predates |
| An **explicit adversary budget** — what each attack costs, under which parameter | `f02/sim/budget.py`; `results/adversary_budget.md`; `test_budget.py` | six attacks priced from one `Params` object (wash, breadth, sybil streams, cartel, griefing, flash), with the retention and ticket-period dimensions exposed; CI regenerates the table and diffs it, and three mutants (unbounded breadth, free retention, daily ticket) must be caught |

## What is *not* done yet (the grant's work)

* the attribution interface **is** implemented (`f02/indexer/`), and it has been run
  on logs the contract itself emitted: `f02/onchain/RealLogs.t.sol` runs the real
  `FilecoinPayV1` in a Foundry test and `f02/indexer/real_logs.py` audits what it
  wrote (`f02/results/real_logs.md`). What is still missing is an **archived chain
  range** — Calibration was reset, so a production run needs an archive endpoint and
  block bounds. The synthetic parts are the chain coordinates, which the indexer
  treats as opaque keys;
* the minimum ticket is not indexed to the cap's value. At the RFP's $100 a
  40-key Sybil swarm takes the per-stream cap for ~$3/day of fee; pricing the
  cap at what it earns implies a ticket two to three orders of magnitude higher
  (`f02/results/attribution.md`, `SPEC.md` §8). This is the most important open
  parameter, and it is stated rather than hidden;
* the simulation's attacker is adaptive (re-optimises every 30 days) and there
  is a parameter sweep, but neither is calibrated against real Filecoin Pay
  volume distribution — that calibration is M2;
* no external review yet (M3);
* the FIP draft is a standalone document (`FIP-DRAFT.md`), but it has not been
  submitted to the f02/FRC process — that handover is M3.

## Claims a reviewer can falsify in a minute

1. `python3 -m unittest discover -s f02/tests -t .` — 140 tests, all pass.
   `python3 -m f02.indexer.demo` regenerates `f02/results/attribution.md`.
2. Break an invariant: change `MAX_STREAMS` to 9 in `mechanism.py` and watch
   `test_table_never_exceeds_eight` fail.
3. `python3 -m f02.sim.optimal` — the cost-to-cap table reproduces.
4. `git clone` fresh and run both commands: `git status` stays clean, which is
   what CI enforces.

## Known weaknesses, stated

* the fee-burn metric is *not* stronger than FPV at a uniform fee rate — the
  document says so in §3 rather than hiding it;
* five market slots cannot host a real market;
* retention is unmeasurable for the first 90 days, so the pool gate carries that
  window;
* attribution is off the value path and indexer-dependent.

## Can the suite fail?

A suite that cannot fail proves nothing. `python3 scripts/mutation_check.py` applies one mutant at
a time and requires the matching test to notice: `weights-may-exceed-one`, `increase-ignores-timelock`
`owner-cap-disabled`, `forfeit-keeps-the-holdback` and `payoff-ignores-the-challenge` are all caught (5/5, 2026-12-11). The source is restored after each run.
