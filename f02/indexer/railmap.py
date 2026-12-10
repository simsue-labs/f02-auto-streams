"""railId -> who pays whom, folded from RailCreated and RailTerminated.

A settlement log carries only a railId. Everything an indexer needs about the
counterparties comes from the rail's creation log, so the registry is a fold
over events in chain order. Two properties matter for attribution:

* a railId is written once. A second `RailCreated` with different parties is a
  contradiction, not an update; the registry keeps the first and reports it.
* termination has an epoch. A settlement past a rail's `endEpoch` is refused,
  because scoring it would credit a stream for a period it was not running.
"""

from __future__ import annotations

from dataclasses import dataclass

from .events import RailCreated, RailSettled, RailTerminated


@dataclass(frozen=True)
class Rail:
    rail_id: int
    payer: str
    payee: str
    token: str
    operator: str
    validator: str
    commission_rate_bps: int
    created_block: int
    end_epoch: int | None = None

    def parties(self, field: str = "validator") -> tuple[str, str]:
        """The (payer, operator) pair an RFP 5 binding refers to."""
        side = self.validator if field == "validator" else self.operator
        if not side or int(side, 16) == 0:
            side = self.operator
        # `validator` is unset on rails that exist for other purposes; fall back
        # to the operator so a rail is never silently dropped from attribution.
        return (self.payer, side or self.operator)


class RailRegistry:
    def __init__(self, pair_field: str = "validator") -> None:
        if pair_field not in ("validator", "operator"):
            raise ValueError("pair_field must be 'validator' or 'operator'")
        self.pair_field = pair_field
        self.rails: dict[int, Rail] = {}
        self.conflicts: list[dict] = []
        self.late_terminations: list[dict] = []

    def fold(self, events) -> "RailRegistry":
        for ev in sorted(events, key=lambda e: e.order):
            if isinstance(ev, RailCreated):
                self._create(ev)
            elif isinstance(ev, RailTerminated):
                self._terminate(ev)
        return self

    def _create(self, ev: RailCreated) -> None:
        old = self.rails.get(ev.rail_id)
        if old is not None:
            same = (old.payer, old.payee, old.token, old.operator, old.validator) == (
                ev.payer, ev.payee, ev.token, ev.operator, ev.validator)
            if not same:
                self.conflicts.append({
                    "rail_id": ev.rail_id,
                    "first": (old.payer, old.payee),
                    "second": (ev.payer, ev.payee),
                    "block": ev.block_number,
                })
            return
        self.rails[ev.rail_id] = Rail(
            rail_id=ev.rail_id, payer=ev.payer, payee=ev.payee, token=ev.token,
            operator=ev.operator, validator=ev.validator,
            commission_rate_bps=ev.commission_rate_bps, created_block=ev.block_number,
        )

    def _terminate(self, ev: RailTerminated) -> None:
        rail = self.rails.get(ev.rail_id)
        if rail is None:
            # Terminating a rail we never saw created: remember it so the report
            # can say what is missing instead of pretending the rail never ran.
            self.late_terminations.append({"rail_id": ev.rail_id, "end_epoch": ev.end_epoch})
            return
        self.rails[ev.rail_id] = Rail(
            rail_id=rail.rail_id, payer=rail.payer, payee=rail.payee, token=rail.token,
            operator=rail.operator, validator=rail.validator,
            commission_rate_bps=rail.commission_rate_bps, created_block=rail.created_block,
            end_epoch=ev.end_epoch,
        )

    def parties(self, rail_id: int) -> tuple[str, str] | None:
        rail = self.rails.get(rail_id)
        return rail.parties(self.pair_field) if rail else None

    def token(self, rail_id: int) -> str | None:
        rail = self.rails.get(rail_id)
        return rail.token if rail else None

    def check_settlement(self, ev: RailSettled) -> str | None:
        """None if the settlement is scoreable, else the reason it is not."""
        rail = self.rails.get(ev.rail_id)
        if rail is None:
            return "unknown-rail"
        if rail.end_epoch is not None and ev.settled_up_to > rail.end_epoch:
            return "settled-after-termination"
        return None
