# Attribution rebuilt from settlement logs (fixture chain)

`python3 -m f02.indexer.demo` regenerates this file. The chain is synthetic but
ABI-exact: the same `decode_log` that reads a real Filecoin Pay log reads these,
and every amount split satisfies `totalSettled = net + commission + networkFee`.

Scored at epoch **618,400** over a 90-day window; 2577 logs accepted, 1 rejected, 1 railId conflict(s), 26 settlements on unbound rails.

## Per stream

| stream | owner | volume $ | fee $ | clients | retention | score | weight |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 3 | `…0a11ce` | 38,280 | 382 | 25 | 100% | 195.41 | 0.006131 |
| 4 | `…000b0b` | 34,400 | 172 | 10 | 0% | 41.47 | 0.003066 |
| 5 | `…0a11ce` | 445,000 | 2,225 | 1 | 100% | 94.34 | 0.002960 |
| 6 | `…005b1b` | 51,000 | 255 | 40 | 100% | 201.99 | 0.012000 |
| 7 | `…0a11ce` | 28,650 | 143 | 15 | 100% | 92.71 | 0.002909 |

Weights sum to 0.027066 of a 0.03 pool (the rest is burn). Owner share of the pool: `…000b0b` 10.2%, `…005b1b` 40.0%, `…0a11ce` 40.0% (cap 40%).

History seen from epoch 100,000: retention is only meaningful for clients whose first payment is inside it.

## What the run checks

- the same logs delivered shuffled, in shuffled pages, and with a third of them
  delivered twice give **identical** volumes and weights;
- stream 5's volume equals an independent count of its schedule (445,000 USD);
- the 91 emitted `Attributed` logs decode back to the pair totals they encode;
- every weight set stays under the pool and under the 40% owner cap.

## What it refuses, and says so

- rejected logs: 1 — rail 1093 log 8583:2575: settled 1000 != net 900 + commission 50 + network 40
- railId conflicts kept as first-writer-wins: 1
- settlements skipped: none
- unbound rails (outside the market): 26 settlements, $1,040 — reported, never scored

## What the reserve pays, and what a challenge costs

`f02/indexer/payoff.py` puts the `Reserve` ledger in front of these weights: 6 months of a stream's payouts are held back, released in order, and forfeited whole when self-dealing is proven. At $100,000 a day of reward:

| stream | payout $/day | holdback held at 18 months | caught in month 4 — forfeited | paid to the attacker |
| --- | --- | --- | --- | --- |
| 3 | $22,652.35 | $4,077,423 | $2,718,282 | $0 |
| 4 | $11,328.60 | $2,039,147 | $1,359,432 | $0 |
| 5 | $10,936.19 | $1,968,514 | $1,312,342 | $0 |
| 6 | $44,335.70 | $7,980,426 | $5,320,284 | $0 |
| 7 | $10,747.16 | $1,934,489 | $1,289,660 | $0 |

The heaviest stream (stream 6, 44.34% of the pool) is paid $44,336 a day and holds $7,980,426 at steady state — 6.0 months of its own payouts, which is the honest operator's working capital, stated rather than implied.

Every stream in the table is **paid in full** when it is honest (the reserve only moves *when*, not *whether*), and **paid nothing** when a challenge lands inside the holdback: the attacker loses the 4 months it accrued and the stream stops accruing afterwards. That is why the break-even detection latency is `2 x H` = 12 months, not `H` (`f02/results/reserve.md` derives it as `I x (L - 2H)`).

The bond and the reserve are the same money written two ways: a posted bond is refundable while the attacker is undetected, a reserve is not. A FIP that wants strength quotes the reserve; one that wants capital quotes the bond. Both must state the six-month burden on honest operators.

## What this cannot know

* **Prices.** USD assumes the settlement token is a 6-decimal stablecoin. Reading a
  price oracle would make the score depend on something outside the logs.
* **Ownership.** Two payers funded by one wallet are two clients here. The mechanism
  prices that with the ticket floor and the fee, not with cluster analysis; the
  owner cap only binds streams that declare the same owner.
* **Ownership, again.** The client cap counts keys: a Sybil swarm of 40 keys at the
  minimum ticket reaches the per-stream cap in this fixture, and the ticket is the
  only thing that makes that expensive (below).


## What the ticket can and cannot do

Stream 6 in the fixture is 40 keys paying exactly the minimum ticket; it takes the
whole per-stream cap (40% of the envelope) for $2.83 a day of network fee. The obvious answer is a
bigger ticket. `f02/indexer/ticket.py` works out what that would buy, and it is less
than it looks: the composite is concave in fees, so a floor under the attacker's
spend removes the near-free version of the attack, not the profit at the margin.

| reward $/day | cap earns $/day | break-even ticket (weekly, 0.5%, 40 keys) | gate's max `P_open` at $1,000/day honest fees | bond to hold the cap |
| --- | --- | --- | --- | --- |
| 50,000 | 600 | $21,000/week | 3.33% | $18,000 for 30 days |
| 100,000 | 1,200 | $42,000/week | 1.67% | $36,000 for 30 days |
| 200,000 | 2,400 | $84,000/week | 0.83% | $72,000 for 30 days |

At today's $100 ticket the near-free attack earns about $187 a day at a $100k/day reward and $1k/day of honest fees; at the break-even ticket the same attack earns nothing and
still holds the cap. Three levers, and only one of them is a ticket:

* **`MIN_TICKET`** prices *breadth* (the `sqrt(C)` term). Priced to the cap it is
  $21k–84k a week, which no honest data provider would pay: that ticket is a bond, not
  a ticket, and it would empty the market it is meant to protect.
* **the `P_open` gate** bounds what the market pays at all: with $1k/day of honest fees
  the gate holds `P_open` at 1.67% of a $100k/day reward, not 3%. This is the
  load-bearing defence, and it is quarterly, not per-stream.
* **the bond** is proportional to the weight captured ($36k locked for 30 days to hold
  the cap at those numbers), which prices the arbitrage as capital rather than as fees
  and does not fall out of reach of small honest operators.

The honest conclusion for the FIP: keep `MIN_TICKET` modest and say it prices breadth
only; do not present it as the Sybil defence. The defence is the gate plus the bond,
and the cap should be read as `min(40%, something that tracks F_honest)`.
