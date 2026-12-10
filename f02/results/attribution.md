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

## What this cannot know

* **Prices.** USD assumes the settlement token is a 6-decimal stablecoin. Reading a
  price oracle would make the score depend on something outside the logs.
* **Ownership.** Two payers funded by one wallet are two clients here. The mechanism
  prices that with the ticket floor and the fee, not with cluster analysis; the
  owner cap only binds streams that declare the same owner.
* **Ownership, again.** The client cap counts keys: a Sybil swarm of 40 keys at the
  minimum ticket reaches the per-stream cap in this fixture, and the ticket is the
  only thing that makes that expensive (below).


## The ticket, not the client cap, is what prices the cap

Stream 6 in the fixture is 40 keys paying exactly the minimum ticket; it takes the
whole per-stream cap (40% of the envelope) for $2.83 a day of network fee. That is the shape of the attack,
so the question is what the ticket would have to be for the cap to cost what it earns.
With the cap worth `0.4 x P_open x reward` a day, holding it for the retention window
needs `CLIENT_CAP` clients paying `fee_rate` of the ticket each period:

| reward $/day | cap earns $/day | ticket needed (weekly, 0.5%, 40 keys) |
| --- | --- | --- |
| 50,000 | 600 | $21,000 |
| 100,000 | 1,200 | $42,000 |
| 200,000 | 2,400 | $84,000 |

The RFP's $100 ticket is two to three orders of magnitude below that.
Either the ticket is indexed to the cap's value, or the client-count term stops being
dominant (`CLIENT_CAP` much larger, or `sqrt(C)` replaced by something that needs
breadth *and* history), or `P_open` starts far below 3%. The mechanism cannot run on a
fixed dollar ticket if the reward moves against the dollar — that is the honest gap.
