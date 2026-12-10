# FIP-DRAFT — Permissionless market streams in `f02` (the open pool)

| | |
| --- | --- |
| Status | Draft for a core contributor to take forward |
| Requires | FIP-0118 (stream table, `WeightRecord`, `ComputeWeight`, `QuarterlyGateCheck`) |
| Touches | SWA stream table; `f02` stream list guardrail; `FilecoinPayV1` events (read-only) |
| Reference implementation | this repository: `SPEC.md`, `ATTACKS.md`, `f02/sim/`, `f02/indexer/`, `f02/results/` |
| Author | SIMSUE Labs, for Filecoin Public Goods Funding R&D RFP 5 |

This document is the FIP that `SPEC.md` §7 outlines. It is written so that a
reader who has not seen this repository can implement the SWA write path from it,
and so that a core contributor can turn it into a numbered FIP without inventing
anything. Every number marked *initial* is a parameter, not a constant of the
design, and every one is listed once, in §8.

---

## 1. Motivation

The reward budget that pays consensus and service streams is committed, but the
burn residual is not: it is the only part of the reward that no stream competes
for. Five market slots out of eight stream records are a political instrument
today, because every new stream needs an accepted FIP. That
makes the table unable to host experiments that may fail — the reason the service
stream itself needed FIP-0118 as a one-off. This FIP replaces the vote with a
bonded market over a *fixed* envelope carved from the burn residual, so the sum
constraint is true by construction rather than by review.

**Non-goals.** This FIP does not change `w1` (consensus) or `w2` (service), does
not touch `Claim`, `SetShares`, `ReplaceAddress` or the payable tables, does not
deploy a contract to Filecoin Pay, and does not set any market stream's
`Distribution` beyond making it `EXPLICIT` and owned by an escrow.

---

## 2. Terms

| term | meaning |
| --- | --- |
| **record** | one entry in the f02 stream list: `Stream = { id, WeightRecord, Distribution }` (FIP-0118) |
| **slot** | a position 1..8 in the ordered stream list |
| **market slot** | slots 3..7, admitted by this FIP |
| **reserve slot** | slot 8, core streams only, never sold |
| **open envelope `P_open`** | the budget for all market slots together, carved from the burn residual |
| **bond** | capital locked by a stream's opener, held by the SWA's bond vault |
| **crank** | the SWA write that recomputes every market stream's weight (§5) |
| **settlement** | a `FilecoinPayV1.RailSettled` log (read-only input to scoring) |

---

## 3. Stream table layout

```
slot 1  consensus      governed by FIP-0118, unchanged
slot 2  service        governed by FIP-0118, unchanged
slots 3..7  market     this FIP; weight 0 until allocated
slot 8  reserve        core streams only; a market stream may never take it
```

`Σ_{all} w_i ≤ 1` continues to hold at every epoch, as FIP-0118 requires. This
FIP adds a *second* bound that f02 enforces for the market class only:

```
Σ_{i ∈ market} w_i ≤ P_open        (P_open ≤ 5% initially; see §7)
```

Because `P_open` is carved from the burn residual, introducing the market never
reduces an existing payout: burn is the only budget that shrinks.

---

## 4. Admission (`OpenStream`)

```
OpenStream(writer, distribution, bond, declared_weight, class="market")
```

1. **class** must be `market`; `core` is refused for slots 3..7, and `market` is
   refused for slots 1, 2 and 8.
2. **bond**: `B_min = max(BOND_FLOOR, 30 days × w_declared × R̄)`, where `R̄` is the
   trailing 90-day mean daily payout per unit of weight. Refuse `bond < B_min`.
3. **registration burn** `BURN_REG` (initial: 0.5% of `BOND_FLOOR`) to the burn
   address. It is never returned and is the spam price.
4. **slot**: the first free market slot, else the handover rule below, else revert.
   The stream activates at `now + T_lock` — never immediately, so a stream cannot
   be registered at a chosen weight just before a snapshot.
5. **initial weight is 0.** Admission grants a slot, not a share.

### 4.1 Handover (no free slot)

An incumbent is **evictable** when `age ≥ MIN_LIFETIME` and it holds weight 0 for
`IDLE_EVICT`, or when `age ≥ BID_AGE`. The challenger pays

```
handover_price = incumbent.bond × (1 + min(TENURE_BONUS_CAP, age / 365 days))
```

to the incumbent (transfer, not burn: the victim is compensated) and posts its own
bond. The price is the anti-griefing device; an eviction that earns no weight ends
in the challenger's own bond being slashed on exit (§4.2), so churn is negative-sum.

### 4.2 Exit

* voluntary: weight → 0 **immediately** (a decrease is safety-monotone), slot
  frees at `now + T_lock`, bond returns after `EXIT_COOLDOWN`.
* for cause (governance, §6.4 of SPEC): bond slashed to challenger and burn.

---

## 5. Scoring

Every market stream's weight is a deterministic function of on-chain settlements
and the parameters in §8. There is no discretionary scorer and no committee.

### 5.1 Inputs

For stream `i`, over a trailing window `W` (initial 90 days) ending at epoch `E`:

| symbol | definition |
| --- | --- |
| `V_i` | gross settled amount on the rails bound to stream `i` (`totalSettledAmount`) |
| `F_i` | fees kept by the protocol on the same rails: `networkFee + operatorCommission` |
| `C_i` | distinct payers on those rails whose window volume ≥ `MIN_TICKET` |
| `R_i` | share of those clients whose first payment predates `E − RETENTION` and who paid again within `ACTIVE` of `E` |
| `feeWaived` | settlements with `networkFee == 0` contribute volume and clients, `0` to `F_i`, and are tagged (§5.4) |

### 5.2 Score

```
score_i = sqrt(F_i) × sqrt(min(C_i, C_CAP)) × (1 + R_i)     (initial metric, "composite")
```

Compared metrics (the simulation scores all four, `f02/results/summary.md`):
volume (`FPV`), fees, clients, and the composite above. The composite is the one
this FIP proposes: `sqrt` makes one large wash flow buy less than proportionally,
the client term rewards breadth but caps it, and `(1 + R)` pays for the one thing
a wash flow cannot fake without paying for months.

### 5.3 Smoothing and rate limit

* `F_i`, `C_i` are smoothed with an EMA of half-life `EMA_HALF` before scoring;
* one crank can raise a stream's weight by at most `RATE_MAX` of the total reward,
  so no single proposal is a shock;
* decreases are immediate and unlimited (safety-monotone).

### 5.4 Attribution interface (the event any observer can recompute from)

The indexer emits, per `(stream, payer, operator)` and per crank:

```solidity
event Attributed(
    uint256 indexed streamId,
    address indexed payer,
    address indexed operator,
    uint256 volumeUsd,   // 6-decimal USD, gross
    uint256 feeUsd,      // 6-decimal USD, networkFee + operatorCommission
    uint256 epoch        // the crank's epoch
);
```

Rails are bound to a stream by their `validator` (the SRA hook); the pair is
`(payer, validator)`, falling back to `operator` when the validator is zero. A
`(payer, operator)` pair may be bound to exactly one stream — a second binding is
a refusal, not an update. Recomputation rules, all mandatory:

1. a settlement is scored once, keyed by `(blockHash, txHash, logIndex)`;
2. `totalSettledAmount` must equal `netPayeeAmount + operatorCommission + networkFee`,
   else the log is refused by name;
3. a settlement with `settledUpTo` past a rail's `RailTerminated.endEpoch` is refused;
4. a `RailCreated` that repeats a `railId` with different parties is refused; the
   first is kept and the conflict is reported;
5. "USD" means the settlement token is a 6-decimal USD stablecoin. A price feed is
   deliberately *not* read: the score must be a pure function of logs and parameters.

`f02/indexer/` implements exactly these rules, with the refusals covered by tests,
and `f02/results/attribution.md` is a run of it.

---

## 6. Allocation (the crank)

```
target_i = normalise(score_i, P_open, CAP_i)          # water-filling, each ≤ CAP_i
then cap by owner:  Σ_{i: owner} target_i ≤ OWNER_CAP  # 40% of P_open
```

* `normalise` distributes the envelope in proportion to scores, clipping each
  stream at `CAP_i` and redistributing the surplus; the integer remainder is
  **dropped to burn**, never handed out, so the sum can only be below `P_open`.
* a stream below `DUST` earns no weight and starts the `IDLE_EVICT` clock.
* The per-stream cap bounds a record; the **owner cap** bounds an actor. Without
  it, one owner holding several streams takes the whole envelope
  (`f02/results/split.md`: 40% → 73% → 86% → 94% with three to five streams).

---

## 7. The gate on `P_open` (the load-bearing parameter)

An attacker's cost to reach `CAP_i` is `≈ (CAP_i / (1 − CAP_i)) × F_honest` under a
fee-proportional metric, so the attack pays exactly when

```
CAP_i × P_open > cost_to_cap   ⇔   P_open > F_honest / (1 − CAP_i)
```

**Rule.** `P_open` may step up only when verified fee revenue of the market
streams over the trailing 90 days is at least `P_open` over the same window — that
is, the envelope never exceeds the honest demand paying for it:

```
P_open <= F_honest                    # the gate, at the weight the attacker chooses
P_open <= F_honest / (1 - CAP_i)      # the same rule for one stream fixed at the cap
```

The second line is the `1.67 x F` case §7 used to state alone; it is the *loosest*
case, because an attacker picks the weight and a smaller weight pays first.
`f02/results/gate.md` measures both: at `P_open = 1.67 F` a stream at the 40% cap
breaks even, while a stream at a 10% cap earns $56/day on $111 of spend, and an
owner that splits 40% across five streams pays $435 instead of $667 for the same
revenue. So the binding rule is the first line, and it is also what the bootstrap
already implements: with a $100k/day reward pool and $1,000/day of honest fees,
`P <= F` is exactly `P_open <= 1%`.

Bootstrap: `P_open = 1%`, steps of +0.5% per quarter **while `F_honest` covers the
new envelope**, no fixed ceiling — the ceiling is `F_honest / reward`, re-measured
each quarter rather than written as 5%.

`f02/results/optimal.md` shows both sides: with a $40/day honest fee base and a
$108/day pool a volume-metric attacker reaches the cap for $27/day and earns
$43/day; with a $320/day base the same attack costs $214/day. The composite
metric raises the small-base cost to $55/day.

---

## 8. Parameters (initial values, units, who may change)

| parameter | initial | unit | meaning | changeable by |
| --- | --- | --- | --- | --- |
| `P_open` | 1% → 5% ceiling | fraction of reward | market envelope | gate (§7), timelocked |
| `CAP_i` | 40% of `P_open` | fraction of `P_open` | one stream's maximum (a record bound, not an attacker bound — §7, `results/gate.md`) | FIP |
| `OWNER_CAP` | 40% of `P_open` | fraction of `P_open` | one owner's streams together | FIP |
| `MIN_TICKET` | 100, prices dust, not breadth — see §11 | USD per week per client | dust floor | FIP |
| `C_CAP` | 40 | clients | Sybil ceiling on the client term | FIP |
| `W` | 90 | days | scoring window | FIP |
| `RETENTION` | 90 | days | age before a client can be retained | FIP |
| `ACTIVE` | 30 | days | "still paying" window | FIP |
| `EMA_HALF` | 30 | days | smoothing half-life | FIP |
| `RATE_MAX` | 0.3% | fraction of reward per crank | maximum increase | FIP |
| `T_lock` | 7 | days | timelock on increases and admissions | FIP |
| `T_obj` | 2 | days | objection window inside the timelock | FIP |
| `MIN_LIFETIME` | 30 | days | no day-trading of slots | FIP |
| `IDLE_EVICT` | 30 | days at weight 0 | dead streams free their slot | FIP |
| `EXIT_COOLDOWN` | 7 | days | no exit-reenter churn | FIP |
| `BOND_FLOOR` | 30 days of `w × R̄` | FIL | minimum bond | FIP |
| `BURN_REG` | 0.5% of `BOND_FLOOR` | FIL | registration burn | FIP |
| `DUST` | 0 | score | below this, no weight | FIP |

---

## 9. Write path and the four refusals

```
ProposeWeights(epoch, weights[])      any address, posts a bond
  ├─ SWA recomputes the vector from logs + parameters (deterministic)
  ├─ first proposal that matches is accepted; a wrong one is ignored and loses gas
  └─ accepted write is queued for T_lock, with an objection window of T_obj
Challenge(write, recomputation)       anyone, posts a bond
  └─ if upheld: write cancelled, challenger takes half the proposer's bond
Apply(clip = true)                    at queue + T_lock
  └─ weight is clipped again at apply time (queued writes can reorder)
```

The SWA must refuse (revert), not clip, these:

| condition | why |
| --- | --- |
| a `market` write that would make `Σ market > P_open` | the envelope is the design |
| a write to slot 1, 2 or 8 with `class = market` | reserve and governed slots are out of the market |
| `bond < B_min` at admission | Sybil floor is capital, not identity |
| a second binding of a `(payer, operator)` pair | attribution must be a function |
| a weight increase on a stream younger than `MIN_LIFETIME` beyond `CAP_i × age / MIN_LIFETIME` | no early capture |
| an apply that would break `Σ all ≤ 1` | FIP-0118's hard guardrail |

---

## 10. Migration and rollback

1. **Freeze.** On activation, slots 1, 2 and 8 are frozen to their current records;
   no market admission may target them.
2. **Legacy streams.** A stream admitted by an accepted FIP keeps its slot with
   `MIN_LIFETIME = ∞` until its term ends; the slot then converts to a market slot.
3. **Bootstrap.** `P_open = 1%`; the gate (§7) is the only way up; ceiling 5%.
4. **Rollback.** Setting `P_open = 0` halts allocation (weights of market streams
   go to 0 on the next crank by the safety-monotone decrease rule) while leaving
   records and bonds intact; bonds return through the normal exit path. No state
   is destroyed, so rollback is reversible by raising `P_open` again.
5. **No retroactive cuts.** Because `P_open` comes from the burn residual, no
   existing stream's payout decreases when the market is introduced.

---

## 11. Open questions (stated, not hidden)

1. **The ticket prices breadth, not the cap — and that is now measured.**
   `f02/results/attribution.md` shows 40 keys at the $100/week ticket taking the
   whole per-stream cap for about $3/day of fee. `f02/indexer/ticket.py` puts the
   numbers on the three levers:

   | reward $/day | cap earns $/day | ticket that makes the cap cost what it earns | gate's max `P_open` at $1k/day honest fees | bond to hold the cap |
   | --- | --- | --- | --- | --- |
   | 50,000 | 600 | $21,000/week | 3.33% | $18,000 / 30 days |
   | 100,000 | 1,200 | $42,000/week | 1.67% | $36,000 / 30 days (`adversary_budget.md` §1: 30 days of the cap's payout) |
   | 200,000 | 2,400 | $84,000/week | 0.83% | $72,000 / 30 days |

   A ticket of $21k–84k a week is a bond, not a ticket, and no honest data
   provider would pay it: pricing the *admission of a client* to the value of a
   *share of the reward* would empty the market it protects. The composite is
   also concave in fees, so a floor under the attacker's spend removes the
   near-free attack but not its profit at the margin ($187/day at a $100k reward
   and $1k of honest fees, before the bond).

   **The mechanism this FIP adopts for the payout side is a rolling reserve.**
   `f02/indexer/reserve.py` implements it: every attributed payout lands in the
   stream's reserve, releases `H` months behind the epoch it was earned in, and the
   whole reserve forfeits on a proven challenge. Its break-even detection latency is
   `2H` — the attacker loses `H` months of holdback and has been paid only `L - H`
   months, so a 6-month reserve absorbs a year of undetected operation, twice a
   posted bond of the same face value (`f02/results/reserve.md`).

   `f02/indexer/payoff.py` turns that ledger into what a stream is actually paid, and
   `f02/results/attribution.md` prints the holdback and the forfeiture for every stream
   in the fixture at $100k/day of reward: the heaviest stream is paid $44,336 a day,
   holds $7,980,426 at steady state (6.0 months of its own payouts) and loses $5,320,284
   if a challenge lands in month four. The cost is working capital for the honest
   operator (6 months of receivables, 5% of revenue a month at a 10% cost of capital),
   and the FIP states it rather than discovering it.

   **The answer this FIP adopts:** `MIN_TICKET` stays modest and is documented as
   the price of *dust*, not of breadth — the budget run shows a $5/day flow carrying
   the full 40 counted keys on a weekly ticket, and a patient attacker reaching the
   cap for $8.7/day against $26.7 under fee burn
   (`f02/results/adversary_budget.md` §2) — and the gate is a quote with an expiry rather than a
   number — `k` is floored to the measured break-even ratio and re-quoted every
   quarter, because a gate fixed on the day it was measured stops being a gate
   (`f02/results/gate.md`; the same rule is written as `GATE_K` in RFP 4's SPEC §7.4).
   The Sybil defence is the `P_open` gate (§7) — which
   holds the envelope at `F_honest` itself, 1.0% of a $100k/day reward when honest
   fees are $1k/day, not 1.67% and not 3% — plus the bond (§4), which is
   proportional to the weight captured and therefore does not exclude small honest
   operators.

   **A cap is not a defence, and `min(40%, a bound that tracks F_honest)` runs the
   wrong way.** The unprofitable cap is `1 - F_honest/P_open`, and *every smaller
   cap is profitable* (`f02/results/gate.md` §2): lowering the cap hands the
   attacker a cheaper attack, not a dearer one. `CAP_i` stays at 40% to bound a
   record and `OWNER_CAP` to bound an owner, and the attacker is bounded by the
   gate alone. An earlier revision of this FIP said the cap could carry part of
   the defence; the arithmetic says it cannot, and the correction is in §7.

2. **Attribution cost.** `F_i`/`C_i` are cheap off-chain and expensive on-chain. The
   design keeps scoring off the value path (proposers pay gas, a wrong proposal
   loses gas, not funds), but nobody has priced a proposer market.
3. **Bond valuation.** `B_min` uses a trailing payout estimate; a violent FIL price
   move makes it stale. A per-epoch re-quote is left open.
4. **Cartel of five.** `OWNER_CAP` stops one owner with several streams; it cannot
   stop five distinct owners that coordinate. That is inherent to a five-slot
   market, and the reason `P_open` starts small.
5. **Fee-waiver policy.** §5.1 counts `networkFee == 0` settlements for volume and
   clients with zero fee. A fee-waiver programme could therefore buy client breadth
   for free; the tag exists so a future FIP can discount it, but the discount rule
   is not specified here.

---

## 12. Reference implementation and how to check this document

```
f02/sim/            the model: fixed-point weights, the stream table, timelock, attacks
f02/indexer/        the attribution interface: Filecoin Pay logs -> Attributed
f02/tests/          54 tests; the invariant suite runs 500 seeds in ~2 s
f02/results/        every table cited above, regenerated by the commands in README
```

A reviewer can check the three load-bearing claims in five minutes:

1. `python3 -m unittest discover -s f02/tests -t .` — 54 tests pass on a clean clone.
2. `python3 -m f02.indexer.demo` — attribution rebuilt from logs, identical under
   shuffled, paged and duplicated delivery, refusals named.
3. `python3 scripts/mutation_check.py` — break the guardrail, the timelock or the
   owner cap, and the suite fails (3/3 caught).

---

## 13. Change log

| date | change |
| --- | --- |
| 2026-12-11 | first draft: slot layout, envelope and gate, admission, scoring, attribution, f02 changes, parameters, refusals, migration, open questions |
