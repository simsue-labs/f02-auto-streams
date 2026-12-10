# The adversary budget

Every number `ATTACKS.md` argues is generated here, from one parameter set (`f02/sim/budget.py`, `Params`). Fee rate, caps, ticket, rate limit and clocks are the same numbers in every scale; only the reward, the bond (which is derived: 30 days of the cap's payout) and the honest market change. The model's own pool is 3% of a $3,600/day reward ($108/day); the FIP's reference scale is a $100k/day reward with $1k/day of honest fees.

| scale | pool (USD/day) | bond `B_min` (USD) | honest fees (USD/day) | pool at the gate's maximum |
| --- | --- | --- | --- | --- |
| bootstrap | 108 | 1,296 | 40 | 67 |
| mature | 108 | 1,296 | 320 | 533 |
| reference | 3,000 | 36,000 | 1,000 | 1,667 |

## 1. What each attack costs, and what it can win

| attack | what it buys | cost (USD/day) | revenue ceiling (USD/day) | profit (USD/day) | where it is stopped |
| --- | --- | --- | --- | --- | --- |
| wash trading (fees) — bootstrap | 40% of the pool for one record | 26.7 | 43.2 | 13.8 | pool gate, per-stream cap |
| wash trading (composite) — bootstrap | 40% of the pool for one record | 34.8 | 43.2 | 5.6 | pool gate, per-stream cap, sqrt(fees) |
| sybil clients (clients metric) — bootstrap | 40% of the pool with minimum-ticket keys | 1.9 | 43.2 | 38.5 | C_CAP, sqrt(fees) in the composite, pool gate |
| sybil streams (one owner, 5 records) — bootstrap | 40% of the pool, then no more | 31.3 | 43.2 | 11.9 | OWNER_CAP, bond per record, registration burn |
| cartel (2 owners) — bootstrap | 80% of the pool across 2 records | 160.0 | 86.4 | -79.2 | the fee bill for the share it takes; the gate |
| cartel (3 owners) — bootstrap | 98% of the pool across 3 records | 1960.0 | 105.8 | -1862.5 | the fee bill for the share it takes; the gate |
| slot griefing (4 cycles / 180d) — bootstrap | nothing: the victim is paid, the slot starts at zero | 126.3 | 0.0 | -126.3 | handover price + tenure, MIN_LIFETIME, idle clock |
| flash payment (100x honest base, one day) — bootstrap | 0.3% of the pool per day at most | 22.2 | 0.3 | -21.9 | 90-day EMA, rate limit, timelock + objection |
| wash trading (fees) — mature | 40% of the pool for one record | 213.3 | 43.2 | -172.9 | pool gate, per-stream cap |
| wash trading (composite) — mature | 40% of the pool for one record | 411.0 | 43.2 | -370.6 | pool gate, per-stream cap, sqrt(fees) |
| sybil clients (clients metric) — mature | 40% of the pool with minimum-ticket keys | unreachable | 43.2 | unreachable | C_CAP, sqrt(fees) in the composite, pool gate |
| sybil streams (one owner, 5 records) — mature | 40% of the pool, then no more | 153.0 | 43.2 | -109.8 | OWNER_CAP, bond per record, registration burn |
| cartel (2 owners) — mature | 80% of the pool across 2 records | 1280.0 | 86.4 | -1199.2 | the fee bill for the share it takes; the gate |
| cartel (3 owners) — mature | 98% of the pool across 3 records | 15680.0 | 105.8 | -15582.5 | the fee bill for the share it takes; the gate |
| slot griefing (4 cycles / 180d) — mature | nothing: the victim is paid, the slot starts at zero | 126.3 | 0.0 | -126.3 | handover price + tenure, MIN_LIFETIME, idle clock |
| flash payment (100x honest base, one day) — mature | 0.3% of the pool per day at most | 177.8 | 0.3 | -177.5 | 90-day EMA, rate limit, timelock + objection |
| wash trading (fees) — reference | 40% of the pool for one record | 666.7 | 1200.0 | 530.6 | pool gate, per-stream cap |
| wash trading (composite) — reference | 40% of the pool for one record | 871.1 | 1200.0 | 326.1 | pool gate, per-stream cap, sqrt(fees) |
| sybil clients (clients metric) — reference | 40% of the pool with minimum-ticket keys | unreachable | 1200.0 | unreachable | C_CAP, sqrt(fees) in the composite, pool gate |
| sybil streams (one owner, 5 records) — reference | 40% of the pool, then no more | 448.7 | 1200.0 | 751.3 | OWNER_CAP, bond per record, registration burn |
| cartel (2 owners) — reference | 80% of the pool across 2 records | 4000.0 | 2400.0 | -1605.6 | the fee bill for the share it takes; the gate |
| cartel (3 owners) — reference | 98% of the pool across 3 records | 49000.0 | 2940.0 | -46068.3 | the fee bill for the share it takes; the gate |
| slot griefing (4 cycles / 180d) — reference | nothing: the victim is paid, the slot starts at zero | 3211.1 | 0.0 | -3211.1 | handover price + tenure, MIN_LIFETIME, idle clock |
| flash payment (100x honest base, one day) — reference | 0.3% of the pool per day at most | 555.6 | 9.0 | -546.6 | 90-day EMA, rate limit, timelock + objection |

## 2. The gate, checked rather than quoted

`SPEC.md` §6.3 and FIP §11 say an attack pays exactly when `P_open > F_honest/(1-CAP)`. Put the envelope at that maximum and the attacker's spend to reach the cap equals the cap's revenue — the margin is the registration burn and nothing else:

| scale | pool as modelled | pool at the gate's max | fee spend to the cap | cap revenue | profit/day |
| --- | --- | --- | --- | --- | --- |
| bootstrap | 108 | 66.7 | 26.7 | 26.7 | -2.8 |
| mature | 108 | 533.3 | 213.3 | 213.3 | -2.8 |
| reference | 3,000 | 1,666.7 | 666.7 | 666.7 | -2.8 |

### 2.1 Retention: what patience costs

Retention is the only term a wash flow cannot buy on the day it starts, and it can be bought with time — 90 days of continuous tickets. The composite metric therefore prices a hit-and-run attacker and a patient one very differently:

| env | metric | attacker's retention | cost to cap (USD/day) | profit/day |
| --- | --- | --- | --- | --- |
| bootstrap | fees | R=0 (new keys) | 26.7 | 13.8 |
| bootstrap | fees | R=0.4 (as honest) | 26.7 | 13.8 |
| bootstrap | fees | R=1 (kept paying 90 days) | 26.7 | 13.8 |
| bootstrap | composite | R=0 (new keys) | 34.8 | 5.6 |
| bootstrap | composite | R=0.4 (as honest) | 17.8 | 22.6 |
| bootstrap | composite | R=1 (kept paying 90 days) | 8.7 | 31.7 |
| mature | fees | R=0 (new keys) | 213.3 | -172.9 |
| mature | fees | R=0.4 (as honest) | 213.3 | -172.9 |
| mature | fees | R=1 (kept paying 90 days) | 213.3 | -172.9 |
| mature | composite | R=0 (new keys) | 411.0 | -370.6 |
| mature | composite | R=0.4 (as honest) | 209.7 | -169.3 |
| mature | composite | R=1 (kept paying 90 days) | 102.8 | -62.3 |

### 2.2 The ticket period

A counted client must settle the ticket once per period, so a client costs `ticket / period x fee rate` of fees per day. The columns show why the ticket is not a defence against a funded attacker: $5/day of fees carries 10 keys on a one-day ticket and the full 40 on a weekly or monthly one. Once the flow pays for 40 tickets the period stops mattering entirely; the ticket prices dust, and `C_CAP` plus `sqrt(F)` are what bound breadth.

| env | reading | clients a $5/day flow carries | flow that carries 40 clients (USD/day) | cost to cap, fee metric | cost to cap, composite | composite profit/day |
| --- | --- | --- | --- | --- | --- | --- |
| bootstrap | $100/day | 10 | 20.00 | 26.7 | 34.8 | 5.6 |
| bootstrap | $100/week (SPEC §3/§6) | 40 | 2.86 | 26.7 | 34.8 | 5.6 |
| bootstrap | $100/month (old §3) | 40 | 0.67 | 26.7 | 34.8 | 5.6 |
| mature | $100/day | 10 | 20.00 | 213.3 | 411.0 | -370.6 |
| mature | $100/week (SPEC §3/§6) | 40 | 2.86 | 213.3 | 411.0 | -370.6 |
| mature | $100/month (old §3) | 40 | 0.67 | 213.3 | 411.0 | -370.6 |

## 3. What the budget says

1. **The gate is the only thing that decides whether an attack pays.** Every metric's cost to reach the cap is a multiple of the honest fee base, so `P_open > F_honest/(1-CAP)` is profitable whatever the metric (§2: at the maximum the profit is the burn). Bootstrap pays (+$13.8/day under fee burn); mature does not (−$172.9); the reference scale at the 3% envelope pays too (+$530.6/day), which is why the FIP quotes the envelope at `F_honest` — $1,000 at $1k/day of fees, not 3% of a $100k/day reward.
2. **The composite buys delay, not immunity.** For a hit-and-run attacker it raises the cost of the cap from $26.7 to $34.8/day; for one that keeps 40 keys paying for 90 days (retention 1) it is *cheaper* than fee burn — $8.7/day against $26.7 — because the same flow that pays the fee also buys the client term (§2.1). Retention is a multiplier on a base the attacker already had to earn, not the whole defence; in the mature market the patient composite attacker still pays $102.8/day for $43.2.
3. **Breadth under a clients-only metric is the cheapest attack in the table** ($1.9/day for the cap at bootstrap): `C_CAP` is what stops it, and in a mature market 40 counted keys against 160 honest ones cannot reach the cap at all.
4. **A second record for the same owner buys nothing.** `OWNER_CAP` binds the actor, so five records cost five bonds and five burns for the same 40% — and the cartel that replaces honest demand pays for the whole envelope in fees it must actually burn ($160/day for $86 of revenue at two owners).
5. **Griefing and flash are not priced by the metric at all.** Griefing is negative-sum because the victim is compensated and the slot starts at weight 0 (−$126.3/day over four cycles, with the bond derived as `B_min`); a one-day spike buys one rate-limit step (0.3% of the pool) for $22/day of fee, and the spike has decayed by the time enough steps have landed to reach the cap.

## 4. Reproduce

```
python3 -m f02.sim.budget          # rewrites this file and the json
python3 -m unittest f02.tests.test_budget -v
```

