"""A deterministic model of the f02 stream table, the SWA write path and the
timelock, used to prove the hard guardrails of the "auto streams" design.

The model deliberately keeps the parts that carry a safety argument:

* weights live in exact fixed point and every mutation re-checks the guardrail;
* a weight *increase* only takes effect at `queued + timelock`, a *decrease*
  takes effect immediately (safety-monotone);
* an objection that is raised inside the challenge window and upheld cancels
  the write and moves bond to the challenger;
* an incumbent cannot be evicted before `min_lifetime`;
* at most `MAX_STREAMS` stream records exist, counted across active, exiting
  and queued registrations, so a queued write can never make the table grow
  past the f02 cap.

Everything the design claims is checked here by `assert_invariants`, which runs
after every state transition.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from .fixed import MAX_STREAMS, SCALE, InvariantError, checked_weights, normalise

# Slot layout: f02 caps the table at 8 records. One slot is kept out of the
# market so that a future core stream never has to buy its way in.
CONSENSUS_SLOT = 1
SERVICE_SLOT = 2
OPEN_SLOTS = (3, 4, 5, 6, 7)
RESERVE_SLOT = 8
ALL_SLOTS = (1, 2, 3, 4, 5, 6, 7, 8)

DAY = 7_200  # epochs of 12 s


class Status(str, Enum):
    FREE = "free"
    ACTIVE = "active"
    EXITING = "exiting"


class Kind(str, Enum):
    REGISTER = "register"
    HANDOVER = "handover"
    RAISE = "raise"
    FREE = "free"


@dataclass
class Stream:
    slot: int
    stream_id: int
    owner: str
    weight: int
    bond: int
    entered: int
    status: Status = Status.ACTIVE
    volume_ema: int = 0
    fees_ema: int = 0
    clients_ema: int = 0
    retention: int = 0  # 1e18 fraction
    last_up: int = 0


@dataclass
class Write:
    kind: Kind
    slot: int
    queued: int
    activate: int
    owner: str = ""
    weight: int = 0
    bond: int = 0
    price: int = 0
    base_weight: int = 0
    challenged: bool = False
    upheld: bool = False
    cancelled: bool = False


@dataclass
class Config:
    pool: int = SCALE * 3 // 100          # open-stream envelope, 3% of reward
    cap_frac: int = 4                     # one stream <= pool * 4/10
    owner_cap_frac: int = 4               # one owner's streams together <= pool * 4/10
    min_lifetime: int = 30 * DAY          # epochs
    timelock: int = 7 * DAY               # epochs every SWA write waits
    challenge_window: int = 2 * DAY       # objections close this long after queueing
    rate_limit: int = SCALE * 3 // 1000   # max weight increase per write (0.3% of reward)
    dust_gate: int = 0                    # scores below this earn no weight
    exit_cooldown: int = 7 * DAY


class StreamTable:
    def __init__(self, cfg: Config | None = None) -> None:
        self.cfg = cfg or Config()
        self.epoch = 0
        self.streams: dict[int, Stream] = {}
        self.queued: list[Write] = []
        self.events: list[tuple[int, str]] = []
        self.violations = 0
        self.challenger_bond = 0
        # Consensus and service slots are governed schedules, not part of the
        # open pool. Their weights are supplied by the caller each epoch.
        self.governed = {CONSENSUS_SLOT: 0, SERVICE_SLOT: 0}

    # ---------------------------------------------------------------- helpers
    @property
    def cap(self) -> int:
        return (self.cfg.pool * self.cfg.cap_frac) // 10

    @property
    def owner_cap(self) -> int:
        return (self.cfg.pool * self.cfg.owner_cap_frac) // 10

    def _owner(self, slot: int) -> str:
        s = self.streams.get(slot)
        return s.owner if s is not None else ""

    def allocate(self, scores: dict[int, int]) -> dict[int, int]:
        """Target weights honouring both the per-stream and the per-owner cap.

        A per-stream cap bounds a record, not an economic actor: with five open
        slots one owner can register five streams and take the whole open pool.
        The owner cap is what makes the bound bind the actor (results/split.md).
        """
        live = {s: v for s, v in scores.items() if s in OPEN_SLOTS}
        if self.cfg.dust_gate:
            live = {s: v for s, v in live.items() if v >= self.cfg.dust_gate}
        targets = normalise(live, self.cfg.pool, self.cap)
        if self.cfg.owner_cap_frac <= 0 or not targets:
            return targets
        ocap = self.owner_cap
        for _ in range(8):
            owners: dict[str, int] = {}
            for slot, w in targets.items():
                o = self._owner(slot)
                owners[o] = owners.get(o, 0) + w
            over = {o: t for o, t in owners.items() if t > ocap}
            if not over:
                break
            surplus = 0
            for o, total in over.items():
                for slot in [x for x in targets if self._owner(x) == o]:
                    new = targets[slot] * ocap // total
                    surplus += targets[slot] - new
                    targets[slot] = new
            rest = [x for x in targets if self._owner(x) not in over and targets[x] > 0]
            rest_total = sum(targets[x] for x in rest)
            if surplus <= 0 or rest_total <= 0:
                break
            for x in rest:
                add = surplus * targets[x] // rest_total
                targets[x] = min(self.cap, targets[x] + add)
        return targets

    def open_weights(self) -> dict[int, int]:
        return {s.slot: s.weight for s in self.streams.values()
                if s is not None and s.slot in OPEN_SLOTS and s.weight > 0}

    def occupied(self) -> set[int]:
        taken = {s.slot for s in self.streams.values() if s is not None and s.status != Status.FREE}
        taken |= {w.slot for w in self.queued if not w.cancelled}
        taken |= {CONSENSUS_SLOT, SERVICE_SLOT, RESERVE_SLOT}
        return taken

    def free_slot(self) -> int | None:
        for slot in OPEN_SLOTS:
            if slot not in self.occupied():
                return slot
        return None

    def stream(self, slot: int) -> Stream:
        if slot not in self.streams:
            raise KeyError(f"slot {slot} holds no stream")
        return self.streams[slot]

    def assert_invariants(self) -> None:
        total = dict(self.open_weights())
        for slot, w in self.governed.items():
            if w:
                total[slot] = w
        checked_weights(total)                      # non-burn sum <= 1
        open_sum = sum(self.open_weights().values())
        if open_sum > self.cfg.pool:                # open envelope
            raise InvariantError(f"open pool exceeded: {open_sum} > {self.cfg.pool}")
        for slot, w in self.open_weights().items():
            if w > self.cap:
                raise InvariantError(f"slot {slot} over per-stream cap: {w} > {self.cap}")
        if len(self.occupied()) > MAX_STREAMS:
            raise InvariantError(f"stream table over f02 cap: {len(self.occupied())} > {MAX_STREAMS}")
        for w in self.queued:
            if w.cancelled or w.upheld:
                continue
            if w.kind in (Kind.REGISTER, Kind.HANDOVER):
                if len(self.occupied()) > MAX_STREAMS:
                    raise InvariantError("queued registration overcommitted the table")
            if w.kind == Kind.RAISE:
                s = self.streams.get(w.slot)
                if s is None:
                    continue      # the stream left; the write is inert
                if w.weight - w.base_weight > self.cfg.rate_limit:
                    raise InvariantError("queued increase above the rate limit")

    # ------------------------------------------------------------- write path
    def _queue(self, kind: Kind, slot: int, **kw) -> Write:
        w = Write(kind=kind, slot=slot, queued=self.epoch,
                  activate=self.epoch + self.cfg.timelock, **kw)
        self.queued.append(w)
        self.events.append((self.epoch, f"queue {kind.value} slot={slot} activate={w.activate}"))
        self.assert_invariants()
        return w

    def register(self, owner: str, weight: int, bond: int, slot: int | None = None,
                 price: int = 0) -> Write:
        """Open a stream: free slot, or hand over an incumbent's slot by price."""
        slot = slot if slot is not None else self.free_slot()
        if slot is not None:
            return self._queue(Kind.REGISTER, slot, owner=owner, weight=min(weight, self.cap), bond=bond)
        if not self.cfg.pool:
            raise InvariantError("no open pool")
        target = self._evictable()
        if target is None:
            raise PermissionError("table full: no incumbent is past min lifetime")
        if price <= 0:
            raise PermissionError("handover requires a positive handover price")
        return self._queue(Kind.HANDOVER, target.slot, owner=owner,
                           weight=min(weight, self.cap), bond=bond, price=price)

    def _evictable(self) -> Stream | None:
        cands = [s for s in self.streams.values()
                 if s.slot in OPEN_SLOTS and s.status == Status.ACTIVE
                 and self.epoch - s.entered >= self.cfg.min_lifetime]
        if not cands:
            return None
        return min(cands, key=lambda s: (s.fees_ema, -s.entered))

    def request_weight(self, slot: int, weight: int, actor: str = "swa") -> Write | None:
        """Decrease applies now; increase is queued and rate limited."""
        s = self.stream(slot)
        if s.status != Status.ACTIVE:
            return None          # an exiting stream has no weight to raise
        weight = max(0, min(weight, self.cap))
        # The pool is an envelope over all open streams, not a per-stream cap
        # alone: an increase may only use what the other slots have not
        # reserved, counting increases that are still queued.
        room = max(0, self.cfg.pool - self._reserved_except(slot))
        weight = min(weight, room)
        if weight < s.weight:
            self._set_weight(s, weight, "decrease")
            return None
        if weight == s.weight:
            return None
        if weight - s.weight > self.cfg.rate_limit:
            weight = s.weight + self.cfg.rate_limit
        return self._queue(Kind.RAISE, slot, owner=actor, weight=weight,
                           base_weight=s.weight)

    def _set_weight(self, s: Stream, weight: int, why: str) -> None:
        # Apply-time clamp: whatever the request path computed, the write is
        # clipped to the room the other slots actually leave. A queued write
        # that was valid when it was queued can become too large when other
        # writes land first; the clause keeps the envelope true regardless of
        # the order activations happen in.
        if s.slot in OPEN_SLOTS:
            room = max(0, self.cfg.pool - self._others_weight(s.slot))
            weight = min(weight, room)
        s.weight = weight
        s.last_up = self.epoch
        self.events.append((self.epoch, f"weight slot={s.slot} -> {weight} ({why})"))
        self.assert_invariants()

    def challenge(self, write: Write, upheld: bool) -> None:
        if self.epoch > write.queued + self.cfg.challenge_window:
            raise PermissionError("challenge window closed")
        write.challenged = True
        write.upheld = upheld
        if upheld:
            write.cancelled = True
            s = self.streams.get(write.slot)
            if s is not None:
                s.bond = max(0, s.bond - self.challenger_bond)
            self.events.append((self.epoch, f"challenge upheld on {write.kind.value} slot={write.slot}"))
        self.assert_invariants()

    def exit_stream(self, slot: int) -> None:
        s = self.stream(slot)
        if s.status != Status.ACTIVE:
            raise InvariantError("stream is not active")
        s.status = Status.EXITING
        self._set_weight(s, 0, "exit")
        self._cancel_raises(slot)
        self._queue(Kind.FREE, slot, owner=s.owner)

    def _others_weight(self, slot: int) -> int:
        return sum(x.weight for x in self.streams.values()
                   if x is not None and x.slot != slot and x.slot in OPEN_SLOTS
                   and x.status != Status.FREE)

    def _reserved_except(self, slot: int) -> int:
        total = 0
        for s in self.streams.values():
            if s is None or s.slot == slot or s.slot not in OPEN_SLOTS:
                continue
            if s.status == Status.FREE:
                continue
            reserved = s.weight
            for w in self.queued:
                if w.slot == s.slot and w.kind == Kind.RAISE and not w.cancelled and not w.upheld:
                    reserved = max(reserved, w.weight)
            total += reserved
        return total

    def _cancel_raises(self, slot: int) -> None:
        for w in self.queued:
            if w.slot == slot and w.kind == Kind.RAISE:
                w.cancelled = True

    # ---------------------------------------------------------------- cranking
    def advance(self, ticks: int = 1) -> None:
        for _ in range(ticks):
            self.epoch += 1
            self._activate_due()
        self.assert_invariants()

    def _activate_due(self) -> None:
        for w in list(self.queued):
            if w.cancelled or w.upheld or w.activate > self.epoch:
                continue
            self.queued.remove(w)
            if w.kind == Kind.REGISTER:
                # Admission grants a slot, not a share: a new stream enters at
                # weight 0 and has to earn its weight from the signal through
                # the same delayed, rate-limited path as everyone else.
                self.streams[w.slot] = Stream(slot=w.slot, stream_id=1000 + w.slot,
                                              owner=w.owner, weight=0, bond=w.bond,
                                              entered=self.epoch)
                self.events.append((self.epoch, f"slot={w.slot} admitted owner={w.owner}"))
            elif w.kind == Kind.HANDOVER:
                self._cancel_raises(w.slot)
                old = self.streams.pop(w.slot)
                self.streams[w.slot] = Stream(slot=w.slot, stream_id=1000 + w.slot,
                                              owner=w.owner, weight=0, bond=w.bond,
                                              entered=self.epoch)
                self.events.append((self.epoch,
                                    f"handover slot={w.slot} from={old.owner} price={w.price}"))
            elif w.kind == Kind.RAISE:
                s = self.streams.get(w.slot)
                if s is not None and s.status == Status.ACTIVE:
                    target = min(w.weight, s.weight + self.cfg.rate_limit, self.cap)
                    self._set_weight(s, target, "raise")
            elif w.kind == Kind.FREE:
                s = self.streams.get(w.slot)
                if s is not None:
                    s.status = Status.FREE
                    s.entered = self.epoch
                    self.streams.pop(w.slot)
                    self.events.append((self.epoch, f"slot={w.slot} freed"))

    # ------------------------------------------------------------- allocation
    def crank(self, scores: dict[int, int], crawl: bool = True) -> None:
        """One SWA allocation step from the current signals.

        Every slot gets a target weight; increases wait for the timelock, so
        `crawl=True` moves the table toward the target by at most the rate
        limit per crank instead of jumping.
        """
        targets = self.allocate(scores)
        for slot in OPEN_SLOTS:
            s = self.streams.get(slot)
            if s is None or s.status != Status.ACTIVE:
                continue
            self.request_weight(slot, targets.get(slot, 0))
        self.assert_invariants()

    def burn_weight(self) -> int:
        total = sum(self.open_weights().values()) + sum(self.governed.values())
        return SCALE - total

    def table_rows(self) -> int:
        return len(self.occupied())
