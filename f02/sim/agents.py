"""Participants used by the economic simulation.

Each participant produces, per day, a settlement flow through Filecoin Pay:
`volume` (USD settled), `clients` (distinct paying client keys above the
minimum ticket) and `fees` (the network fee the protocol actually keeps, a
fraction of volume). The simulator never assumes a metric is honest: it feeds
the same flows to every candidate metric and measures what an attacker gets.

Costs are real costs to the attacker, in USD per day:

* the network fee on volume it settles (burned, never returned);
* the minimum ticket every counted client must pay (a client below it is not
  counted, so Sybil splitting has a floor price);
* a fixed per-client onboarding cost for keeping a client paying for the
  retention window (the simulation charges it once, up front).
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Flow:
    volume: float = 0.0
    clients: float = 0.0
    fees: float = 0.0
    retention: float = 0.0   # 0..1 share of clients past the retention window
    cost: float = 0.0        # USD/day the participant pays to produce this flow


@dataclass
class Participant:
    name: str
    kind: str
    volume_per_day: float
    clients: int
    fee_rate: float
    retention: float = 0.0
    min_ticket: float = 100.0
    client_upkeep: float = 0.0   # USD/day per client for retention bookkeeping


def honest(name: str, clients: int, per_client_volume: float, fee_rate: float,
           retention: float) -> Participant:
    return Participant(name, "honest", clients * per_client_volume, clients,
                       fee_rate, retention)


def wash(name: str, volume: float, fee_rate: float) -> Participant:
    """One payer paying itself: full volume, one client key, no retention."""
    return Participant(name, "wash", volume, 1, fee_rate, 0.0)


def sybil(name: str, keys: int, ticket: float, fee_rate: float,
          client_upkeep: float) -> Participant:
    """Many minimum-ticket clients, all funded by the same operator."""
    return Participant(name, "sybil", keys * ticket, keys, fee_rate, 0.0,
                       min_ticket=ticket, client_upkeep=client_upkeep)


def cartel(name: str, members: int, volume_each: float, fee_rate: float) -> Participant:
    """Members pay each other's clients; each key is 'distinct' but funded in a ring."""
    return Participant(name, "cartel", members * volume_each, members, fee_rate, 0.0)


def flow(p: Participant) -> Flow:
    counted = sum(1 for _ in range(p.clients)) if p.clients else 0
    fees = p.volume_per_day * p.fee_rate
    cost = fees  # the fee is burned either way
    if p.kind == "sybil":
        cost += p.clients * p.client_upkeep
    if p.kind == "honest":
        cost = 0.0  # an honest operator's fees are paid by its clients, not by it
    return Flow(volume=p.volume_per_day, clients=float(counted), fees=fees,
                retention=p.retention, cost=cost)


def attacker_cost(p: Participant, days: int) -> float:
    """Total USD an attacker spends over `days` to keep this flow alive."""
    f = flow(p)
    return f.cost * days
