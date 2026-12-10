"""Filecoin Pay settlement events, decoded from raw logs.

The indexer reads only what a chain archive gives it: `address`, `topics`,
`data`, `blockNumber`, `blockHash`, `transactionHash`, `logIndex`. Signatures
below are copied from `FilecoinPayV1.sol` (FilOzone/filecoin-pay), so a log
produced by the real contract decodes without any contract ABI file.

The attribution event this repository *proposes* (`Attributed`) is encoded the
same way in `attrib.py`; both are checked by topic0 against keccak.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .keccak import topic0

RAIL_CREATED_SIG = "RailCreated(uint256,address,address,address,address,address,address,uint256)"
RAIL_SETTLED_SIG = "RailSettled(uint256,uint256,uint256,uint256,uint256,uint256)"
RAIL_TERMINATED_SIG = "RailTerminated(uint256,address,uint256)"
ATTRIBUTED_SIG = "Attributed(uint256,address,address,uint256,uint256,uint256)"

RAIL_CREATED_TOPIC = topic0(RAIL_CREATED_SIG)
RAIL_SETTLED_TOPIC = topic0(RAIL_SETTLED_SIG)
RAIL_TERMINATED_TOPIC = topic0(RAIL_TERMINATED_SIG)
ATTRIBUTED_TOPIC = topic0(ATTRIBUTED_SIG)


class LogError(ValueError):
    """A log claims a topic of ours but does not have the shape that topic implies."""


# ---------------------------------------------------------------- primitive ABI


def _hex(value: str) -> str:
    if not isinstance(value, str) or not value.startswith("0x"):
        raise LogError(f"not a hex string: {value!r}")
    return value.lower()


def _int_from_word(word: str, what: str) -> int:
    if len(word) != 64:
        raise LogError(f"{what}: word is {len(word)} hex chars, expected 64")
    try:
        return int(word, 16)
    except ValueError as exc:  # pragma: no cover - unreachable for valid hex
        raise LogError(f"{what}: not hex") from exc


def _address_from_word(word: str, what: str) -> str:
    if len(word) != 64:
        raise LogError(f"{what}: word is {len(word)} hex chars, expected 64")
    if word[:24] != "0" * 24:
        raise LogError(f"{what}: address word has dirty high bytes ({word[:24]})")
    return "0x" + word[24:]


def _uint(value: int) -> str:
    if value < 0 or value >= 1 << 256:
        raise LogError(f"uint256 out of range: {value}")
    return f"{value:064x}"


def address_word(address: str) -> str:
    address = _hex(address)
    if len(address) != 42:
        raise LogError(f"address is {len(address) - 2} hex chars, expected 40")
    return "0" * 24 + address[2:]


def int_to_hex(value: int) -> str:
    return "0x" + _uint(value)


def hex_to_int(value: str | int) -> int:
    if isinstance(value, int):
        return value
    return int(_hex(value), 16)


def canonical_address(raw: str) -> str:
    """Lower-case, 0x-prefixed, checks length. Contract address in a log."""
    raw = _hex(raw)
    if len(raw) != 42:
        raise LogError(f"log address is not 20 bytes: {raw}")
    return raw


# ---------------------------------------------------------------------- events


@dataclass(frozen=True)
class LogBase:
    block_number: int
    log_index: int
    block_hash: str
    tx_hash: str
    contract: str = ""

    @property
    def key(self) -> tuple[str, str, int]:
        """Identity of a log on a *specific* chain: (blockHash, txHash, logIndex)."""
        return (self.block_hash, self.tx_hash, self.log_index)

    @property
    def order(self) -> tuple[int, int]:
        return (self.block_number, self.log_index)


@dataclass(frozen=True)
class RailCreated(LogBase):
    rail_id: int = 0
    payer: str = ""
    payee: str = ""
    token: str = ""
    operator: str = ""
    validator: str = ""
    service_fee_recipient: str = ""
    commission_rate_bps: int = 0


@dataclass(frozen=True)
class RailSettled(LogBase):
    rail_id: int = 0
    total_settled: int = 0
    net_payee: int = 0
    operator_commission: int = 0
    network_fee: int = 0
    settled_up_to: int = 0

    def assert_splits(self) -> None:
        """totalSettledAmount is exactly what the payee, operator and protocol get.

        This is the check that makes volume and fees the same fact seen twice; if
        a log ever disagrees with itself the indexer refuses it instead of
        silently scoring a break.
        """
        if self.total_settled != self.net_payee + self.operator_commission + self.network_fee:
            raise LogError(
                f"rail {self.rail_id} log {self.block_number}:{self.log_index}: "
                f"settled {self.total_settled} != net {self.net_payee} + commission "
                f"{self.operator_commission} + network {self.network_fee}"
            )


@dataclass(frozen=True)
class RailTerminated(LogBase):
    rail_id: int = 0
    by: str = ""
    end_epoch: int = 0


@dataclass(frozen=True)
class Attributed(LogBase):
    stream_id: int = 0
    payer: str = ""
    operator: str = ""
    volume_usd_e6: int = 0
    fee_usd_e6: int = 0
    epoch: int = 0


def _base(entry: dict) -> dict:
    topics = entry.get("topics") or []
    if not topics:
        raise LogError("log has no topics")
    data = _hex(entry.get("data", "0x"))
    if len(data) % 2:
        raise LogError("odd-length data hex")
    body = data[2:]
    return {
        "topics": [_hex(t) for t in topics],
        "data": body,
        "block_number": hex_to_int(entry.get("blockNumber", 0)),
        "log_index": hex_to_int(entry.get("logIndex", 0)),
        "block_hash": _hex(entry.get("blockHash", "0x")),
        "tx_hash": _hex(entry.get("transactionHash", "0x")),
        "contract": canonical_address(entry.get("address", "0x" + "0" * 40)),
    }


def decode_log(entry: dict, expected_contract: str | None = None):
    """Decode one RPC log. Returns None when the log is not one of ours.

    `expected_contract` filters by emitter: a log with the right topic from a
    different address is ignored, not decoded, because anyone can emit any topic.
    """
    if entry.get("removed"):
        return None
    b = _base(entry)
    if expected_contract is not None and b["contract"] != _hex(expected_contract):
        return None
    t = b["topics"]
    head = t[0]
    if head == RAIL_CREATED_TOPIC:
        if len(t) != 4:
            raise LogError(f"RailCreated expects 4 topics, got {len(t)}")
        if len(b["data"]) != 5 * 64:
            raise LogError(f"RailCreated data is {len(b['data']) // 2} bytes, expected 160")
        d = [b["data"][i * 64:(i + 1) * 64] for i in range(5)]
        return RailCreated(
            block_number=b["block_number"], log_index=b["log_index"],
            block_hash=b["block_hash"], tx_hash=b["tx_hash"], contract=b["contract"],
            rail_id=_int_from_word(t[1][2:], "railId"),
            payer=_address_from_word(t[2][2:], "payer"),
            payee=_address_from_word(t[3][2:], "payee"),
            token=_address_from_word(d[0], "token"),
            operator=_address_from_word(d[1], "operator"),
            validator=_address_from_word(d[2], "validator"),
            service_fee_recipient=_address_from_word(d[3], "serviceFeeRecipient"),
            commission_rate_bps=_int_from_word(d[4], "commissionRateBps"),
        )
    if head == RAIL_SETTLED_TOPIC:
        if len(t) != 2:
            raise LogError(f"RailSettled expects 2 topics, got {len(t)}")
        if len(b["data"]) != 5 * 64:
            raise LogError(f"RailSettled data is {len(b['data']) // 2} bytes, expected 160")
        d = [b["data"][i * 64:(i + 1) * 64] for i in range(5)]
        ev = RailSettled(
            block_number=b["block_number"], log_index=b["log_index"],
            block_hash=b["block_hash"], tx_hash=b["tx_hash"], contract=b["contract"],
            rail_id=_int_from_word(t[1][2:], "railId"),
            total_settled=_int_from_word(d[0], "totalSettledAmount"),
            net_payee=_int_from_word(d[1], "totalNetPayeeAmount"),
            operator_commission=_int_from_word(d[2], "operatorCommission"),
            network_fee=_int_from_word(d[3], "networkFee"),
            settled_up_to=_int_from_word(d[4], "settledUpTo"),
        )
        ev.assert_splits()
        return ev
    if head == RAIL_TERMINATED_TOPIC:
        if len(t) != 3:
            raise LogError(f"RailTerminated expects 3 topics, got {len(t)}")
        if len(b["data"]) != 64:
            raise LogError(f"RailTerminated data is {len(b['data']) // 2} bytes, expected 32")
        return RailTerminated(
            block_number=b["block_number"], log_index=b["log_index"],
            block_hash=b["block_hash"], tx_hash=b["tx_hash"], contract=b["contract"],
            rail_id=_int_from_word(t[1][2:], "railId"),
            by=_address_from_word(t[2][2:], "by"),
            end_epoch=_int_from_word(b["data"], "endEpoch"),
        )
    if head == ATTRIBUTED_TOPIC:
        if len(t) != 4:
            raise LogError(f"Attributed expects 4 topics, got {len(t)}")
        if len(b["data"]) != 3 * 64:
            raise LogError(f"Attributed data is {len(b['data']) // 2} bytes, expected 96")
        d = [b["data"][i * 64:(i + 1) * 64] for i in range(3)]
        return Attributed(
            block_number=b["block_number"], log_index=b["log_index"],
            block_hash=b["block_hash"], tx_hash=b["tx_hash"], contract=b["contract"],
            stream_id=_int_from_word(t[1][2:], "streamId"),
            payer=_address_from_word(t[2][2:], "payer"),
            operator=_address_from_word(t[3][2:], "operator"),
            volume_usd_e6=_int_from_word(d[0], "volumeUsd"),
            fee_usd_e6=_int_from_word(d[1], "feeUsd"),
            epoch=_int_from_word(d[2], "epoch"),
        )
    return None


def encode_log(event) -> dict:
    """The inverse of `decode_log`, used to emit `Attributed` and to build fixtures."""
    if isinstance(event, RailCreated):
        return {
            "address": event.contract,
            "topics": [RAIL_CREATED_TOPIC, int_to_hex(event.rail_id),
                       "0x" + address_word(event.payer), "0x" + address_word(event.payee)],
            "data": "0x" + "".join([
                address_word(event.token), address_word(event.operator),
                address_word(event.validator), address_word(event.service_fee_recipient),
                _uint(event.commission_rate_bps),
            ]),
            "blockNumber": hex(event.block_number),
            "logIndex": hex(event.log_index),
            "blockHash": event.block_hash,
            "transactionHash": event.tx_hash,
        }
    if isinstance(event, RailSettled):
        return {
            "address": event.contract,
            "topics": [RAIL_SETTLED_TOPIC, int_to_hex(event.rail_id)],
            "data": "0x" + "".join(_uint(v) for v in (
                event.total_settled, event.net_payee, event.operator_commission,
                event.network_fee, event.settled_up_to)),
            "blockNumber": hex(event.block_number),
            "logIndex": hex(event.log_index),
            "blockHash": event.block_hash,
            "transactionHash": event.tx_hash,
        }
    if isinstance(event, RailTerminated):
        return {
            "address": event.contract,
            "topics": [RAIL_TERMINATED_TOPIC, int_to_hex(event.rail_id),
                       "0x" + address_word(event.by)],
            "data": "0x" + _uint(event.end_epoch),
            "blockNumber": hex(event.block_number),
            "logIndex": hex(event.log_index),
            "blockHash": event.block_hash,
            "transactionHash": event.tx_hash,
        }
    if isinstance(event, Attributed):
        return {
            "address": event.contract,
            "topics": [ATTRIBUTED_TOPIC, int_to_hex(event.stream_id),
                       "0x" + address_word(event.payer), "0x" + address_word(event.operator)],
            "data": "0x" + "".join(_uint(v) for v in (
                event.volume_usd_e6, event.fee_usd_e6, event.epoch)),
            "blockNumber": hex(event.block_number),
            "logIndex": hex(event.log_index),
            "blockHash": event.block_hash,
            "transactionHash": event.tx_hash,
        }
    raise TypeError(f"cannot encode {type(event).__name__}")
