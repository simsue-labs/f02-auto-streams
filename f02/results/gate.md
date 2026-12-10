# The gate, verified: `P_open <= F_honest`, not `1.67 x F_honest`

FIP §7 derives the gate from one stream holding the 40% cap:

```
CAP x P_open > CAP/(1-CAP) x F   <=>   P_open > F_honest / (1-CAP)
```

At `CAP = 40%` that is `P_open > 1.67 x F_honest`, and §11 reads the cap as
`min(40%, a bound that tracks F_honest)`. This run checks both readings against
the same arithmetic at *every* cap, and against an owner that splits.

## 1. Profit by cap, at five pool ratios

Honest fee base F = $1,000/day. Cells are profit $/day at that cap and pool ratio.

| P_open / F | CAP 10% | CAP 20% | CAP 30% | CAP 40% | CAP 50% |
| --- | --- | --- | --- | --- | --- |
| 0.50x | -61 | -150 | -279 | -467 | -750 |
| 1.00x | -11 | -50 | -129 | -267 | -500 |
| 1.67x | 56 | 84 | 72 | 1 | -165 |
| 2.00x | 89 | 150 | 171 | 133 | 0 |
| 3.00x | 189 | 350 | 471 | 533 | 500 |

Return on the attacker's spend (profit / spend), same grid:

| P_open / F | CAP 10% | CAP 20% | CAP 30% | CAP 40% | CAP 50% |
| --- | --- | --- | --- | --- | --- |
| 0.50x | -0.55 | -0.60 | -0.65 | -0.70 | -0.75 |
| 1.00x | -0.10 | -0.20 | -0.30 | -0.40 | -0.50 |
| 1.67x | 0.50 | 0.34 | 0.17 | 0.00 | -0.17 |
| 2.00x | 0.80 | 0.60 | 0.40 | 0.20 | 0.00 |
| 3.00x | 1.70 | 1.40 | 1.10 | 0.80 | 0.50 |

The same 40% of the envelope, split over k streams:

| streams k | spend $/day | profit at P=1x | profit at P=1.67x | gate allows P up to |
| --- | --- | --- | --- | --- |
| 1 | 667 | -267 | 1 | 1.667x F |
| 2 | 500 | -100 | 168 | 1.250x F |
| 3 | 462 | -62 | 206 | 1.154x F |
| 5 | 435 | -35 | 233 | 1.087x F |
| 10 | 417 | -17 | 251 | 1.042x F |
| 50 | 403 | -3 | 265 | 1.008x F |

## 2. The break-even cap is `1 - F_honest / P_open`, and every cap below it profits

| P_open / F | break-even cap `1 - F/P` | profit at a 1% cap | profit at the 40% cap |
| --- | --- | --- | --- |
| 1.00x | 0.0% | -0 | -267 |
| 1.20x | 16.7% | 2 | -187 |
| 1.67x | 40.1% | 7 | 1 |
| 2.00x | 50.0% | 10 | 133 |
| 3.00x | 66.7% | 20 | 533 |

## 3. What this does to the two sentences in the FIP

**`P_open <= F_honest / (1-CAP)` is the gate for one stream at the cap, and it is
the loosest case, not the binding one.** At `P_open = 1.67 F` a stream at the 40%
cap breaks even, but a stream at a 10% cap earns $56/day on $111 of spend — a 50% return on the attack.
Since an attacker chooses the weight, the gate has to hold at the weight they
choose, which is the smallest one that pays: `P_open <= F_honest`.

**`min(40%, a bound that tracks F_honest)` runs the wrong way.** The unprofitable
cap is `1 - F/P` *and every smaller cap is profitable*, so a rule that lowers the
cap when the fee base is thin hands the attacker a cheaper attack, not a dearer
one. A cap can bound a record and an owner (which is what the FIP needs it for);
it cannot bound an attacker, and the FIP should stop saying it can.

**The bootstrap value is already right; the step-up rule is not.** §7 starts
`P_open` at 1% and steps it +0.5%/quarter to a 5% ceiling while the gate passes.
With `F_honest = $1,000/day` and a $100,000/day reward pool, `P_open <= F`
means `P_open <= 1%` — so the bootstrap is exactly the correct gate, and the
ceiling of 5% is five times the safe envelope. The gate should be evaluated as
`P_open <= F_honest / reward` every quarter, and the ceiling removed or tied to
the measured fee base rather than fixed at 5%.

## 4. Splitting: the owner cap does not save the 1.67x gate

`OWNER_CAP` caps an owner at 40% of the envelope but not the number of streams,
and the cost of 40% falls from `0.67 F` on one stream to `0.40 F` on many:

| streams | spend for 40% | profit at P = 1x F | profit at P = 1.67x F |
| --- | --- | --- | --- |
| 1 | $667 | $-267 | $1 |
| 2 | $500 | $-100 | $168 |
| 3 | $462 | $-62 | $206 |
| 5 | $435 | $-35 | $233 |
| 10 | $417 | $-17 | $251 |
| 50 | $403 | $-3 | $265 |

Splitting cannot make the attack pay at `P = F` (the column stays negative), and
it sharply increases what a 1.67x envelope pays. That is the second reason the
gate has to be `P <= F`, and it costs the FIP nothing to adopt: the number is
the one it already bootstraps with.


## 5. What the composite does depends on the honest population

The closed form above is the fee-linear metric. Under the composite a full key
swarm (`C_CAP = 40` counted clients, full retention) needs
`(w/(1-w))^2 x F x C_honest / 40` in fees, so whether it is cheaper or dearer than
the linear form turns on how many clients the honest remainder has:

| honest clients | score factor vs a 40-key swarm | spend at w = 40%, P = 1.67F | vs linear $667 |
| --- | --- | --- | --- |
| 12 | 0.55x | $133 | cheaper |
| 25 | 0.79x | $278 | cheaper |
| 40 | 1.00x | $444 | cheaper |
| 64 | 1.26x | $711 | dearer |
| 100 | 1.58x | $1,111 | dearer |

The baseline of §1 is a **fee-linear** metric — the shape the FIP's inequality
assumes. Against the *volume* metric the same attack is dearer because it must burn
fees rather than move volume, and that is the effect `f02/results/optimal.md`
measures. Against a fee-linear baseline the square root makes a sub-cap weight
cheaper: at 25 honest clients the swarm pays **$278 instead of $667** for the cap,
so the profit in §1 is a lower bound, not a ceiling. Neither factor travels across
populations, so the FIP should not quote one as if it did.
What does travel is the gate: whatever the metric does to the *cost*, the attack
pays at `P > F_honest` and fails at `P <= F_honest`, because revenue is `w x P` and
the smallest `w` is the one that profits first.

## Reproduce

```
python3 scripts/gate_run.py                # rewrites this file
python3 -m unittest f02.tests.test_gate    # 13 tests
```
