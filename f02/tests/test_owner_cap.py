"""The cap must bind the owner, not the stream record.

`results/split.md` shows why: five open slots and a 40% per-stream cap let one
owner take up to the whole pool by registering five streams. These tests pin the
owner cap that closes it, and the behaviour it must not change.
"""

from __future__ import annotations

import unittest

from f02.sim.mechanism import OPEN_SLOTS, Config, StreamTable
from f02.sim.fixed import SCALE


def build(owner_cap_frac: int, honest: int = 0, attacker: int = 0) -> tuple[StreamTable, dict[int, int]]:
    cfg = Config(owner_cap_frac=owner_cap_frac)
    t = StreamTable(cfg)
    slots = list(OPEN_SLOTS)
    scores: dict[int, int] = {}
    i = 0
    for n in range(honest):
        t.register(f"honest{n}", 0, 1_000, slot=slots[i])
        t.advance(cfg.timelock + 1)
        scores[slots[i]] = SCALE // 100
        i += 1
    for _ in range(attacker):
        t.register("attacker", 0, 1_000, slot=slots[i])
        t.advance(cfg.timelock + 1)
        scores[slots[i]] = SCALE
        i += 1
    return t, scores


class OwnerCap(unittest.TestCase):
    def test_one_owner_cannot_take_more_than_its_cap(self):
        t, scores = build(owner_cap_frac=4, honest=0, attacker=5)
        targets = t.allocate(scores)
        attacker = sum(targets[s] for s in OPEN_SLOTS)
        self.assertLessEqual(attacker, t.owner_cap)
        self.assertGreater(attacker, 0)

    def test_without_owner_cap_the_owner_takes_nearly_everything(self):
        t, scores = build(owner_cap_frac=0, honest=0, attacker=5)
        targets = t.allocate(scores)
        attacker = sum(targets[s] for s in OPEN_SLOTS)
        self.assertGreater(attacker, 2 * t.cap)      # the whole pool, not one stream's cap
        self.assertAlmostEqual(attacker, SCALE * 3 // 100, delta=SCALE // 1000)

    def test_per_stream_cap_still_binds(self):
        t, scores = build(owner_cap_frac=4, honest=4, attacker=1)
        targets = t.allocate(scores)
        for slot, w in targets.items():
            self.assertLessEqual(w, t.cap)

    def test_honest_owners_under_the_cap_are_untouched(self):
        # four honest streams at a quarter of the pool each: nothing to trim
        t, scores = build(owner_cap_frac=4, honest=4, attacker=0)
        targets = t.allocate(scores)
        total = sum(targets.values())
        self.assertLessEqual(total, SCALE * 3 // 100)
        self.assertAlmostEqual(total, SCALE * 3 // 100, delta=SCALE // 1000)

    def test_honest_cost_of_the_owner_cap(self):
        # With five slots, an even market gives each stream 20% of the envelope.
        # One or two streams stay under a 40% owner cap; three are clipped, and
        # that is the price of the rule. Measured here, not assumed.
        two, scores2 = build(owner_cap_frac=4, honest=0, attacker=0)
        # one honest owner holding two streams, plus three other owners
        slots = list(OPEN_SLOTS)
        for i, slot in enumerate(slots[:2]):
            two.register("big", 0, 1_000, slot=slot)
            two.advance(two.cfg.timelock + 1)
            scores2[slot] = SCALE // 100
        for slot in slots[2:]:
            two.register(f"small{slot}", 0, 1_000, slot=slot)
            two.advance(two.cfg.timelock + 1)
            scores2[slot] = SCALE // 100
        targets = two.allocate(scores2)
        big = sum(targets[s] for s in slots[:2])
        self.assertAlmostEqual(big / two.cfg.pool, 0.4, delta=0.01)   # 2 streams = exactly the cap

        three, scores3 = build(owner_cap_frac=4, honest=0, attacker=0)
        for i, slot in enumerate(slots[:3]):
            three.register("big", 0, 1_000, slot=slot)
            three.advance(three.cfg.timelock + 1)
            scores3[slot] = SCALE // 100
        for slot in slots[3:]:
            three.register(f"small{slot}", 0, 1_000, slot=slot)
            three.advance(three.cfg.timelock + 1)
            scores3[slot] = SCALE // 100
        targets3 = three.allocate(scores3)
        big3 = sum(targets3[s] for s in slots[:3])
        self.assertLessEqual(big3, three.owner_cap)                   # clipped
        self.assertAlmostEqual(big3 / three.cfg.pool, 0.4, delta=0.01)

    def test_pool_is_never_oversubscribed(self):
        for owner_cap in (0, 4, 10):
            t, scores = build(owner_cap_frac=owner_cap, honest=2, attacker=3)
            targets = t.allocate(scores)
            self.assertLessEqual(sum(targets.values()), SCALE * 3 // 100)
            self.assertGreaterEqual(min(targets.values()), 0)


if __name__ == "__main__":
    unittest.main()
