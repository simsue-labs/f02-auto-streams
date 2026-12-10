"""The payoff plan in front of the reserve: share, holdback, forfeiture.

1. a stream's daily payout is its weight share of the stated reward, in micro-dollars;
2. an honest stream is paid everything it earned, just `H` months late — at steady state
   the reserve holds exactly `H` months of payouts, which is the working capital the
   FIP must state;
3. a challenge proven in month `L` forfeits the whole holdback and stops the stream
   from accruing again, so caught-inside-`H` is net-negative by construction;
4. inputs that cannot describe a stream (negative weight, weight above the pool, a
   challenge outside the horizon) raise instead of silently modelling nonsense.

Run from the repository root: python3 -m unittest discover -s f02/tests -t .
"""

from __future__ import annotations

import unittest

from f02.indexer.payoff import DAYS_PER_MONTH, MICRO, compare, payout_per_day, plan


class Share(unittest.TestCase):
    def test_payout_is_the_weight_share_of_the_reward(self):
        # 10 of 40 units of weight, $100,000 a day -> a quarter, $25,000 a day
        self.assertEqual(payout_per_day(10 * 10**18, 40 * 10**18, 100_000), 25_000 * MICRO)

    def test_weight_above_the_pool_is_refused(self):
        with self.assertRaises(ValueError):
            payout_per_day(2, 1, 1_000)

    def test_no_weight_pays_nobody(self):
        with self.assertRaises(ValueError):
            payout_per_day(0, 0, 1_000)


class HonestRun(unittest.TestCase):
    def test_everything_earned_is_eventually_released(self):
        p = plan(1, 4, 1_000, months=6, horizon_months=18)
        self.assertTrue(p["fully_released"])
        self.assertEqual(p["released_usd"], p["earned_usd"])
        self.assertEqual(p["held_usd"], 0)

    def test_steady_state_holdback_is_the_holdback_period(self):
        p = plan(1, 4, 12_000, months=6, horizon_months=18)
        # $3,000 a day at a 6-month holdback: $540,000 held at steady state
        self.assertAlmostEqual(p["payout_usd_per_day"], 3_000, places=6)
        self.assertAlmostEqual(p["steady_state_months_of_payout"], 6.0, places=6)

    def test_nothing_is_released_before_the_holdback_elapses(self):
        p = plan(1, 1, 300, months=6, horizon_months=6, drain=False)
        self.assertEqual(p["released_usd"], 0)
        self.assertAlmostEqual(p["held_usd"], 300 * 180, places=6)

    def test_a_stream_that_ends_is_paid_out_during_the_drain(self):
        p = plan(1, 1, 300, months=6, horizon_months=6)
        self.assertTrue(p["fully_released"])
        self.assertAlmostEqual(p["released_usd"], 300 * 180, places=6)


class Challenge(unittest.TestCase):
    def test_a_challenge_forfeits_the_whole_holdback(self):
        p = plan(1, 4, 12_000, months=6, horizon_months=18, challenge_month=4)
        # caught after 4 months of accrual: those 4 months are lost, nothing released
        self.assertAlmostEqual(p["forfeited_usd"], 4 * DAYS_PER_MONTH * 3_000, places=6)
        self.assertEqual(p["released_usd"], 0)
        self.assertEqual(p["earned_usd"], p["forfeited_usd"])

    def test_a_forfeited_stream_never_pays_again(self):
        p = plan(1, 4, 12_000, months=6, horizon_months=18, challenge_month=4)
        after = [r for r in p["months_table"] if r["month"] > 4]
        self.assertTrue(after)
        self.assertTrue(all(r["released_usd"] == 0 for r in after))
        self.assertEqual(p["held_usd"], 0)

    def test_breakeven_detection_is_twice_the_holdback(self):
        for months in (3, 6, 12):
            self.assertEqual(plan(1, 1, 100, months=months)["breakeven_detection_months"],
                             2 * months)

    def test_a_challenge_outside_the_horizon_is_refused(self):
        with self.assertRaises(ValueError):
            plan(1, 1, 100, horizon_months=12, challenge_month=13)


class Compare(unittest.TestCase):
    def test_compare_reports_both_scenarios(self):
        c = compare(1, 4, 12_000, challenge_month=4)
        self.assertTrue(c["honest"]["fully_released"])
        self.assertEqual(c["caught"]["released_usd"], 0)
        self.assertGreater(c["forfeited_usd"], 0)


if __name__ == "__main__":
    unittest.main()
