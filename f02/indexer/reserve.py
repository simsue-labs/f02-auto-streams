"""A rolling reserve: the payout side of the bond that `results/bond.md` measures.

`results/bond.md` ends on a mechanism it cannot implement from a single stream's
arithmetic: a **rolling reserve** — hold back `H` months of a stream's payouts, pay
them out with an `H`-month lag, and forfeit the whole holdback when self-dealing is
proven. Its strength does not depend on a slash happening: at any detection time the
attacker's unpaid holdback is `H` months of income, so being caught at month `L` is
net-negative for every `L <= H`, however the challenge is timed.

This module is the ledger side of that rule, in integer units of the settlement
asset (1e-6 USD by default), so an implementation can adopt it without introducing a
rounding story:

* every attributed payout first lands in the stream's reserve, never in the owner's
  spendable balance;
* the reserve releases in order, `H` months behind the epoch it was earned in;
* a proven challenge forfeits the *whole* reserve of the stream (not only the
  accused portion), because a stream is the unit that was scored;
* a forfeited reserve can never be released later, and the sum of released +
  forfeited + held equals what the stream earned — no payout is created or lost.

The rule is deliberately blunt: it prices the *stream*, not the epoch, and it says
so, because a per-epoch forfeiture would let an attacker wait out the clock between
epochs.
"""

from __future__ import annotations

from dataclasses import dataclass, field

EPOCHS_PER_DAY = 2880
DAYS_PER_MONTH = 30


@dataclass
class Reserve:
    """One stream's holdback ledger.

    `months` is the holdback length. `forfeited` is cumulative and permanent.
    Amounts are integers in the settlement asset's smallest unit.
    """

    months: int = 6
    epoch_per_day: int = EPOCHS_PER_DAY
    # (release_epoch, amount) in earning order, plus a pointer to the first
    # unreleased one: accrual epochs are monotonic, so releases are amortised O(1).
    _tranches: list[tuple[int, int]] = field(default_factory=list)
    _head: int = 0
    _last_epoch: int = -1
    earned: int = 0
    released: int = 0
    forfeited: int = 0
    ever_forfeited: bool = False

    def __post_init__(self) -> None:
        if self.months < 0:
            raise ValueError("months cannot be negative")
        if self.epoch_per_day <= 0:
            raise ValueError("epoch_per_day must be positive")

    @property
    def hold_epochs(self) -> int:
        return self.months * DAYS_PER_MONTH * self.epoch_per_day

    def accrue(self, epoch: int, amount: int) -> None:
        """Record a payout earned at `epoch`; it becomes releasable later."""
        if amount < 0:
            raise ValueError("a payout cannot be negative")
        if not amount:
            return
        if epoch < self._last_epoch:
            raise ValueError("a ledger accrues in epoch order")
        if self.ever_forfeited:
            # A forfeited stream keeps earning nothing for the attacker: the whole
            # point is that the holdback is lost, so new accrual is refused rather
            # than rebuilt into a second holdback.
            raise PermissionError("a forfeited stream cannot accrue a reserve again")
        self.earned += amount
        self._last_epoch = epoch
        self._tranches.append((epoch + self.hold_epochs, amount))

    def held(self) -> int:
        return self.earned - self.released - self.forfeited

    def release(self, epoch: int) -> int:
        """Release everything whose holdback has elapsed by `epoch`."""
        if self.ever_forfeited:
            return 0
        out = 0
        while self._head < len(self._tranches) and self._tranches[self._head][0] <= epoch:
            out += self._tranches[self._head][1]
            self._head += 1
        self.released += out
        return out

    def forfeit(self) -> int:
        """A proven challenge: the whole holdback is lost, permanently."""
        lost = self.held()
        self.forfeited += lost
        self._tranches.clear()
        self._head = 0
        self.ever_forfeited = True
        return lost

    def next_release_epoch(self) -> int | None:
        if self._head < len(self._tranches):
            return self._tranches[self._head][0]
        return None

    def check(self) -> None:
        """The ledger rule: nothing is created or lost."""
        if self.held() != sum(a for _, a in self._tranches[self._head:]):
            raise AssertionError("holdback does not equal the unreleased tranches")
        if self.released + self.forfeited + self.held() != self.earned:
            raise AssertionError("released + forfeited + held must equal earned")
        if self.held() < 0:
            raise AssertionError("negative holdback")


def steam_of_payouts(payout_per_epoch: int, epochs: int, months: int = 6,
                     epoch_per_day: int = EPOCHS_PER_DAY) -> dict:
    """What the reserve costs an honest stream that is never challenged.

    Returns the cash cycle: at steady state the reserve holds `epochs` of holdback
    equal to `months x 30 x payout_per_day`, which is the number a FIP has to state
    as the honest operator's working-capital burden.
    """
    r = Reserve(months=months, epoch_per_day=epoch_per_day)
    total = 0
    for e in range(epochs):
        r.accrue(e, payout_per_epoch)
        total += r.release(e)
    r.check()
    return {
        "months": months,
        "earned": r.earned,
        "released": r.released,
        "held": r.held(),
        "held_usd": r.held() / 1_000_000,
        "payout_per_day_usd": payout_per_epoch * epoch_per_day / 1_000_000,
        "steady_state_months_of_payout": (r.held() / payout_per_epoch / epoch_per_day / 30)
        if payout_per_epoch else 0.0,
    }
