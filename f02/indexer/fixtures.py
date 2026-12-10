"""A deterministic chain of Filecoin Pay logs, for the indexer to chew on.

Calibration was reset, so the real settlement logs the RFP points at are gone.
Regenerating them needs an archive; a cheaper and repeatable answer is a fixture
chain that is ABI-exact: every log is encoded with the same code that decodes a
real one, topic0 is keccak of the real signature, and the amount split obeys
`totalSettled = net + commission + networkFee` the way the contract writes it.

The scenario is the one the simulation scores — honest streams, a wash payer, a
minimum-ticket Sybil swarm, three streams under one owner, a terminated rail, a
rail nobody bound, and one malformed log — so a reader can watch each rule fire.

It can also hand the same chain back in a hostile order: shuffled pages,
duplicated pages, and a competing fork at the tip.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from .attrib import EPOCHS_PER_DAY, StreamBinding
from .events import (RAIL_SETTLED_TOPIC, RailCreated, RailSettled, RailTerminated,
                     encode_log, int_to_hex)

PAYMENTS = "0x" + "ab" * 20          # the FilecoinPayV1 instance in the fixture
USDC = "0x" + "cd" * 20              # a 6-decimal USD stablecoin


def addr(n: int) -> str:
    return "0x" + f"{n:040x}"


def block_hash(tag: str, n: int) -> str:
    """A 32-byte hash that is stable for a (tag, height) pair."""
    return "0x" + f"{tag}{n:060x}"[-64:]


@dataclass
class StreamSpec:
    stream_id: int
    owner: str
    clients: int
    per_client_usd: int       # exact, so the expected numbers can be checked by hand
    period_days: int          # how often each client settles
    first_day: int            # when the stream starts paying
    commission_bps: int = 0
    kind: str = "honest"
    terminate_day: int | None = None


@dataclass
class Chain:
    start_epoch: int
    history_days: int
    specs: list[StreamSpec]
    tag: str = "a"
    logs: list[dict] = field(default_factory=list)
    bindings: list[StreamBinding] = field(default_factory=list)
    extra: dict = field(default_factory=dict)

    @property
    def at_epoch(self) -> int:
        return self.start_epoch + self.history_days * EPOCHS_PER_DAY

    def height(self, day: int, slot: int = 0) -> int:
        return 5_000 + day * 20 + slot

    def build(self) -> "Chain":
        rng = random.Random(self.tag)
        self.logs = []
        self.bindings = []
        self.extra = {"terminated": [], "conflicts": [], "unbound": 0,
                      "schedule": {}, "wash": [], "sybil": [], "owner": {}}
        rail_id = 1000

        for spec in self.specs:
            pairs: set[tuple[str, str]] = set()
            validator = addr(0x0F0000 + spec.stream_id)
            schedule: list[tuple[str, list[int]]] = []
            last_day = spec.terminate_day if spec.terminate_day is not None else self.history_days
            for c in range(spec.clients):
                payer = addr(0xA00000 + spec.stream_id * 1000 + c)
                rail_id += 1
                pairs.add((payer, validator))
                created = spec.first_day
                self.logs.append(encode_log(RailCreated(
                    block_number=self.height(created, 0), log_index=len(self.logs),
                    block_hash=block_hash(self.tag, self.height(created, 0)),
                    tx_hash="0x" + f"{rail_id:064x}", contract=PAYMENTS,
                    rail_id=rail_id, payer=payer, payee=validator, token=USDC,
                    operator=payer if spec.kind == "wash" else validator,
                    validator=validator, service_fee_recipient=addr(0xFE),
                    commission_rate_bps=spec.commission_bps,
                )))
                days = []
                day = created + (c % spec.period_days)
                while day < last_day:
                    gross = spec.per_client_usd * 1_000_000
                    self._settle(rail_id, day, gross, spec.commission_bps)
                    days.append(day)
                    day += spec.period_days
                schedule.append((payer, days))
            if spec.terminate_day is not None:
                self.logs.append(encode_log(RailTerminated(
                    block_number=self.height(spec.terminate_day, 1), log_index=len(self.logs),
                    block_hash=block_hash(self.tag, self.height(spec.terminate_day, 1)),
                    tx_hash="0x" + f"{9_000_000 + spec.stream_id:064x}", contract=PAYMENTS,
                    rail_id=rail_id, by=validator,
                    end_epoch=self.start_epoch + spec.terminate_day * EPOCHS_PER_DAY,
                )))
                self.extra["terminated"].append(spec.stream_id)
            self.bindings.append(StreamBinding(spec.stream_id, spec.owner, frozenset(pairs)))
            self.extra["schedule"][spec.stream_id] = {
                "spec": spec, "pairs": schedule, "validator": validator,
            }
            self.extra["owner"].setdefault(spec.owner, []).append(spec.stream_id)
            if spec.kind == "wash":
                self.extra["wash"].append(spec.stream_id)
            if spec.kind == "sybil":
                self.extra["sybil"].append(spec.stream_id)

        # A rail nobody bound: the consensus/service slots settle too, and the
        # indexer must report them as outside the market instead of scoring them.
        rail_id += 1
        self.logs.append(encode_log(RailCreated(
            block_number=self.height(0, 2), log_index=len(self.logs),
            block_hash=block_hash(self.tag, self.height(0, 2)),
            tx_hash="0x" + f"{rail_id:064x}", contract=PAYMENTS,
            rail_id=rail_id, payer=addr(0xC0FFEE), payee=addr(0xC0FFEE), token=USDC,
            operator=addr(0xC0FFEE), validator=addr(0), service_fee_recipient=addr(0xFE),
            commission_rate_bps=0,
        )))
        for day in range(0, self.history_days, 7):
            self._settle(rail_id, day, 40_000_000, 0)
            self.extra["unbound"] += 1

        # A malformed log: the split does not add up. It must be rejected loudly.
        rail_id += 1
        self.logs.append({
            "address": PAYMENTS,
            "topics": [RAIL_SETTLED_TOPIC, int_to_hex(rail_id)],
            "data": "0x" + "".join(f"{w:064x}" for w in (1000, 900, 50, 40))
                    + f"{self.at_epoch:064x}",
            "blockNumber": hex(self.height(self.history_days - 1, 3)),
            "logIndex": hex(len(self.logs)),
            "blockHash": block_hash(self.tag, self.height(self.history_days - 1, 3)),
            "transactionHash": "0x" + "de" * 32,
        })
        self.extra["malformed"] = 1

        # A conflicting creation: the same railId written twice, different payer.
        rail_id += 1
        for slot, payer in ((3, addr(0xBAD1)), (4, addr(0xBAD2))):
            self.logs.append(encode_log(RailCreated(
                block_number=self.height(1, slot), log_index=len(self.logs),
                block_hash=block_hash(self.tag, self.height(1, slot)),
                tx_hash="0x" + f"{rail_id + slot:064x}", contract=PAYMENTS,
                rail_id=rail_id, payer=payer, payee=addr(0xBEEF), token=USDC,
                operator=addr(0xBEEF), validator=addr(0xBEEF),
                service_fee_recipient=addr(0xFE), commission_rate_bps=0,
            )))
        self.extra["conflicts"].append(rail_id)
        rng.random()  # keep the seed meaningful for orders(), not for amounts
        return self

    def _settle(self, rail_id: int, day: int, gross: int, bps: int) -> None:
        """Emit one RailSettled with the contract's own split of the gross."""
        if gross <= 0:
            return
        network_fee = gross // 200                 # NETWORK_FEE_DENOMINATOR = 200
        commission = (gross - network_fee) * bps // 10_000
        net = gross - network_fee - commission
        block = self.height(day, 1)
        self.logs.append(encode_log(RailSettled(
            block_number=block, log_index=len(self.logs),
            block_hash=block_hash(self.tag, block), tx_hash="0x" + f"{rail_id:060x}{day:04x}",
            contract=PAYMENTS, rail_id=rail_id, total_settled=gross, net_payee=net,
            operator_commission=commission, network_fee=network_fee,
            settled_up_to=self.start_epoch + day * EPOCHS_PER_DAY,
        )))

    # ------------------------------------------------------------- delivery
    def orders(self, seed: int = 11) -> dict[str, list[dict]]:
        """The same chain, delivered the ways an RPC provider actually delivers."""
        rng = random.Random(seed)
        base = list(self.logs)
        shuffled = list(base)
        rng.shuffle(shuffled)
        pages = [base[i:i + 7] for i in range(0, len(base), 7)]
        rng.shuffle(pages)
        paged = [log for page in pages for log in page]
        duplicated = base + base[: len(base) // 3]
        rng.shuffle(duplicated)
        head = base[: min(12, len(base))]
        return {"in_order": base, "shuffled": shuffled, "paged": paged,
                "duplicated": duplicated, "head_first": head + base}

    def fork(self, tip_days: int = 3) -> tuple[list[dict], int]:
        """A competing chain at the tip: different hashes, one log gone.

        Returns (the tip's logs on the winning chain, fork height). Ingesting
        these without a rollback leaves two hashes at each tip height — the
        state `LogStore` reports as a reorg; after `rollback(fork_height)` the
        re-ingest yields the fork's version alone.
        """
        height = self.height(self.history_days - tip_days)
        discard = [l for l in self.logs if int(l["blockNumber"], 16) >= height]
        replacement = []
        dropped = False
        for log in discard:
            if not dropped and log["topics"][0] == RAIL_SETTLED_TOPIC:
                dropped = True
                continue  # this settlement disappears in the fork
            fork_log = dict(log)
            fork_log["blockHash"] = "0x" + "ff" * 32
            replacement.append(fork_log)
        return replacement, height


DEFAULT_SPECS = [
    # one owner (A11CE) runs streams 3, 5 and 7 — the owner cap must bind
    StreamSpec(3, addr(0xA11CE), 25, 120, 7, 0, commission_bps=50, kind="honest"),
    StreamSpec(4, addr(0xB0B), 10, 400, 7, 0, commission_bps=0, kind="honest",
               terminate_day=150),
    StreamSpec(5, addr(0xA11CE), 1, 5_000, 1, 0, commission_bps=0, kind="wash"),
    StreamSpec(6, addr(0x5B1B), 40, 100, 7, 0, commission_bps=0, kind="sybil"),
    StreamSpec(7, addr(0xA11CE), 15, 150, 7, 0, commission_bps=0, kind="honest"),
]


def default_chain(history_days: int = 180) -> Chain:
    return Chain(start_epoch=100_000, history_days=history_days,
                 specs=DEFAULT_SPECS).build()
