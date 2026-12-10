# Attack analysis

Every number below comes from `f02/sim` and is reproducible with the two commands
in the README. Units are USD/day; the pool is 3% of the block reward
($108/day in the model), the network fee is 50 bps, the per-stream cap is 40% of
the pool, and the minimum counted ticket is $100/month.

The comparison is not "which metric is honest" but **what it costs to reach the
cap**, because the cap is the most an attacker can win.

| attack | what it does | cost basis | where it is stopped |
| --- | --- | --- | --- |
| wash trading | pays itself through Filecoin Pay to accumulate volume | the network fee on the round trip | per-stream cap, `sqrt(F)`, pool gate |
| Sybil streams | registers many streams / many client keys | bond per slot, `MIN_TICKET` per client, `C_CAP` | 5 slots, `OWNER_CAP`, bond, client floor |
| cartel | several writers pay each other's clients | fees on every leg, retention window | `CAP_i`, `C_CAP`, retention |
| scorer collusion | two scorers agree on a false vector | nothing — scoring is deterministic | no discretion to sell |
| slot griefing | evicts productive streams to resell | handover price + bond + idle clock | handover price, `MIN_LIFETIME` |
| flash signal | one huge payment just before a crank | 90-day EMA, rate limit, timelock | smoothing + delay |

## 1. Wash trading

A wash trader settles volume `V` and gets `V` back; what it loses is the fee
`φV` plus the opportunity cost of the capital in flight.

**Volume metric.** Score is proportional to `V`, so one dollar of fee buys
`1/φ = 200` dollars of score. In the bootstrap environment (honest fee base
$40/day) the attacker reaches the 40% cap for **$27/day** and earns $43/day:
**+$13.8/day, profitable**.

**Fee metric.** Same cost in this model, because every flow pays the same rate —
the two metrics are the same share (see `SPEC.md` §3). The fee metric only wins
where part of the volume is free:

| env | metric | free rail | cost to cap | revenue at cap | profit/day |
| --- | --- | --- | --- | --- | --- |
| bootstrap | volume | 100% | **$0** | $43.2 | **+$40.4** |
| bootstrap | fees | 100% | $27 | $43.2 | +$13.8 |
| mature | volume | 100% | **$0** | $43.2 | **+$40.4** |
| mature | fees | 100% | $213 | $43.2 | −$2.8 |

That row is the argument for counting **fees, not gross volume**: as soon as any
rail can settle without paying the network fee, a volume metric hands the pool
to whoever finds that rail, at zero marginal cost.

**Composite metric.** With `sqrt(F)·sqrt(C)·(1+R)` the same attacker needs
**$55/day** (40 minimum-ticket clients plus the fee base) to reach the cap:
**−$0.55/day** — break-even at worst, and negative once the registration burn is
amortised. In the mature environment it needs $431/day against $43 of revenue.

**The real defense is the gate, not the metric.** Cost to cap is
`≈ CAP/(1−CAP) × F_honest`, so an attack pays exactly when
`P_open > F_honest/(1−CAP)`. The sim shows both sides: bootstrap ($40/day base,
$108 pool) is profitable at the cap under a volume metric; mature ($320/day
base) is not. `P_open` must therefore step up only as verified fees grow —
`SPEC.md` §6.3.

## 2. Sybil streams and Sybil clients

* **Slots.** Five market slots, one bond each (`B_min` ≥ 30 days of the declared
  weight's payout). A Sybil set of `k` streams locks `k·B_min` for at most
  `k/5` of the market, and streams at weight 0 for 30 days become evictable.
* **One owner, many streams.** The per-stream cap is a cap on a record. With
  the per-stream cap alone, one owner holding one to four streams takes
  **40% → 73% → 86% → 94%** of the envelope (`results/split.md`), because
  nothing caps the owner. `OWNER_CAP = 40%` holds it at 40% while the cost
  keeps rising (`k × $55/day` to reach each stream's cap plus `k × $500` burn),
  so a second stream is pure waste. Five *distinct* owners that collude can
  still take the envelope; that needs a cross-owner cartel test, which is
  outside the f02 surface this RFP may change.
* **Client keys.** Under a clients-only metric the attack is *cheaper*, not more
  expensive: **$13.5/day** for the 40 keys that reach the cap in the bootstrap
  case, because a minimum-ticket client only has to exist. That is why the
  composite caps the client term at `C_CAP = 40` and multiplies it by `sqrt(F)`.
* **Splitting.** Splitting one wash payer into `n` keys multiplies the client
  term by `sqrt(n)` but costs `n × MIN_TICKET × φ` per month, so the optimal
  split is bounded and the `C_CAP` ceiling makes it uninteresting above 40.

## 3. Cartel

Five slots, 40% cap: three colluding writers can hold 100% of the envelope.
Nothing in the metric prevents that — it is a property of a five-slot market.
What the design does is make the cartel **pay** for it:

* every member must out-earn honest demand to keep weight, and weight decays
  toward the cartel's own fee base if external clients leave;
* the pool gate keeps the prize small until real demand exists, so a cartel that
  forms early captures $P_open over a small fee base, not a large one;
* the handover price lets an outsider buy into the cartel's slot at the
  incumbent's bond plus tenure, so a cartel must defend its slots continuously.

Residual risk: a cartel with genuine external demand is not a cartel, it is a
successful set of streams, and the mechanism is supposed to pay it.

## 4. Scorer collusion

There is no scorer. Weight is a pure function of public settlement events and a
published parameter file; any proposer that posts a different vector is ignored
by the SWA's own recomputation, and an objection can cancel a queued write and
take half the proposer's bond. Governance keeps only the safety powers in
`SPEC.md` §6.4, none of which can pick a winner.

## 5. Slot griefing

Evict → resell → repeat is negative-sum: the challenger pays the incumbent's
bond plus a tenure bonus (transferred, so the victim is compensated), the new
stream starts at weight 0 with a 7-day timelock, and it must then earn weight
from clients. Each cycle costs a bond, a burn and seven days of zero revenue. In
the dynamic simulation the cartel that files/handovers pays the registration
burn and never recovers it (`profit −$5.6k` over 180 days in the mature case).

## 6. Flash manipulation

Scores are 90-day EMAs of daily flows; a single large payment moves the EMA by
`α ≈ 1/90` and decays. Increases are rate-limited to 0.3% of the reward per
crank and delayed 7 days with a 2-day objection window. The largest weight a
one-day spike can buy is therefore `0.3%` and it takes at least two cranks to
reach the 40% cap, by which time the EMA has fallen.

## 7. What the design does not fix

* a determined attacker with real external demand is indistinguishable from an
  honest stream, and should be;
* if the network fee goes to zero on all rails, the fee term loses its meaning
  and only `MIN_TICKET` and retention remain — the pool gate should then be
  tightened, not the metric changed;
* five slots cannot host a real market; the design is a bridge to a future
  f02 with more records, not a substitute for one.
