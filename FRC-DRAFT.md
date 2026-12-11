# FRC-DRAFT — `Attributed`: recomputable attribution for automatic streams

**Status:** draft for discussion, not submitted · **Interface version:** 1 · **Reference
implementation:** `f02/indexer/` in this repository · **Written against:** Filecoin Pay
`FilecoinPayV1`, the version pinned in `f02/fixtures/real_logs.jsonl` and `f02/onchain/`.

This document is the RFP 5 milestone 3 item that says: *"The attribution interface as a
draft FRC text: `Attributed(...)` event, recomputation rules, fee-waiver tagging, and a
reference indexer … Acceptance: the FRC draft describes every field and every refusal; a
reader who has not seen this repository can implement the SWA write path from it."*

It is written to be implementable without reading this repository: every field has a type
and an encoding, every number has a rule, and every refusal has a name and a reason. Where
the reference implementation had to choose between two defensible readings, the choice is
stated with what it costs.

---

## 1. The problem this interface solves

Filecoin Pay settles a rail: a payer's funds move to a payee, minus a network fee and an
operator commission. A settlement log says **how much** moved; it does not say **which
market stream** the flow belongs to, because a rail is a payment channel, not a market
position. Any scheme that pays a share by weight therefore has to rebuild the mapping
(rail → stream → owner) from logs alone, and then rebuild the same numbers anyone else
would rebuild, or the share is whatever the writer says it is.

This document defines the event that carries the result (`Attributed`) and the rules that
make the result checkable. Three properties are the point of it:

1. **Deterministic.** The numbers depend on the set of logs, never on delivery order,
   pagination, or duplication.
2. **Log-complete.** Everything needed is in Filecoin Pay's own events plus one registry
   binding (rail → stream), which is itself a log.
3. **Refusable.** A log the rules cannot score is named and dropped, not silently
   included — an indexer that only ever adds is an indexer nobody can audit.

## 2. The event

```solidity
event Attributed(
    uint256 indexed streamId,   // market stream the flow belongs to
    address indexed payer,      // rail payer (the funder)
    address operator,           // rail validator/operator the pair is keyed on
    uint256 volumeUsdE6,        // gross settled volume attributed, 1e-6 USD
    uint256 feeUsdE6,           // network fee + operator commission, 1e-6 USD
    uint256 epoch               // Filecoin epoch the attribution is computed at
);
```

Signature for topic0: `Attributed(uint256,address,address,uint256,uint256,uint256)`.

| field | type | encoding | meaning, exactly |
| --- | --- | --- | --- |
| `streamId` | `uint256` (indexed) | topic 1 | The market stream the flows were bound to at `epoch`. Indexed so a consumer can filter one stream's history without decoding every log. |
| `payer` | `address` (indexed) | topic 2, left-padded | The rail's `payer` from `RailCreated`. The unit a "distinct client" is counted in. |
| `operator` | `address` | data word 0 | The rail's `validator` if set, else its `operator` — the same field the registry binding uses (see §4.1). Not indexed: it is not a filter key in practice, and an index costs a topic. |
| `volumeUsdE6` | `uint256` | data word 1 | Σ `totalSettled` over the settlements attributed to this (stream, payer, operator) triple in the window, scaled to 1e-6 USD. Gross: the fee is **not** subtracted, because the score needs volume and fee separately. |
| `feeUsdE6` | `uint256` | data word 2 | Σ (`networkFee` + `operatorCommission`) over the same settlements, 1e-6 USD. **Waived fees contribute 0** — see §5. |
| `epoch` | `uint256` | data word 3 | The epoch the window closes at. Two events with the same triple and different `epoch` are both valid; they are different windows, and a consumer takes the one it needs. |

What is deliberately absent, and why:

* **No weight, no share, no score.** A weight is a function of the whole population
  (normalisation, caps) and of parameters that governance may change; putting it in the
  event would freeze a policy into a log. The event carries the measurements, the policy
  computes the share.
* **No token decimals or price.** "USD" assumes the settlement token is a USD stablecoin
  with the token's own decimals; no price feed is read, because a score that depends on a
  price is no longer a pure function of the logs.
* **No `net` and no `commission` split.** `feeUsdE6` is the sum of the two; the split is
  already in `RailSettled` for anyone who wants it, and no rule here treats them
  differently (an operator's commission and the network fee both mean "this flow paid").

## 3. The window, and why epoch arithmetic is in the interface

Filecoin epochs are 30 seconds, so a day is 2880 epochs. Every window is expressed in
epochs, never in wall-clock time, so that two indexers synchronised to different clocks
agree:

| window | definition | default |
| --- | --- | --- |
| scoring window | `at_epoch - 90 days ≤ settled_up_to ≤ at_epoch` | 90 days |
| retention window | a client's *first* payment is at most 90 days before `at_epoch` | 90 days |
| active window | that client paid again inside the last 30 days | 30 days |

`settled_up_to` is the rail's `RailSettled.settledUpTo` — the watermark the settlement
covers — **not** the block the log was mined in. Using the block would make the same
settlement land in different windows depending on congestion, and the numbers would stop
being reproducible.

## 4. Recomputing, step by step

Inputs: the full log stream of the Filecoin Pay contract (or an archive range), and the
registry bindings.

### 4.1 Fold the rails

Read, in chain order, `RailCreated` and `RailTerminated`:

* `railId` → (payer, payee, token, operator, validator, commissionRateBps, createdBlock,
  endEpoch).
* **A railId is written once.** A second `RailCreated` with a *different* party set is a
  contradiction: keep the first, report the conflict, do not overwrite. (Reference:
  `RailRegistry.conflicts`; the demo run reports one.)
* A `RailTerminated` for an unseen rail is kept as a late termination and reported, not
  dropped.
* The **pair** a binding refers to is `(payer, validator)`, falling back to
  `(payer, operator)` when `validator` is zero. Rails created for other purposes have no
  validator; without the fallback they would vanish from attribution, which is a silent
  loss rather than a refusal.

### 4.2 Bind pairs to streams

A registry entry is `(streamId, owner, [(payer, operator), ...])`. Two rules make the
binding a function:

* one pair belongs to at most one stream — a pair bound twice is an error, not a
  preference;
* one stream has at most one owner.

The binding itself is a log (the `OpenStream` record in `SPEC.md`), so a reader can replay
it and check who bound what, when.

### 4.3 Score each settlement

For each `RailSettled` in the window, in chain order:

1. **Refuse if unscoreable** (§6). A refused settlement is counted in a report line, never
   in a stream's numbers.
2. Resolve `railId → pair → streamId`. A settlement whose pair is bound to no stream is
   **unbound**: it is reported with its volume and never scored. (This is not an error —
   most Filecoin Pay flows will never be in a market — but it must be visible, because an
   indexer that silently ignores 90% of volume is indistinguishable from one that lost it.)
3. Add `totalSettled` to `V` and (`networkFee + operatorCommission`) to `F` for that
   (stream, payer) key.

### 4.4 Score the stream

With `F` = fee, `V` = volume, `C` = distinct payers whose **window** volume is at least the
ticket, `R` = retention, all over the scoring window:

```
C  = |{ payer : windowVolume(payer) ≥ MIN_TICKET }|
R  = |{ payer ∈ C : firstPayment(payer) ≤ at_epoch − 90d and lastPayment(payer) > at_epoch − 30d }| / |C|
score = sqrt(F) × sqrt(min(C, CLIENT_CAP)) × (1 + R)
```

`firstPayment` and `lastPayment` are taken over the **whole history seen**, not just the
window: a client whose first payment predates the window is a returning client, and a rule
that forgets that makes every long-lived stream look new.

### 4.5 Share and caps

```
raw_i    = score_i / Σ score_j                 (all open streams)
weight_i = min(raw_i, CAP)                      (per stream, default 40%)
owner_o  = min(Σ weight_i for i of o, OWNER_CAP) (default 40%)
```

If the owner cap binds, the withheld share is **burned**, not redistributed — redistribution
would reward an owner for being capped. The reference implementation's `allocate_by_owner`
does this and the demo run shows two owners sitting exactly at 40.0%.

### 4.6 Emit

Emit one `Attributed` per (stream, payer, operator) triple at `epoch = at_epoch`. Emitting
per triple rather than per stream is what lets a consumer recompute `C` and `R` without
trusting the writer's client count.

## 5. Fee waivers

A rail may settle volume while charging **no** fee (a free tier, a waived rail, an operator
running at zero commission). The rule:

* **volume counts** — `volumeUsdE6` includes waived volume, because the market's purpose is
  to measure demand, and demand that pays nothing is still demand;
* **fee does not** — `feeUsdE6` adds 0 for a waived settlement, because otherwise a stream
  could mint score by settling against itself at a zero price;
* a consumer must therefore treat `volumeUsdE6` and `feeUsdE6` as independent
  measurements, never as proportional (fee ≈ rate × volume). The reference runs price this
  reading explicitly: with a free rail available, the volume metric's cost to the cap falls to zero and the fee-based metrics do not move (`f02/results/optimal.md`, the
  `free rail 100%` rows). That asymmetry is the reason the composite metric — not volume
  alone — is the recommended one.

What is **not** defined here, and should be before this becomes an FRC: whether a fee
waiver granted by governance should be tagged on the event (a boolean) rather than
inferred from `feeUsdE6 == 0`, which cannot distinguish "waived" from "settled at a
rounding-zero amount". The reference implementation infers; this document recommends the
tag if the FRC is accepted.

## 6. Refusals, by name

Each refusal is a report line with a count, never a silent skip.

| name | when | why it is not scored |
| --- | --- | --- |
| `unknown-rail` | a `RailSettled` for a railId with no `RailCreated` | the parties are unknown, so the stream cannot be resolved; scoring it would attribute volume to nobody |
| `settled-after-termination` | `settledUpTo > endEpoch` | the rail was not running for that period; paying it would credit a stream for time it had ended |
| `malformed-log` | a topic of ours with the wrong number of topics/words, dirty address high bytes, or non-hex data | a log that disagrees with its own shape cannot be read consistently; the decoder refuses rather than guessing |
| `rail-conflict` | a second `RailCreated` for one railId with a different party set | first writer wins; the conflict is reported so a reader can see the registry disagreed |
| `pair-bound-twice` | one (payer, operator) pair bound to two streams | attribution would depend on iteration order, which breaks §1 |
| `stream-two-owners` | one stream bound to two owners | the owner cap would be evaded by aliasing |
| `unbound-pair` | a scoreable settlement whose pair is bound to no stream | not an error; reported with volume, never scored |

The demo run (`f02/results/attribution.md`) produces one of each of `malformed-log`,
`rail-conflict` and 26 unbound settlements, so the refusal paths are exercised rather than
asserted.

## 7. What a conformant consumer must do

1. Decode `Attributed` by topic0 = keccak of the signature in §2, and check the emitter
   address — anyone can emit any topic.
2. Keep logs keyed by `(blockHash, txHash, logIndex)` so a re-delivery changes nothing and
   a reorg is rolled back rather than double counted.
3. Take `volumeUsdE6`/`feeUsdE6` as measurements, and apply §4.4–§4.5 itself if it needs a
   share; do not accept a weight from an untrusted party.
4. Report, per window: refused counts by name, unbound volume, and the parameters used
   (§8), because a share without its parameters is not reproducible.

## 8. Parameters, and who may change them

| parameter | default | changed by |
| --- | --- | --- |
| scoring window | 90 days | governance (FIP) |
| retention / active window | 90 / 30 days | governance (FIP) |
| `MIN_TICKET` | $100 per 7 days | governance (FIP) |
| `CLIENT_CAP` | 40 | governance (FIP) |
| `CAP` / `OWNER_CAP` | 40% / 40% | governance (FIP) |
| epoch per day | 2880 | fixed by the chain |

A parameter change is retroactive only from its activation epoch: a consumer must record
the activation epoch it used, or two consumers will disagree about the same window.

## 9. Reference implementation and its honesty

`f02/indexer/` implements every rule above, and `python3 -m f02.indexer.demo` regenerates
`f02/results/attribution.md` from a fixture chain that is ABI-exact (the same decoder reads
a real Filecoin Pay log). The run: five streams, 2,577 logs accepted, shuffled/duplicated
delivery giving identical weights, 91 `Attributed` logs decoding back to their pair totals,
owner shares of 10.2% / 40.0% / 40.0% against a 40% cap.

Three limits are stated rather than hidden:

* **The fixture chain is synthetic.** Calibration was reset, so no live range exists to
  replay; the decoder reads the real contract's ABI, but the numbers in the demo are a
  fixture's. A production indexer needs an archive endpoint and block bounds (both are
  configuration, not logic).
* **The ticket is not priced to the cap.** A Sybil swarm of 40 keys at $100/week buys the
  whole per-stream cap for about $3/day of fee. `f02/results/attribution.md` shows that on
  the run, and `SPEC.md` §8 states it as the design's honest gap.
* **`validator` vs `operator` is a choice.** The binding keys on the validator with an
  operator fallback. That is stated in §4.1 because a consumer that keys on the operator
  alone will attribute differently on rails that have both.

## 10. Open questions for the FRC

1. Should the fee-waiver tag be a field (§5), and who sets it?
2. Should `Attributed` carry the settlement count, so a consumer can spot a stream whose
   volume arrives in one settlement from one whose volume arrives in a thousand?
3. Is `epoch` the right window key, or should the event carry the window bounds
   (`windowStart`, `windowEnd`) so a consumer cannot pick the wrong pair of windows?
4. Should the owner cap burn or hold the withheld share? Burning is defensible and easy to
   verify; holding it for later redistribution is defensible and much harder to verify.
5. Does a rail that changes its operator mid-life belong to the old stream, the new one, or
   both for the period each held? The reference implementation scores per pair, which makes
   it the third answer.
