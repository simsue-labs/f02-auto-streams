"""Per-stream attribution, and the weights rebuilt from it.

The RFP asks for an event an observer can recompute a share from. This module
produces exactly that, from settlement logs and nothing else:

    F_i = network fee + operator commission on the rails bound to stream i
    V_i = gross settled amount on those rails
    C_i = distinct payers on those rails whose window volume >= MIN_TICKET
    R_i = share of those clients whose first payment predates the retention
          window and who paid again inside the active window
    score = sqrt(F) * sqrt(min(C, CLIENT_CAP)) * (1 + R)        (as in sim/signals)

Window and epoch arithmetic are explicit: Filecoin epochs are 30 s, so a day is
2880 epochs. "USD" assumes the settlement token is a USD stablecoin with the
configured decimals (6 for USDC); no price feed is read, because a score that
depends on a price is not a pure function of the logs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
import math

from ..sim.fixed import SCALE, normalise
from ..sim.signals import CLIENT_CAP, score as metric_score
from ..sim.agents import Flow
from .events import Attributed, RailSettled
from .railmap import RailRegistry

EPOCHS_PER_DAY = 2880


@dataclass(frozen=True)
class Params:
    epoch_per_day: int = EPOCHS_PER_DAY
    window_days: int = 90
    retention_days: int = 90
    active_days: int = 30
    min_ticket_e6: int = 100_000_000          # $100, the RFP 5 minimum ticket
    client_cap: int = CLIENT_CAP
    decimals: int = 6                          # settlement token decimals
    pool: int = SCALE * 3 // 100               # open-market envelope (3% of reward)
    cap_frac: int = 4                          # one stream <= pool * 4/10
    owner_cap_frac: int = 4                    # one owner's streams <= pool * 4/10

    @property
    def window_epochs(self) -> int:
        return self.window_days * self.epoch_per_day

    @property
    def retention_epochs(self) -> int:
        return self.retention_days * self.epoch_per_day

    @property
    def active_epochs(self) -> int:
        return self.active_days * self.epoch_per_day

    @property
    def cap(self) -> int:
        return (self.pool * self.cap_frac) // 10

    @property
    def owner_cap(self) -> int:
        return (self.pool * self.owner_cap_frac) // 10

    def to_e6(self, amount_base: int) -> int:
        if self.decimals == 6:
            return amount_base
        if self.decimals < 6:
            return amount_base * 10 ** (6 - self.decimals)
        return amount_base // 10 ** (self.decimals - 6)


@dataclass(frozen=True)
class StreamBinding:
    """A stream's declared (payer, operator) pairs; unique per pair (SPEC §3)."""
    stream_id: int
    owner: str
    pairs: frozenset[tuple[str, str]]


@dataclass
class StreamAttribution:
    stream_id: int
    owner: str
    volume_e6: int = 0
    fee_e6: int = 0
    clients: int = 0
    retained: int = 0
    settlements: int = 0
    pairs: dict[tuple[str, str], dict] = field(default_factory=dict)

    @property
    def retention(self) -> float:
        return (self.retained / self.clients) if self.clients else 0.0

    @property
    def retention_bps(self) -> int:
        return (self.retained * 10_000) // self.clients if self.clients else 0

    def score(self, params: Params) -> int:
        flow = Flow(volume=self.volume_e6 / 1e6, fees=self.fee_e6 / 1e6,
                    clients=float(self.clients), retention=self.retention)
        return metric_score("composite", flow)

    def as_dict(self) -> dict:
        return {
            "stream_id": self.stream_id,
            "owner": self.owner,
            "volume_usd": round(self.volume_e6 / 1e6, 6),
            "fee_usd": round(self.fee_e6 / 1e6, 6),
            "clients": self.clients,
            "retained_clients": self.retained,
            "retention_bps": self.retention_bps,
            "settlements": self.settlements,
            "score": self.score(Params()),
        }


@dataclass
class AttributionResult:
    at_epoch: int
    streams: list[StreamAttribution]
    history_from_epoch: int | None = None
    unbound_volume_e6: int = 0
    unbound_settlements: int = 0
    skipped: dict[str, int] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def by_id(self) -> dict[int, StreamAttribution]:
        return {a.stream_id: a for a in self.streams}


def attribute_logs(settlements: list[RailSettled], registry: RailRegistry,
                   bindings: list[StreamBinding], params: Params, at_epoch: int) -> AttributionResult:
    """Rebuild V/F/C/R per stream at `at_epoch`.

    Deterministic: the result depends on the set of settlements, never on the
    order they arrived in (see `LogStore`, which sorts by chain position).
    """
    pair_to_stream: dict[tuple[str, str], int] = {}
    owner_of: dict[int, str] = {}
    for b in bindings:
        if b.stream_id in owner_of and owner_of[b.stream_id] != b.owner:
            raise ValueError(f"stream {b.stream_id} has two owners")
        owner_of[b.stream_id] = b.owner
        for pair in b.pairs:
            other = pair_to_stream.get(pair)
            if other is not None and other != b.stream_id:
                raise ValueError(f"pair {pair} bound to streams {other} and {b.stream_id}")
            pair_to_stream[pair] = b.stream_id

    window_lo = at_epoch - params.window_epochs
    retention_cut = at_epoch - params.retention_epochs
    active_cut = at_epoch - params.active_epochs

    streams: dict[int, StreamAttribution] = {
        b.stream_id: StreamAttribution(b.stream_id, b.owner) for b in bindings
    }
    skipped: dict[str, int] = {}
    unbound_volume = 0
    unbound_n = 0

    # Full-history facts needed for retention, independent of the scoring window.
    first_seen: dict[tuple[int, str], int] = {}
    last_seen: dict[tuple[int, str], int] = {}
    window_volume: dict[tuple[int, str], int] = {}

    for ev in sorted(settlements, key=lambda e: e.order):
        reason = registry.check_settlement(ev)
        if reason is not None:
            skipped[reason] = skipped.get(reason, 0) + 1
            continue
        pair = registry.parties(ev.rail_id)
        if pair is None:
            skipped["unknown-rail"] = skipped.get("unknown-rail", 0) + 1
            continue
        stream_id = pair_to_stream.get(pair)
        if stream_id is None:
            unbound_volume += params.to_e6(ev.total_settled)
            unbound_n += 1
            continue
        key = (stream_id, pair[0])
        first_seen[key] = min(first_seen.get(key, ev.settled_up_to), ev.settled_up_to)
        last_seen[key] = max(last_seen.get(key, ev.settled_up_to), ev.settled_up_to)
        if not (window_lo < ev.settled_up_to <= at_epoch):
            continue
        a = streams[stream_id]
        vol = params.to_e6(ev.total_settled)
        fee = params.to_e6(ev.network_fee + ev.operator_commission)
        a.volume_e6 += vol
        a.fee_e6 += fee
        a.settlements += 1
        window_volume[key] = window_volume.get(key, 0) + vol
        pr = a.pairs.setdefault(pair, {"payer": pair[0], "operator": pair[1],
                                       "volume_e6": 0, "fee_e6": 0, "settlements": 0})
        pr["volume_e6"] += vol
        pr["fee_e6"] += fee
        pr["settlements"] += 1

    for a in streams.values():
        for pair, pr in a.pairs.items():
            if window_volume.get((a.stream_id, pair[0]), 0) >= params.min_ticket_e6:
                a.clients += 1
                if (first_seen[(a.stream_id, pair[0])] <= retention_cut
                        and last_seen[(a.stream_id, pair[0])] > active_cut):
                    a.retained += 1
        # A pair below the minimum ticket is priced out of the count, not out of volume.
    notes = []
    oldest = min((ev.settled_up_to for ev in settlements), default=None)
    below = sum(1 for (sid, payer), v in window_volume.items() if v < params.min_ticket_e6)
    if below:
        notes.append(f"{below} payer(s) below the {params.min_ticket_e6 / 1e6:g} USD ticket "
                     "are not counted as clients (their volume still counts)")
    return AttributionResult(
        at_epoch=at_epoch,
        streams=sorted(streams.values(), key=lambda a: a.stream_id),
        history_from_epoch=oldest,
        unbound_volume_e6=unbound_volume,
        unbound_settlements=unbound_n,
        skipped=skipped,
        notes=notes,
    )


def allocate_by_owner(scores: dict[int, int], owners: dict[int, str],
                      params: Params) -> dict[int, int]:
    """normalise() plus the owner cap — the same rule as StreamTable.allocate.

    Kept here so the indexer can rebuild weights without constructing a
    simulator; `test_indexer.py` pins it against StreamTable on random inputs.
    """
    targets = normalise({k: v for k, v in scores.items() if v > 0}, params.pool, params.cap)
    if params.owner_cap_frac <= 0 or not targets:
        return targets
    ocap = params.owner_cap
    for _ in range(8):
        owners_total: dict[str, int] = {}
        for sid, w in targets.items():
            o = owners.get(sid, "")
            owners_total[o] = owners_total.get(o, 0) + w
        over = {o: t for o, t in owners_total.items() if t > ocap}
        if not over:
            break
        surplus = 0
        for o, total in over.items():
            for sid in [x for x in targets if owners.get(x, "") == o]:
                new = targets[sid] * ocap // total
                surplus += targets[sid] - new
                targets[sid] = new
        rest = [x for x in targets if owners.get(x, "") not in over and targets[x] > 0]
        rest_total = sum(targets[x] for x in rest)
        if surplus <= 0 or rest_total <= 0:
            break
        for x in rest:
            add = surplus * targets[x] // rest_total
            targets[x] = min(params.cap, targets[x] + add)
    return targets


def weights(result: AttributionResult, params: Params | None = None) -> dict[int, int]:
    params = params or Params()
    owners = {a.stream_id: a.owner for a in result.streams}
    scores = {a.stream_id: a.score(params) for a in result.streams}
    return allocate_by_owner(scores, owners, params)


def attributed_logs(result: AttributionResult, contract: str, block_number: int,
                    block_hash: str) -> list[dict]:
    """The event this repository proposes, one per (stream, payer, operator).

    Emitted as raw logs so the fixture generator and the tests treat it exactly
    like a Filecoin Pay log: encode -> decode is checked in the suite.
    """
    out: list[dict] = []
    log_index = 0
    for a in result.streams:
        for pair in sorted(a.pairs):
            pr = a.pairs[pair]
            ev = Attributed(
                block_number=block_number, log_index=log_index, block_hash=block_hash,
                tx_hash="0x" + f"{a.stream_id:064x}"[:64], contract=contract,
                stream_id=a.stream_id, payer=pair[0], operator=pair[1],
                volume_usd_e6=pr["volume_e6"], fee_usd_e6=pr["fee_e6"],
                epoch=result.at_epoch,
            )
            from .events import encode_log
            out.append(encode_log(ev))
            log_index += 1
    return out


def owner_shares(result: AttributionResult, params: Params | None = None) -> dict[str, Fraction]:
    """Each owner's weight as a fraction of the *pool*, so the 40% cap reads directly."""
    params = params or Params()
    w = weights(result, params)
    out: dict[str, Fraction] = {}
    for a in result.streams:
        out[a.owner] = out.get(a.owner, Fraction(0)) + Fraction(w.get(a.stream_id, 0), params.pool)
    return out


def cap_earns_per_day(reward_usd_per_day: float, params: Params | None = None) -> float:
    """What one stream's 40% share of the open envelope pays per day, in USD."""
    params = params or Params()
    return reward_usd_per_day * (params.pool / SCALE) * (params.cap_frac / 10)


def min_ticket_to_price_the_cap(reward_usd_per_day: float, fee_rate: float = 0.005,
                                period_days: int = 7, params: Params | None = None) -> float:
    """The ticket at which CLIENT_CAP minimum-ticket clients cost the cap's value.

    Holding the per-stream cap for the 90-day retention window needs
    CLIENT_CAP clients settling at least once per `period_days`; each settlement
    burns `fee_rate` of the ticket. Setting that spend equal to what the cap
    earns gives the ticket below which the cap is cheaper to buy than to earn.
    """
    params = params or Params()
    payments = params.retention_days / period_days
    cost_per_usd_ticket = params.client_cap * fee_rate * payments
    return cap_earns_per_day(reward_usd_per_day, params) * params.retention_days / cost_per_usd_ticket
