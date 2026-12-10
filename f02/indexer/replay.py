"""Reorg-safe log storage.

An indexer that trusts arrival order is wrong twice: RPC providers deliver logs
out of order, and a reorg replaces blocks. `LogStore` keeps logs keyed by
(blockHash, txHash, logIndex), so re-delivering a page changes nothing, and it
can drop everything at or above a block number the caller saw change.

Coverage is tracked as a set of [from, to] intervals, so the caller can ask
which ranges still need fetching instead of guessing.
"""

from __future__ import annotations

import json

from .events import decode_log, hex_to_int, LogError


class LogStore:
    def __init__(self, contract: str | None = None) -> None:
        self.contract = contract.lower() if contract else None
        self._entries: dict[tuple[str, str, int], dict] = {}
        self._coverage: list[tuple[int, int]] = []
        self.rejected: list[tuple[dict, str]] = []

    # ------------------------------------------------------------------ ingest
    def ingest(self, entries: list[dict]) -> int:
        """Add raw logs. Returns how many were new (idempotent on re-delivery)."""
        added = 0
        for entry in entries:
            if entry.get("removed"):
                # A provider may announce a removal explicitly; act on it.
                try:
                    key = self._key(entry)
                except LogError:
                    continue
                if self._entries.pop(key, None) is not None:
                    added -= 1
                continue
            try:
                decoded = decode_log(entry, self.contract)
            except LogError as exc:
                # Keep the reason: a log that claims our topic but is malformed
                # must be visible in the report, never silently skipped.
                self.rejected.append((entry, str(exc)))
                continue
            if decoded is None:
                continue
            key = decoded.key
            if key in self._entries:
                continue
            self._entries[key] = entry
            added += 1
        return added

    def _key(self, entry: dict) -> tuple[str, str, int]:
        return (
            str(entry.get("blockHash", "")).lower(),
            str(entry.get("transactionHash", "")).lower(),
            hex_to_int(entry.get("logIndex", 0)),
        )

    # ------------------------------------------------------------------ reorgs
    def rollback(self, from_block: int) -> int:
        """Forget every log at or above `from_block`; returns how many were dropped.

        Call this when the block at `from_block` is seen with a different hash
        (or is simply gone), then re-ingest from that height.
        """
        drop = [k for k, e in self._entries.items()
                if hex_to_int(e.get("blockNumber", 0)) >= from_block]
        for k in drop:
            del self._entries[k]
        kept: list[tuple[int, int]] = []
        for lo, hi in self._coverage:
            if hi < from_block:
                kept.append((lo, hi))
            elif lo < from_block:
                kept.append((lo, from_block - 1))
        self._coverage = _merge(kept)
        return len(drop)

    def note_range(self, lo: int, hi: int) -> None:
        """Record that blocks [lo, hi] have been fully fetched (empty ranges count)."""
        if hi < lo:
            return
        self._coverage = _merge(self._coverage + [(lo, hi)])

    def gaps(self, lo: int, hi: int) -> list[tuple[int, int]]:
        """Ranges inside [lo, hi] that have never been fetched."""
        missing: list[tuple[int, int]] = []
        cursor = lo
        for a, b in self._coverage:
            if b < cursor or a > hi:
                continue
            if a > cursor:
                missing.append((cursor, a - 1))
            cursor = max(cursor, b + 1)
            if cursor > hi:
                break
        if cursor <= hi:
            missing.append((cursor, hi))
        return missing

    # ------------------------------------------------------------------ reading
    def decoded(self, kind=None) -> list:
        """Our logs, oldest first, as decoded events (optionally one type)."""
        out = []
        for entry in self._entries.values():
            ev = decode_log(entry, self.contract)
            if ev is None:
                continue
            if kind is not None and not isinstance(ev, kind):
                continue
            out.append(ev)
        out.sort(key=lambda e: e.order)
        return out

    def block_hashes(self) -> dict[int, set[str]]:
        """Every hash seen per height, so a caller can spot a competing block."""
        seen: dict[int, set[str]] = {}
        for e in self._entries.values():
            h = hex_to_int(e.get("blockNumber", 0))
            seen.setdefault(h, set()).add(str(e.get("blockHash", "")).lower())
        return seen

    def reorg_height(self) -> int | None:
        """Lowest height that has more than one block hash, if any."""
        multi = [h for h, hashes in self.block_hashes().items() if len(hashes) > 1]
        return min(multi) if multi else None

    def __len__(self) -> int:
        return len(self._entries)

    # --------------------------------------------------------------- snapshots
    def to_json(self) -> str:
        """Serialise the raw logs, so a restart does not need a re-fetch."""
        return json.dumps({
            "contract": self.contract,
            "coverage": self._coverage,
            "entries": sorted(self._entries.values(),
                              key=lambda e: (hex_to_int(e.get("blockNumber", 0)),
                                             hex_to_int(e.get("logIndex", 0)))),
        }, sort_keys=True)

    @classmethod
    def from_json(cls, text: str) -> "LogStore":
        data = json.loads(text)
        store = cls(data.get("contract"))
        store.ingest(data.get("entries", []))
        for lo, hi in data.get("coverage", []):
            store.note_range(lo, hi)
        return store


def _merge(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    if not intervals:
        return []
    intervals = sorted(intervals)
    out = [intervals[0]]
    for lo, hi in intervals[1:]:
        a, b = out[-1]
        if lo <= b + 1:
            out[-1] = (a, max(b, hi))
        else:
            out.append((lo, hi))
    return out
