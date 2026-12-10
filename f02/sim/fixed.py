"""Exact fixed-point arithmetic for stream weights.

Weights travel through SWA and f02 as fractions of the block reward. The one
promise the design must never break is

    w_1 + ... + w_n + burn = 1        (burn >= 0)

so every weight is an integer number of 1e-18 units and every operation that
touches the set of weights goes through `checked_weights` or `normalise`.
Floats are never used: a float round trip can make the sum exceed one by one
part in 1e16, which on f02 is a failed write at best and an over-payment at
worst.
"""

from __future__ import annotations

SCALE = 10**18
MAX_STREAMS = 8
U128_MAX = 2**128 - 1


class InvariantError(AssertionError):
    """A weight-set invariant was broken. Never caught inside the simulator."""


def apply_bps(x: int, bps: int) -> int:
    """x * bps / 10000 rounded down, exact."""
    return (x * bps) // 10_000


def mul_div(x: int, num: int, den: int) -> int:
    if den <= 0:
        raise InvariantError("division by non-positive denominator")
    return (x * num) // den


def checked_weights(weights: dict[int, int], budget: int = SCALE) -> int:
    """Assert the hard f02 guardrail and return the burn residual."""
    if not weights:
        return budget
    for slot, w in weights.items():
        if w < 0:
            raise InvariantError(f"negative weight in slot {slot}: {w}")
        if w > U128_MAX:
            raise InvariantError(f"weight overflow in slot {slot}")
    total = sum(weights.values())
    if total > budget:
        raise InvariantError(f"non-burn weights sum to {total} > {budget} ({total / SCALE:.6f})")
    return budget - total


def normalise(scores: dict[int, int], pool: int, cap: int,
              max_rounds: int = 6) -> dict[int, int]:
    """Scale scores into `pool` units, each at most `cap`, exactly.

    Water-filling: cap the greedy streams, freeze them, redistribute the
    surplus proportionally among the rest. The last unit of rounding error is
    dropped (it becomes burn), never handed out, so the result can only be
    below `pool` -- never above it.
    """
    out = {slot: 0 for slot in scores}
    live = {slot: s for slot, s in scores.items() if s > 0}
    if not live or pool <= 0:
        return out
    if cap <= 0:
        raise InvariantError("cap must be positive")

    remaining = pool
    for _ in range(max_rounds + len(scores)):
        total = sum(live.values())
        if total <= 0 or remaining <= 0 or not live:
            break
        alloc = {slot: mul_div(remaining, s, total) for slot, s in live.items()}
        over = [slot for slot, a in alloc.items() if a > cap]
        if not over:
            for slot, a in alloc.items():
                out[slot] = a
            break
        for slot in over:
            out[slot] = cap
            live.pop(slot, None)
        remaining -= cap * len(over)

    if sum(out.values()) > pool:  # defensive; water-filling cannot overshoot
        raise InvariantError(f"normalise overshot pool: {sum(out.values())} > {pool}")
    return out


def ema(prev: int, sample: int, alpha_num: int, alpha_den: int) -> int:
    """Exact integer EMA: prev + alpha * (sample - prev)."""
    if alpha_den <= 0 or alpha_num < 0 or alpha_num > alpha_den:
        raise InvariantError("bad EMA alpha")
    return prev + ((sample - prev) * alpha_num) // alpha_den


def alpha_for_half_life(half_life_ticks: int) -> tuple[int, int]:
    """alpha = 1 - 2^(-1/half_life), returned as (num, den) with den = 1e12."""
    # 2 ** (1/h) = exp(ln2 / h); a series expansion keeps this dependency-free.
    x = 0.6931471805599453 / half_life_ticks
    alpha = 1.0 - (1.0 / _exp(x))
    den = 10**12
    return max(1, int(alpha * den)), den


def _exp(x: float) -> float:
    # 12-term Taylor series, |x| < 0.1 here.
    term = 1.0
    total = 1.0
    for n in range(1, 12):
        term *= x / n
        total += term
    return total
