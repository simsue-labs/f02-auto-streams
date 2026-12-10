"""Invariant tests for the auto-stream mechanism.

These are the claims the design makes in SPEC.md, exercised as code:

1. the non-burn weights never sum above 1, for any operation order;
2. the stream table never holds more than f02's 8 records, even counting
   writes that are still queued;
3. a weight increase never takes effect before its timelock;
4. a weight decrease takes effect immediately (safety-monotone);
5. an incumbent cannot be evicted before its minimum lifetime;
6. an upheld objection cancels the write;
7. `normalise` never distributes more than the pool, nor more than the cap to
   one stream;
8. everything is deterministic: the same seed replays the same event log.

Run from the repository root:
    python3 -m unittest discover -s f02/tests -t .
"""

from __future__ import annotations

import random
import unittest

from f02.sim.fixed import SCALE, InvariantError, checked_weights, normalise
from f02.sim.mechanism import (CONSENSUS_SLOT, OPEN_SLOTS, Config, Kind,
                               Status, StreamTable)


def small_cfg(**kw) -> Config:
    base = dict(pool=SCALE * 3 // 100, cap_frac=4, timelock=7, min_lifetime=30,
                challenge_window=2, dust_gate=0)
    base.update(kw)
    return Config(**base)


class WeightGuardrail(unittest.TestCase):
    def test_checked_weights_accepts_exactly_one(self):
        self.assertEqual(checked_weights({1: SCALE // 2, 2: SCALE // 2}), 0)

    def test_checked_weights_rejects_over_one(self):
        with self.assertRaises(InvariantError):
            checked_weights({1: SCALE // 2, 2: SCALE // 2 + 1})

    def test_checked_weights_rejects_negative(self):
        with self.assertRaises(InvariantError):
            checked_weights({1: -1})

    def test_normalise_never_overshoots(self):
        rng = random.Random(1)
        for _ in range(2_000):
            scores = {s: rng.randrange(0, 10**12) for s in range(3, 8)}
            pool = rng.randrange(0, SCALE)
            cap = rng.randrange(1, pool + 1) if pool else 1
            out = normalise(scores, pool, cap)
            self.assertLessEqual(sum(out.values()), pool)
            for v in out.values():
                self.assertLessEqual(v, cap)
                self.assertGreaterEqual(v, 0)

    def test_normalise_caps_and_still_fills(self):
        out = normalise({3: 900, 4: 100}, SCALE // 10, SCALE // 25)
        self.assertEqual(out[3], SCALE // 25)
        self.assertLessEqual(sum(out.values()), SCALE // 10)


class TableInvariants(unittest.TestCase):
    def setUp(self) -> None:
        self.t = StreamTable(small_cfg())

    def test_admission_grants_no_weight(self):
        self.t.register("a", SCALE // 100, 1_000)
        self.t.advance(7)
        self.assertEqual(self.t.stream(3).weight, 0)

    def test_increase_waits_for_timelock(self):
        self.t.register("a", 0, 1_000)
        self.t.advance(7)
        self.t.crank({3: 1})
        w = [x for x in self.t.queued if x.kind == Kind.RAISE][0]
        self.assertEqual(self.t.stream(3).weight, 0)
        self.t.advance(6)
        self.assertEqual(self.t.stream(3).weight, 0)
        self.t.advance(1)
        self.assertEqual(self.t.stream(3).weight, w.weight)

    def test_decrease_is_immediate(self):
        self.t.register("a", 0, 1_000)
        self.t.advance(7)
        self.t.crank({3: 1})
        self.t.advance(7)
        self.assertGreater(self.t.stream(3).weight, 0)
        self.t.request_weight(3, 0)
        self.assertEqual(self.t.stream(3).weight, 0)

    def test_rate_limit_on_increase(self):
        self.t.register("a", 0, 1_000)
        self.t.advance(7)
        w = self.t.request_weight(3, SCALE // 10)
        self.assertEqual(w.weight, self.t.cfg.rate_limit)

    def test_no_eviction_before_min_lifetime(self):
        for owner in ("a", "b", "c", "d", "e"):
            self.t.register(owner, SCALE // 200, 1_000)
        self.t.advance(7)
        self.assertEqual(self.t.free_slot(), None)
        with self.assertRaises(PermissionError):
            self.t.register("intruder", 0, 1_000, price=1_000)

    def test_eviction_after_min_lifetime(self):
        for owner in ("a", "b", "c", "d", "e"):
            self.t.register(owner, SCALE // 200, 1_000)
        self.t.advance(7)
        self.t.advance(30)
        w = self.t.register("intruder", 0, 1_000, price=1_000)
        self.assertEqual(w.kind, Kind.HANDOVER)
        self.assertEqual(self.t.table_rows(), 8)

    def test_table_never_exceeds_eight(self):
        for owner in ("a", "b", "c", "d", "e"):
            self.t.register(owner, 0, 1_000)
        for extra in ("f", "g", "h", "i"):
            try:
                self.t.register(extra, 0, 1_000, price=1_000)
            except PermissionError:
                pass
            self.assertLessEqual(len(self.t.occupied()), 8)

    def test_upheld_objection_cancels(self):
        self.t.register("a", 0, 1_000)
        self.t.advance(7)
        w = self.t.request_weight(3, SCALE // 100)
        self.t.challenge(w, upheld=True)
        self.t.advance(7)
        self.assertEqual(self.t.stream(3).weight, 0)

    def test_objection_after_window_closed(self):
        self.t.register("a", 0, 1_000)
        self.t.advance(7)
        w = self.t.request_weight(3, SCALE // 100)
        self.t.advance(3)
        with self.assertRaises(PermissionError):
            self.t.challenge(w, upheld=True)

    def test_exit_is_immediate_and_frees_the_slot(self):
        self.t.register("a", SCALE // 100, 1_000)
        self.t.advance(7)
        self.t.exit_stream(3)
        self.assertEqual(self.t.stream(3).weight, 0)
        self.t.advance(7)
        self.assertIsNone(self.t.streams.get(3))
        self.assertEqual(self.t.free_slot(), 3)


class RandomisedInvariants(unittest.TestCase):
    """Random operation order: the guardrail must hold after every step."""

    def test_random_sequences(self):
        for seed in range(120):
            rng = random.Random(seed)
            t = StreamTable(small_cfg())
            for _ in range(160):
                op = rng.randrange(6)
                try:
                    if op == 0:
                        t.register(f"o{rng.randrange(9)}", rng.randrange(0, SCALE // 20), 1_000,
                                   price=rng.choice([0, 1_000, 5_000]))
                    elif op == 1:
                        slots = [s for s in t.streams if s in OPEN_SLOTS]
                        if slots:
                            t.exit_stream(rng.choice(slots))
                    elif op == 2:
                        slots = [s for s in t.streams if s in OPEN_SLOTS]
                        if slots:
                            t.request_weight(rng.choice(slots), rng.randrange(0, SCALE // 10))
                    elif op == 3:
                        if t.queued:
                            t.challenge(rng.choice(t.queued), upheld=rng.random() < 0.3)
                    elif op == 4:
                        live = [s for s in t.streams if s in OPEN_SLOTS]
                        if live:
                            t.crank({s: rng.randrange(0, 10**9) for s in live})
                    else:
                        t.advance(rng.randrange(0, 12))
                except (PermissionError, InvariantError, KeyError):
                    pass  # refusals are part of the design
                t.assert_invariants()
                self.assertLessEqual(sum(t.open_weights().values()), t.cfg.pool)
                self.assertLessEqual(len(t.occupied()), 8)

    def test_deterministic_replay(self):
        logs = []
        for _ in range(2):
            rng = random.Random(99)
            t = StreamTable(small_cfg())
            for _ in range(60):
                try:
                    t.register(f"o{rng.randrange(5)}", rng.randrange(0, SCALE // 50), 1_000)
                except PermissionError:
                    pass
                t.advance(rng.randrange(1, 10))
            logs.append(list(t.events))
        self.assertEqual(logs[0], logs[1])

    def test_governed_schedules_never_break_the_header(self):
        # w1 + w2 can be set by their own governed schedules; the open pool is a
        # separate envelope, so a full open pool plus a full governed schedule
        # is the worst case f02 can see.
        t = StreamTable(small_cfg())
        for owner in ("a", "b", "c", "d", "e"):
            t.register(owner, SCALE // 200, 1_000)
        t.advance(7)
        t.crank({s: 1 for s in OPEN_SLOTS}, crawl=False)
        for _ in range(12):
            t.advance(7)
            t.crank({s: 1 for s in OPEN_SLOTS})
        t.governed[CONSENSUS_SLOT] = SCALE // 2
        t.governed[2] = SCALE * 45 // 100
        t.assert_invariants()
        self.assertGreater(t.burn_weight(), 0)


if __name__ == "__main__":
    unittest.main()
