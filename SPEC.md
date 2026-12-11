# SPEC — Automatic new streams in the SWA

Status: draft for review (Filecoin PGF R&D, RFP 5)
Scope: mechanism design + specification for `f02` and the SWA, attack analysis,
simulation. No production contracts, no governance vote.

---

## 0. The gap this closes

Registering a stream in `f02` is already an on-chain write by the SWA, but
governance convention requires an accepted FIP for every new stream. That makes
the stream table a legislative instrument: slow, conservative, and unable to
host experiments that may fail. Bittensor's alternative is proven at scale —
anyone registers a subnet by paying a burn, and emissions follow a market
signal instead of a vote.

This document specifies the equivalent for Filecoin, under three constraints
that Bittensor does not have:

1. `Σ_{i≥1} w_i ≤ 1` must hold **at every epoch**, including mid-transition;
2. `f02` holds at most **8 stream records**; a slot is a scarce, revocable right;
3. every SWA write passes a **timelock and an objection window**, so the design
   must be correct while queued, not only after activation.

The answer is a **bounded, bonded slot market** feeding a **delayed allocation
rule over a fixed open-pool envelope**: admission is permissionless but
capital-costly, allocation is automatic but rate-limited, and the envelope
makes the sum constraint true by construction rather than by check.

---

## 1. Objects

```
Stream      = { id, WeightRecord, Distribution }          (FIP-0118, unchanged)
Slot        = position 1..8 in the f02 stream list
OpenSlot    = slots 3..7                                   (5 market slots)
ReserveSlot = slot 8                                       (core streams only)
Envelope    = w_open(e) = Σ_{i in OpenSlots} ComputeWeight(W_i, e)
```

| Slot | Holder | Weight source | Evictable |
| --- | --- | --- | --- |
| 1 | Consensus | FIP-0118 ramp (`w1`) | no |
| 2 | Service (SRA) | FIP-0118 gate steps (`w2`) | no |
| 3–7 | Anyone (bonded) | auto-allocation (§4) | yes, after min lifetime |
| 8 | Reserved | core stream, FIP only | no |

Two governed schedules keep their own `WeightRecord`s. The open slots share a
**single envelope** whose cap is a protocol parameter:

```
P_open(e) ≤ 1 − w1(e) − w2(e) − BURN_FLOOR
BURN_FLOOR = 1% (never distributed, keeps the residual meaningful)
```

`P_open` starts at 1% and steps up only through the gate in §6.3.

**Why an envelope instead of global renormalisation.** If open weights were
normalised against the whole reward, every change to `w1`/`w2` would silently
rescale every open stream, and the sum constraint would depend on order of
evaluation. With a fixed envelope, the open table is scaled inside its own
budget; `w1`, `w2` and burn move independently, and the header invariant is
true for any schedule FIP-0118 chooses.

---

## 2. Admission (permissionless, capital-costly)

### 2.1 Opening a stream

Any address may call `OpenStream(writer, distribution, bond, declared_weight)`.

* **Writer**: the address that will update the stream's `EXPLICIT` distribution
  (FIP-0118 keeps this role). It may equal the opener.
* **Bond**: `B_min = max(BOND_FLOOR, 30 days × w_declared × R̄)` where `R̄` is the
  trailing 90-day mean daily stream payout per unit weight. The bond is held by
  the SWA's bond vault, not by f02.
* **Registration burn**: a small, fixed burn `BURN_REG` (initially 0.5% of
  `BOND_FLOOR`) sent to the burn address. It prices spam and is never returned.
* **Admission grants a slot, not a share.** A new stream enters at weight 0 and
  earns weight over subsequent allocation rounds (§4). This removes the
  classic attack of registering at a chosen weight right before a snapshot.

### 2.2 Slot allocation

```
if a market slot is FREE:            occupy it, activation at now + T_lock
else if an incumbent is evictable:   pay the handover price, activation at now + T_lock
else:                               revert (table full, nobody evictable yet)
```

An incumbent is **evictable** when `age ≥ MIN_LIFETIME` (30 days) and it is not
the holder of the reserve slot. The challenger must pay

```
handover_price = incumbent.bond × (1 + min(TENURE_BONUS_CAP, age / 365 days))
```

to the incumbent, and post its own bond. The price is the anti-griefing device:
evicting a productive stream costs the challenger the stream's bond plus its
tenure bonus, which is transferred, not burned, so a victim is compensated
rather than punished. A challenger that evicts and then fails to earn weight
loses its own bond on exit (§2.4), so slot churn is negative-sum for griefers.

### 2.3 Sybil resistance

* one bond per slot, and there are five market slots — a Sybil set of `k`
  streams costs `k × B_min` in locked capital, for at most `k/5` of the market;
* the burn component is unrecoverable, so registering and abandoning is a loss;
* weights are allocated from *clients and fees*, not from registration count,
  so `k` empty streams earn nothing while still paying bond opportunity cost;
* a stream that holds weight 0 for `IDLE_EVICT` (30 days) becomes evictable
  regardless of age.

### 2.4 Exit

* voluntary exit: weight goes to 0 **immediately** (a safety-monotone write),
  the slot frees at `now + T_lock`, and the bond returns after `EXIT_COOLDOWN`
  (7 days) to prevent exit-reenter churn;
* forced exit for cause (§6.4): bond slashed to the challenger and the burn.

---

## 3. What sets a share — and what does *not*

The RFP asks for a metric "other than or alongside volume" that is costly to
fake. The honest finding of this work is that **fee burn alone is not that
metric**, and saying so is more useful than pretending otherwise:

> **Claim (uniform fee rate).** If every settled dollar pays the same network
> fee `φ`, then a share computed from gross volume and a share computed from
> fee burn are the *same* share, because every participant's score is scaled by
> the same `1/φ`. Fee burn is strictly better only where some volume pays no
> fee (waived rails, free tiers, operator-side fee waivers) — there it is the
> only metric that does not count unpayable volume.

This is why the proposed metric is multiplicative and includes a term the
attacker cannot buy at the fee rate:

```
S_i = sqrt(F_i) · sqrt(min(C_i, C_CAP)) · (1 + R_i)
```

| term | meaning | why it is costly to fake |
| --- | --- | --- |
| `F_i` | EMA of network fees paid by attributed clients (USD/day) | a wash payment burns the fee and gets nothing back; `sqrt` makes the marginal dollar buy less |
| `C_i` | EMA of distinct paying client keys above `MIN_TICKET` ($100/week) | each counted client must move real money every week; splitting a wash flow into keys pays only up to `C_CAP = 40` |
| `R_i` | share of clients still paying after 90 days | cannot be bought at all; it must survive 90 days of fees |

**How much of the score is actually bought with money.** `C` and `R` are not free, but they
are cheap: a client at exactly `MIN_TICKET` that also paid once ~90 days earlier satisfies both
for a fee of 0.5% x $200 = **$1.00**, and `C_CAP = 40` bounds the purchase at roughly **$40 per
window** — less than one day of the model's pool. So the terms that carry the defence are `F`
and the gate, not `C` and `R`; a governance that reads the formula as "clients and retention
protect us" is reading it backwards. `ATTACKS.md` §1 says the same in the attack framework, and
`review/AI-REVIEW.md` finding 1 is where this was raised.
| `C_CAP` | client-count cap | stops a Sybil swarm from owning the score with minimum tickets |
| `OWNER_CAP` | 40% of `P_open` per owner, across all its streams | stops one owner from multiplying the per-stream cap by registering more streams (`results/split.md`) |

`sqrt(F)` is the analogue of Bittensor's `(1 − MinerBurned)` adjustment: it
cannot be bypassed by changing where the reward goes, and it makes the marginal
attacker dollar less efficient than the marginal honest dollar.

### 3.1 Attribution

`F_i` and `C_i` are computed over the `(payer, operator)` pairs bound to stream
`i`, using FIP-0118's registry format. Bindings are declared by the stream
writer, unique per pair, and **self-dealing is detected by cost, not by
judgement**: a pair whose payer and payee are funded from the same wallet
cluster still pays the network fee, still needs `MIN_TICKET`, and still needs
90 days of retention to score. The mechanism does not try to prove intent; it
prices it.

A future FRC can add the attribution interface the RFP asks for: an event
`Attributed(uint256 indexed streamId, address indexed payer, address indexed
operator, uint256 volumeUsd, uint256 feeUsd, uint256 epoch)` (amounts in 6-decimal
USD) emitted by the indexer and re-derivable from Filecoin Pay settlement events,
so any observer can recompute a share without trusting the writer.

`f02/indexer/` is that reference implementation: it decodes `RailCreated`,
`RailSettled` and `RailTerminated` from the contract's own event shapes, folds
them into rail -> (payer, operator), rebuilds F/C/retention over the window,
applies the same `normalise` + owner cap as the model, and emits the event
above. `f02/results/attribution.md` is a run of it. Two rules it enforces that
the prose only implied: a settlement whose split does not add up is refused by
name, and a settlement past a rail's `endEpoch` is not credited.

---

## 4. Allocation and the timelock

Every `ALLOC_PERIOD` (7 days) the SWA runs one crank:

```
for each open stream:  target_i = normalise(S_i, P_open, cap_i)
for each owner:        if Σ_{i in owner} target_i > OWNER_CAP:  scale that owner's
                       targets down and redistribute the surplus to other owners
for each open stream:  if target_i < w_i:  write now                 (down)
                       else:                queue write(now + T_lock) (up)
```

* **Down is immediate.** Lowering a weight can never break the header invariant
  and is the safety direction, so it is not delayed. A stream that loses its
  clients starts losing weight within one crank.
* **Up waits `T_lock` (7 days) and can be objected to for `T_obj` (2 days).**
* **Rate limit:** one increase per stream per crank, at most
  `RATE_MAX = 0.3% of the block reward` (10% of the initial envelope).
* **The cap binds the owner, not the record.** A per-stream cap alone is a cap
  on a data record; with five open slots one owner may register five streams.
  `results/split.md` measures it: with the per-stream cap only, one owner's
  share of the envelope goes 40% → 73% → 86% → 94% as it holds one to four
  streams; with `OWNER_CAP = 40%` it stays at 40% and the extra streams only
  add cost (`k × $55/day` plus `k × $500` burn), so one stream is the best
  response. This is the same lesson as the client cap in the sibling RFP: a cap
  that does not bind the economic actor is a suggestion.
* **The gate bounds one actor, and the pair is priced separately.** `P_open <= k x
  F_honest` answers "at what pool does one attacker profit". Two coordinated owners
  target 80% of the pool across two records; `results/adversary_budget.md` prices them
  at $160/day of spend for $86.4/day of revenue in the bootstrap environment (and
  $4,000 for $2,400 at the reference scale), so the pair loses on the fee bill rather
  than on the gate. The share actually paid is also below the target: a share above
  `OWNER_CAP` is withheld and **burned**, never redistributed (redistribution would
  reward being capped), so the cartel rows describe intent, not payment.
* **Apply-time clamp:** when a queued write lands, it is clipped to
  `P_open − Σ other weights`. A write that was valid when queued can become too
  large when another write lands first; the clamp makes the envelope true for
  every activation order. (This is not theoretical: the randomised test suite
  found exactly this ordering bug during development, and the clamp is the fix.)

### 4.1 The invariant, stated precisely

For every epoch `e` and every state reachable by any sequence of the operations
in §2–§4:

```
(1) Σ_{i in open} w_i(e) ≤ P_open
(2) P_open + w1(e) + w2(e) + BURN_FLOOR ≤ 1
(3) |Stream records| ≤ 8      (active + exiting + queued registrations)
(4) w_i(e) ≤ CAP_i = 40% of P_open, and Σ_{i in one owner} w_i(e) ≤ OWNER_CAP = 40% of P_open
(5) no increase is active before queued_epoch + T_lock
(6) no incumbent is evicted before MIN_LIFETIME
```

(1) is maintained by the per-stream cap, the reserved-room check at request
time and the clamp at apply time. (2) holds because `P_open` is a parameter
bounded by `1 − w1 − w2 − BURN_FLOOR` at every step in §6.3. (3) is enforced by
counting queued registrations when computing table occupancy — a queued write
can never overcommit the table. (4)–(6) are direct checks in the write path.

All six are exercised in `f02/tests/test_invariants.py`, including randomised
op sequences over 120 seeds.

---

## 5. Scoring: who computes, who checks

The RFP asks who scores, how scorers are selected and kept honest, and how
collusion is handled. The design removes discretionary scoring entirely:

* the score is a **pure function of on-chain events** (Filecoin Pay settlements)
  and a published parameter file;
* any address may post the computed weight vector with a bond (`ProposeWeights`);
  the SWA accepts the *first* proposal that matches its own deterministic
  recomputation, so a proposer that lies is simply ignored and loses gas;
* disagreement is handled by the **objection window**, not by a committee:
  anyone can challenge a queued write with a bond, showing the recomputation
  that contradicts it; if upheld, the write is cancelled and the challenger
  takes half the proposer's bond;
* the residual role of governance is **safety only**: pause the market, raise or
  lower `P_open` through §6.3, and force-exit a stream that breaks the law of
  the mechanism (e.g. a proven exploit). It cannot pick a winner.

Collusion between scorers is therefore not profitable: there is nothing
discretionary to sell. Collusion between stream writers is the cartel case in
`ATTACKS.md`, and it is priced by fees and retention like any other wash.

---

## 6. Safety rails

| Rail | Value (initial) | Purpose |
| --- | --- | --- |
| `CAP_i` | 40% of `P_open` | one stream cannot own the market |
| `RATE_MAX` | 0.3% of reward per crank | no weight shock from a single proposal |
| `MIN_LIFETIME` | 30 days | no day-trading of slots |
| `T_lock` | 7 days | same order as the SWA's existing timelock |
| `T_obj` | 2 days | objection window inside the timelock |
| `MIN_TICKET` | $100/week per counted client | dust floor — it does **not** price breadth; `C_CAP` and the gate do (`f02/results/adversary_budget.md` §2.2) |
| `C_CAP` | 40 clients | Sybil ceiling |
| `IDLE_EVICT` | 30 days at weight 0 | dead streams free their slot |
| `EXIT_COOLDOWN` | 7 days | no exit-reenter churn |
| `BURN_FLOOR` | 1% of reward | residual stays meaningful |

### 6.3 The pool gate (the load-bearing parameter)

An attacker's cost to reach the per-stream cap is approximately

```
cost_to_cap ≈ (CAP_i / (1 − CAP_i)) × F_honest          (fee-proportional metric)
```

so the attack pays exactly when

```
CAP_i × P_open > cost_to_cap   ⇔   P_open > F_honest / (1 − CAP_i)
```

**Design rule:** `P_open` may step up only when the verified fee revenue of the
open streams over the trailing 90 days is at least `(1 − CAP_i) × P_open_over the
same window`. This is the open-pool analogue of FIP-0118's `QuarterlyGateCheck`
for `w2`: the market grows only as fast as the demand that justifies it.

The simulation in `results/optimal.md` shows both sides of this rule: with a
$40/day honest fee base and a $108/day pool, a volume-metric attacker reaches
the cap for $27/day and earns $43/day (profitable); with a $320/day base the
same attack costs $214/day (unprofitable). The composite metric raises the cost
to $55/day in the small-base case, which is what lets the pool run ahead of
demand without handing the market to a wash trader.

### 6.4 Emergency override

Governance may pause new admissions and cancels without a vote, because those
only *shrink* the market. Restoring or raising anything goes through the normal
timelock. This asymmetry is deliberate: a pause that requires a vote is a pause
that arrives too late.

---

## 7. Migration and the required FIP

1. **Phase 1 freeze.** Consensus and service streams keep their records. No
   open stream may take slot 1, 2 or 8.
2. **Bootstrap.** `P_open = 1%`, gate steps of +0.5% per quarter while the gate
   in §6.3 passes; ceiling 5% until a later FIP raises it.
3. **Legacy streams.** A stream registered by an accepted FIP before this
   change is pinned to its slot with `MIN_LIFETIME = ∞` until its term ends;
   when it ends, the slot converts to a market slot. No existing payout is
   reduced by the introduction of the market, because `P_open` is carved from
   the burn residual, not from `w1`/`w2`.
4. **The FIP would contain:** the slot layout and reserve, the envelope and its
   gate, the admission/bond/eviction rules, the score function and its
   parameters (`MIN_TICKET`, `C_CAP`, retention window), the write path
   (`ProposeWeights`, timelock, objection), and the f02 changes below.

### 7.1 f02 changes

* keep the ordered stream list, `WeightRecord` and `ComputeWeight` exactly as
  FIP-0118 defines them;
* add a per-stream `class` field (`core` | `market`) that the SWA sets at
  registration and f02 never interprets — it exists so the guardrail check can
  enforce `Σ market weights ≤ P_open` in addition to `Σ all weights ≤ 1`;
* expose `P_open` as a readable SWA-set bound so f02 can reject a write that
  would exceed it (defence in depth: the SWA already clips, f02 refuses);
* no change to `Claim`, `SetShares`, `ReplaceAddress` or the payable tables.

The market stream's `Distribution` is `EXPLICIT` with its writer being the
stream's own escrow contract, so payouts to whoever the stream designates stay
outside f02 — the same shape as the service stream.

---

## 8. Limitations and open questions

* **Retention needs history.** For the first 90 days no stream can have
  `R_i > 0`, so the early market is effectively `sqrt(F)·sqrt(C)`; the gate in
  §6.3 is what keeps that window safe rather than the metric.
* **Attribution is indexer-dependent.** `F_i`/`C_i` are recomputable but not
  cheap to recompute on-chain; the design keeps scoring off the value path, so
  the cost falls on proposers, and a wrong proposal loses gas rather than funds.
* **Bond valuation.** `B_min` uses a trailing payout estimate; a violent change
  in the FIL price makes the bond stale. A per-epoch re-quote (bond top-up or
  eviction eligibility) is left as an open parameter.
* **Cartel of five.** The owner cap stops one owner from taking the envelope
  with several streams, but it cannot stop five distinct owners that coordinate:
  they can still hold 100% of the envelope. That is inherent to a five-slot
  market and is the reason `P_open` starts small; a larger market needs more
  slots and a cartel test that looks across owners, which needs an f02 change
  beyond this RFP.
* **The minimum ticket prices breadth, not the cap.** In the attribution run, 40
  keys paying exactly $100/week take the whole per-stream cap for about $3/day of
  fee. A ticket priced to the cap's value would be $21k–84k a week
  (`f02/indexer/ticket.py`), which is a bond, not a ticket, and would exclude the
  honest long tail. The defence is therefore the `P_open` gate (§6.3, which holds
  the envelope at `F_honest` — 1.0% of a $100k/day reward when honest fees are
  $1k/day, not 1.67% and not 3%) plus the bond (§2.1; $36k locked for 30 days at the
  FIP's reference scale, derived as 30 days of the cap's payout in
  `f02/results/adversary_budget.md`) to
  hold the cap at those numbers), not the ticket. **The cap cannot carry any of
  it**: the unprofitable cap is `1 - F_honest/P_open` and every smaller cap is
  profitable, so `min(40%, something that tracks F_honest)` lowers the attacker's
  cost rather than raising it (`f02/results/gate.md` §2). `CAP_i` stays at 40% to
  bound a record and `OWNER_CAP` to bound an owner's total; the attacker is
  bounded by the gate alone. Stated here because a reviewer will ask why the
  ticket does not close the attack, and the honest answer is that it cannot.
* **The 8-slot cap is the real limit.** This design makes the cap survivable,
  not irrelevant.

---

## 9. Reproduce

```
python3 -m unittest discover -s f02/tests -t .     # the whole suite, 156 tests
python3 -m f02.sim.run                             # dynamic scenarios
python3 -m f02.sim.optimal                         # cheapest path to the cap
python3 -m f02.sim.budget                          # all six attacks, one parameter set
python3 -m f02.sim.split                           # one owner, several streams
```
