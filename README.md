# auto-streams — permissionless streams for f02, with the invariant proven

**One line:** a permissionless stream market for Filecoin `f02` whose guardrails are proven by invariant tests, not described — bonds, a fee-based score, an owner cap and a rolling reserve.

**60-second start** (the model and the tests have no third-party dependencies, Python 3.10+; the report generator is the one exception, see *The simulation report*): `python3 -m unittest discover -s f02/tests -t .` → `169 tests OK`; then `python3 -m f02.indexer.demo` → `f02/results/attribution.md`.

**Read next:** [REVIEW.md](REVIEW.md) (constraints → code → proof) · [FIP-DRAFT.md](FIP-DRAFT.md) · [f02/results/attribution.md](f02/results/attribution.md) (what a stream pays, and what a challenge takes back).

Response to **Filecoin Public Goods Funding, R&D RFP 5: Automatic New Streams
in the SWA**.

The contribution is a mechanism design, a specification for `f02`/SWA changes,
an attack analysis, and a simulation — nothing deployed, no governance vote, as
the RFP scopes it.

```
SPEC.md        the design: slots, bonds, score, envelope, timelock, migration, the FIP
FIP-DRAFT.md   the FIP itself: objects, calls, parameters, refusals, migration, open questions
ATTACKS.md     wash trading, Sybil, cartel, collusion, griefing, flash — with numbers
BITTAENSOR.md  what Bittensor's dTAO/Taoflow actually did, and what to copy
f02/sim/       the model: fixed-point weights, f02/SWA state machine, agents,
               the adversary budget (one parameter set, every attack priced)
f02/tests/     the invariant suite, owner-cap tests, the gate model, the reserve, its payoff plan and the real-log audit, the documents' own citations, and the figures those documents quote, plus the report the simulation ships (169 tests)
f02/results/   generated tables (deterministic, regenerate with the commands below),
               including `split.md`: one owner's share when it holds several streams
```

## The claim in one paragraph

Anyone can open a stream by posting a bond and a small burn; a new stream enters
at weight **0** and earns weight from a score built on fees, distinct paying
clients and retention, smoothed over 90 days. All five market streams share a
fixed **envelope** (`P_open`, carved out of the burn residual) so the f02
guardrail `Σ w ≤ 1` is true by construction for any `w1`/`w2` schedule.
Increases wait a 7-day timelock with a 2-day objection window and are clipped
again at apply time; decreases are immediate. The envelope only grows when
verified fee revenue justifies it — the same gate idea FIP-0118 already uses for
the service stream.

## Quick start

No third-party dependencies, Python 3.10+, for the model, the tests and the indexer. The report
generator needs `matplotlib` and `reportlab` (`pip install matplotlib reportlab`); it is the only
part of the repository that does, and CI installs them in its own job.

```bash
python3 -m unittest discover -s f02/tests -t .   # 169 tests
python3 -m f02.sim.run                           # dynamic scenarios -> f02/results/scenarios.json
python3 -m f02.sim.optimal                       # cost to cap per metric -> f02/results/optimal.md
python3 -m f02.sim.sensitivity                   # break-even pool per parameter -> f02/results/sensitivity.md
```

## The simulation report (M2)

M2 asks for a written report, not only tables: `report/simulation.pdf`, 8-12 pages, with
the raw CSV behind every figure. It is generated, not written:

```bash
python3 scripts/report.py           # re-run the models, rebuild report/simulation.pdf
python3 scripts/report.py --check   # same, and fail if a table no longer matches the runs
```

The report prices one attack plan and then an attacker that re-plans each period, shows
why splitting across streams raises the pool an attack needs, derives the gate, walks the
parameter sweep, prints the recommendation with the reason for each number, and ends with
a section on where the model is wrong. Every figure's CSV is in `report/data/`, and CI
rebuilds the report on each push, so the PDF cannot describe a run the code no longer
produces. What CI compares is the tables and the run outputs, not the PDF's bytes:
font and matplotlib versions move the bytes of an identical document, and a byte check
would fail on a machine change rather than on a number.

## Results (regenerate with the commands above)

Cheapest spend to reach the 40% per-stream cap, versus the $43/day revenue that
cap pays:

| env (honest fee base) | volume | fees | clients | composite |
| --- | --- | --- | --- | --- |
| bootstrap ($40/day) | $27/day (**+$13.8/day**) | $27 (**+$13.8**) | $13.5 (**+$26.9**) | $55 (**−$0.6/day**) |
| mature ($320/day) | $213 (−$2.8) | $213 (−$2.8) | $53.5 (−$0.7) | $431 (−$2.8) |
| bootstrap, free rail | **$0 (+$40.4)** | $27 (+$13.8) | — | — |

A parameter sweep (`f02/results/sensitivity.md`) gives the break-even pool for the
composite metric at the reference environment ($40/day honest fees): **$137/day**
at 50 bps and a $100 ticket, $112 at 25 bps, $264 at 200 bps, $295 at a $500
ticket, $197 if the per-stream cap is raised to 50%. Governance can read the
number it needs off that table.

With an **adaptive attacker** that re-picks its spend every 30 days against the
live scores (`f02/results/adaptive.md`), the picture sharpens: client count alone
is profitable in the bootstrap environment (**+$1.9k** over 180 days), the
fee/volume metrics sit at break-even (**−$0.35k**), and the composite loses
(**−$0.5k**); in the mature environment every attack loses. The 30-day EMA and
7-day timelock, not just the metric, do that work.

Two findings worth the reader's time:

1. **A fee-burn metric is not a stronger metric than FPV while the fee rate is
   uniform** — it is the same share, because every flow is scaled by `1/φ`. It
   only separates where some volume pays no fee, and there it is essential.
2. **The load-bearing parameter is the pool gate, not the metric.** An attack is
   profitable exactly when `P_open > F_honest/(1 − CAP)`. The composite metric
   roughly doubles the attacker's cost, which buys the pool room to run ahead of
   demand; the gate is what keeps that safe.

## Invariants (all tested)

```
Σ open weights ≤ P_open                     (envelope)
P_open + w1 + w2 + BURN_FLOOR ≤ 1           (header)
stream records ≤ 8, counting queued writes  (f02 cap)
w_i ≤ 40% of P_open                         (per-stream cap)
no increase active before its timelock      (delay)
no eviction before MIN_LIFETIME             (tenure)
```

The randomised suite (500 op sequences) caught a real ordering bug during development: two queued
increases, each valid when queued, could exceed the envelope when they landed in
a different order. The fix — clip at apply time, not only at request time — is
in `mechanism.py` and covered by `test_random_sequences`.

## Mutation check

A suite that cannot fail proves nothing. `python3 scripts/mutation_check.py` applies one mutant at a
time to the model, runs the suite that must notice, and restores the source afterwards:

| mutant | what it breaks | caught by |
|---|---|---|
| `weights-may-exceed-one` | the header guardrail accepts `sum(w) > 1` | `test_invariants` |
| `increase-ignores-timelock` | an increase takes effect immediately | `test_invariants` |
| `owner-cap-disabled` | one owner can exceed the 40% pool cap | `test_owner_cap` |

Last run 2026-12-11: 5/5 caught, including the reserve's forfeiture and the payoff plan's challenge.

## The FIP (M3)

`FIP-DRAFT.md` is written so a core contributor can turn it into a numbered FIP
without inventing anything: slot layout, `OpenStream` and handover, the score and
its inputs, the `Attributed` event with its recomputation rules, the f02 change
list, the refusal table, every parameter with its unit and who may change it,
migration and rollback, and the open questions — including the one the indexer
run made impossible to ignore, that the minimum ticket is not priced to what the
cap earns.

## Logs the contract itself emitted (M2 calibration)

`f02/fixtures/real_logs.jsonl` is not a fixture this repository wrote: it is what the real
`FilecoinPayV1` contract emitted when `f02/onchain/RealLogs.t.sol` ran it through deposits,
two rails, settlements, a termination and a hatch settlement in Foundry. Ten of its logs
decode, the fee split holds on every settlement, the operator commission is the declared
`commissionRateBps` of the post-fee amount, `settledUpTo` never rewinds, and the terminated
rail is never settled past its `endEpoch` — `python3 -m f02.indexer.real_logs` checks all of
that and writes `f02/results/real_logs.md`.

What it does not prove is stated there too: there is no chain in a Foundry test, so the
chain coordinates are synthetic (the indexer treats them as opaque keys), and a production
range still needs an archive endpoint and block bounds.

The same file runs the logs through the attribution, and the first thing it shows is the
RFP's own ticket: at the $100 floor nothing is counted (volume yes, clients no); with the
floor removed both rails score and the owner cap binds at 40% because one operator owns
both. That is the ticket and the cap doing their jobs on the contract's logs rather than on
a fixture built to pass.

## The reference indexer (M3)

`f02/indexer/` rebuilds every stream's attribution from Filecoin Pay settlement
logs alone — no trusted writer, no price feed, no third-party package (keccak is
implemented there, so a clean clone runs it):

```bash
python3 -m f02.indexer.demo          # rebuild the tables in f02/results/attribution.md
python3 -m unittest f02.tests.test_indexer
```

It decodes the contract's own `RailCreated`, `RailSettled` and `RailTerminated`
events (topic0 checked against keccak), refuses a log whose
`totalSettled != netPayee + commission + networkFee`, keeps logs keyed by
(blockHash, txHash, logIndex) so a re-delivery changes nothing and a reorg is
rolled back rather than double counted, and emits the `Attributed` event this
repository proposes. Calibration was reset, so the fixtures are synthesised —
but ABI-exact: the same decoder reads them, and every amount split obeys the
contract's arithmetic.

`f02/results/attribution.md` shows the run: five streams, shuffled/paged/
duplicated delivery giving identical answers, one malformed log rejected by
name, one railId conflict, 26 settlements on unbound rails reported and never
scored, and the weights staying under the pool and the 40% owner cap.

The run also prices the ticket, and the number is uncomfortable: a Sybil swarm
of 40 keys at the minimum ticket takes the whole per-stream cap for about $3 a
day of fee, and the ticket that would make the cap cost what it earns is two to
three orders of magnitude above the RFP's $100. That is stated as the honest gap
in `attribution.md` and in `SPEC.md` §8.

## Layout

* `f02/sim/fixed.py` — exact 1e-18 weight arithmetic; `normalise` water-fills and
  can only undershoot the pool, never overshoot.
* `f02/sim/mechanism.py` — the f02 stream table, SWA write path, timelock,
  objection, admission/eviction, and the six invariants.
* `f02/sim/agents.py`, `signals.py`, `run.py`, `optimal.py` — the economics.
* `report/simulation.pdf`, `scripts/report.py` — the M2 report and the generator that keeps it true.
* `FRC-DRAFT.md` — the M3 attribution interface as an FRC-ready text: event, rules, refusals.
* `review/AI-REVIEW.md` — an adversarial review with six findings and the responses; the
external human review is the one M3 item not claimed.

## Limits

Five market slots cannot host a real market; this is a survivable bridge to an
f02 with more records. Retention is unmeasurable for the first 90 days, so the
gate, not the metric, carries that window. Attribution is indexer-recomputed
off the value path. See `SPEC.md` §8.

## Licence

MIT.
