"""The rolling reserve ledger: hold back H months, forfeit the whole holdback.

1. a payout is not spendable when earned — it lands in the reserve with a release
   epoch H months later, and releases in order;
2. nothing is created or lost: released + forfeited + held equals earned at every
   step, including after a forfeiture;
3. a forfeited stream can never release or accrue again (a second holdback would
   rebuild the attacker's stake);
4. the honest cost is the holdback itself, about H months of payouts in steady
   state, which is the burden the FIP must state.

Run from the repository root: python3 -m unittest discover -s f02/tests -t .
"""

from __future__ import annotations

import unittest

from f02.indexer.reserve import EPOCHS_PER_DAY, Reserve, steam_of_payouts

DAY = EPOCHS_PER_DAY
MONTH = 30 * DAY


class Holdback(unittest.TestCase):
    def test_nothing_releases_before_the_holdback_elapses(self):
        r = Reserve(months=6)
        r.accrue(0, 1_000)
        self.assertEqual(r.release(MONTH * 6 - 1), 0)
        self.assertEqual(r.held(), 1_000)
        self.assertEqual(r.release(MONTH * 6), 1_000)
        self.assertEqual(r.held(), 0)

    def test_releases_in_order_and_partially(self):
        r = Reserve(months=1)
        r.accrue(0, 100)
        r.accrue(MONTH // 2, 200)
        self.assertEqual(r.release(MONTH + 10), 100)
        self.assertEqual(r.held(), 200)
        self.assertEqual(r.release(MONTH + MONTH // 2), 200)

    def test_the_ledger_balances_after_every_step(self):
        r = Reserve(months=2)
        for e in range(0, 6 * MONTH, MONTH // 3):
            r.accrue(e, 50)
            r.release(e)
            r.check()
        self.assertEqual(r.released + r.held() + r.forfeited, r.earned)

    def test_forfeit_takes_the_whole_holdback_and_is_permanent(self):
        r = Reserve(months=3)
        r.accrue(0, 500)
        r.accrue(MONTH, 500)
        self.assertEqual(r.forfeit(), 1_000)
        r.check()
        self.assertEqual(r.release(MONTH * 100), 0, "a forfeited holdback never pays out")
        with self.assertRaises(PermissionError):
            r.accrue(MONTH * 100, 10)

    def test_a_forfeit_after_partial_release_takes_only_what_is_held(self):
        r = Reserve(months=1)
        r.accrue(0, 300)
        self.assertEqual(r.release(MONTH), 300)
        r.accrue(MONTH, 400)
        self.assertEqual(r.forfeit(), 400)
        r.check()

    def test_next_release_epoch(self):
        r = Reserve(months=1)
        self.assertIsNone(r.next_release_epoch())
        r.accrue(7, 10)
        self.assertEqual(r.next_release_epoch(), 7 + MONTH)

    def test_negative_or_zero_inputs(self):
        r = Reserve(months=1)
        r.accrue(0, 0)
        self.assertEqual(r.earned, 0)
        with self.assertRaises(ValueError):
            r.accrue(0, -1)
        with self.assertRaises(ValueError):
            Reserve(months=-1)

    def test_negative_or_zero_amounts(self):
        r = Reserve(months=1)
        with self.assertRaises(ValueError):
            r.accrue(0, -5)


class HonestCost(unittest.TestCase):
    def test_steady_state_is_about_the_holdback(self):
        out = steam_of_payouts(payout_per_epoch=1_000, epochs=400 * DAY, months=6)
        self.assertAlmostEqual(out["steady_state_months_of_payout"], 6.0, places=1)
        self.assertAlmostEqual(out["payout_per_day_usd"], 2.88, places=1)
        self.assertEqual(out["earned"], out["released"] + out["held"])


if __name__ == "__main__":
    unittest.main()
