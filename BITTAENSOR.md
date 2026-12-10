# Bittensor's dTAO, Taoflow, and what Filecoin should copy

The RFP asks for a comparison with Bittensor's dTAO/Taoflow experience. The
short version: Bittensor tried the flow signal the RFP describes, ran it for
about seven months, and **reverted to a price signal in June 2026**; the parts
worth copying are the registration burn, the smoothing, and the emission gate —
not the flow metric itself.

## Timeline (verified against Bittensor docs and reporting)

| Date | Change | What the emission share reads |
| --- | --- | --- |
| Feb 2025 | dTAO launch (first dTAO block 4,920,351) | EMA of the subnet's alpha price |
| Nov 2025 | "Taoflow" | net TAO flows: staking in minus unstaking out, per-block EMA |
| Jun 2026 | reverted | EMA price (`SubnetMovingPrice`) × `(1 − MinerBurned)`, with a gate |

Under Taoflow the score was

```
S_i ← (1 − a)·S_i + a·(net_flow_i)      a ≈ 3.2e-6 per 12 s block
z_i = max(S_i − L, 0)                   sustained outflows clip to zero
share_i = z_i / Σ z_j
```

with `a` giving roughly a 30-day half-life (an effective window near 87 days).
Three details did real security work: protocol-generated flows were excluded,
swaps did not count (only staking), and unstaking recorded an equal and opposite
outflow, so exit erased the score that entry built.

The June 2026 model is price-based: `share_i ∝ p_i·(1 − b_i)`, normalised over
emission-enabled subnets, where `p_i` is the EMA price and `b_i` is
`MinerBurned` — the share of the last tempo's miner incentive withheld because
it went to subnet-owner hotkeys. A gate (`theta` = the 32nd-highest adjusted
share, recomputed every 360 blocks) reduces weak subnets before the final
normalisation.

Registration is a floating burn: the price halves every 360 blocks and is
multiplied by 1.26 on each successful registration, clamped between 0.0005 and
100 TAO. The burn is swapped into the subnet pool and the resulting alpha is
removed from supply — sunk, never refunded. Subnets that opt into collateral set
`collateral_lock_share` to lock part of that payment as stake instead.

## What maps to f02, and what does not

| Bittensor | This design (f02) | Note |
| --- | --- | --- |
| registration burn, floating price | registration burn + bond, fixed `B_min` with a burn component | f02 slots are 8, not unbounded: price must also reflect *slot* scarcity, so the bond (refundable minus slash) sits beside the burn (sunk) |
| subnet slot, unbounded | 5 market slots + reserve | the cap is the binding constraint; the design makes it survivable |
| EMA of flows / EMA of price | EMA of fees, clients, retention | fees are the protocol's own revenue, which is the Filecoin analogue of "demand that costs something" |
| `max(S − L, 0)` clip | dust gate + `IDLE_EVICT` | both stop dead streams from holding a slot at near-zero score |
| `share_i ∝ p_i(1−b_i)` | `sqrt(F)·sqrt(C)·(1+R)` | `(1 − MinerBurned)` is a multiplicative penalty the operator cannot dodge; `(1 + R)` is the same idea for retention |
| theta gate on weak subnets | `P_open` gate on trailing verified fees | both refuse to pay a stream whose demand does not justify it |
| alpha price as signal | **rejected** | f02 has no per-stream token and should not create one: a token price would let a stream buy its own share through its own market, which is exactly the wash problem with extra steps |

## Lessons that changed this design

1. **A flow signal is gameable and was abandoned.** Taoflow's net-staking-flow
   metric ran from Nov 2025 to Jun 2026 and was replaced. The RFP's framing
   ("net staking flows under Taoflow") describes a mechanism Bittensor no longer
   uses. Copying it wholesale would repeat a known reversal.
2. **Smoothing is the main defence, not the choice of variable.** Both regimes
   rely on a long EMA (30-day half-life) and a gate. The design keeps both.
3. **Exclude protocol-generated movement.** In Filecoin terms: fee waivers,
   operator-side rebates and protocol-paid volume must not count as demand. The
   attribution interface must tag them.
4. **Exit must erase score.** Unstaking erases a subnet's score in Bittensor;
   here, a stream's EMA decays with a 90-day half-life once its fees stop, and a
   voluntary exit drops its weight to zero immediately.
5. **A refundable bond and a sunk burn do different jobs.** Bittensor's burn
   prices the *event*; a bond prices *behaviour after the event*. f02 needs both
   because a slot, unlike a subnet, is capped at eight.

## What Filecoin has that Bittensor does not

* f02 already enforces `Σ w_i ≤ 1` and an activation timelock — the design leans
  on both instead of re-deriving them;
* payouts can be routed to an `EXPLICIT` distribution owned by the stream's own
  escrow, so a stream can have its own internal rules without touching f02;
* the reward residual (burn) gives the pool a natural funding source: `P_open`
  is carved from burn, so opening the market never reduces the consensus or
  service streams.
