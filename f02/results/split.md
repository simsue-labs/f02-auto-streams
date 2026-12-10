# One owner, several streams

Pool $108/day, per-stream cap 40%, registration burn $500 amortised over 180 days, cost to reach the per-stream cap $55.0/day (composite, bootstrap).

| attacker streams | share, per-stream cap only | share, owner cap 40% | cost (USD/day) | break-even pool (USD/day) | pays at the reference pool |
| --- | --- | --- | --- | --- | --- |
| 1 | 40% | 40% | $57.8 | $144.4 | no |
| 2 | 73% | 40% | $115.6 | $288.9 | no |
| 3 | 86% | 40% | $173.3 | $433.3 | no |
| 4 | 94% | 40% | $231.1 | $577.8 | no |

**What the owner cap costs an honest operator.** In an even five-slot market each stream holds 20% of the envelope, so an honest owner with one stream (20%) or two (40%) sits under a 40% owner cap and loses nothing; a third stream is where the cap bites. That is the trade: the rule never touches an operator below two streams and clips a three-stream concentration to 40%. `test_honest_cost_of_the_owner_cap` measures both sides.

With the shipped per-stream cap the attacker's share grows with every stream it registers, because each record is capped and nothing caps the owner. With an owner cap at 40% the extra streams buy nothing: cost rises linearly while the share is flat, so the best response is one stream, and the cap finally binds the actor rather than the record. This is the same conclusion as the sibling RFP's client cap: a cap that does not bind the economic actor is a suggestion.

