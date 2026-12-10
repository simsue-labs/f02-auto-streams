"""The cap cannot be a defence; the gate has to be `P_open <= F_honest`.

1. a fee-proportional attacker's profit is `w P - w/(1-w) F`, so the 40% cap is
   the *break-even* cap at `P = 1.67 F` — every smaller cap is profitable there;
2. return on the attacker's spend falls as the cap rises, so `min(40%, bound)` is
   the wrong direction: a lower cap attracts a cheaper attack;
3. at `P_open = F_honest` every cap from 1% to 50% is unprofitable, which is what
   makes `P <= F` the gate rather than `P <= 1.67 F`;
4. an owner that splits 40% over k streams pays less for the same revenue, and the
   gate it needs tends to `P <= F` as k grows;
5. the composite is stricter than the fee-linear closed form, so the closed-form
   profit is an upper bound on the attacker's.

Run from the repository root: python3 -m unittest discover -s f02/tests -t .
"""

from __future__ import annotations

import unittest

from f02.indexer import gate


class ClosedForm(unittest.TestCase):
    def test_cost_to_weight(self):
        self.assertAlmostEqual(gate.cost_to_weight(0.4, 1_000), 666.67, places=1)
        self.assertAlmostEqual(gate.cost_to_weight(0.0, 1_000), 0.0)
        with self.assertRaises(ValueError):
            gate.cost_to_weight(1.0, 1_000)

    def test_40_percent_is_the_break_even_cap_at_1_67(self):
        self.assertLess(abs(gate.profit(0.4, 1_670, 1_000)), 2.0)
        self.assertGreater(gate.profit(0.3, 1_670, 1_000), 50.0)

    def test_smaller_caps_are_more_profitable_per_dollar(self):
        returns = [gate.return_on_spend(c, 1_670, 1_000)
                   for c in (0.05, 0.10, 0.20, 0.30, 0.40)]
        self.assertEqual(returns, sorted(returns, reverse=True))

    def test_pool_equal_to_honest_fees_makes_every_cap_unprofitable(self):
        for cap in (0.01, 0.05, 0.10, 0.20, 0.30, 0.40, 0.50):
            self.assertLess(gate.profit(cap, 1_000, 1_000), 0, cap)

    def test_the_profit_returns_at_any_weight_once_the_pool_beats_the_fee_base(self):
        # The break-even weight is 1 - F/P, so just above P = F a very small cap
        # is already in profit and the threshold recedes to zero as the cap does.
        self.assertGreater(gate.profit(0.005, 1_010, 1_000), 0)
        self.assertLess(gate.profit(0.10, 1_010, 1_000), 0)


class Gate(unittest.TestCase):
    def test_single_stream_gate_is_1_67(self):
        self.assertAlmostEqual(gate.gate_pool(1_000, 0.4, 1), 1_666.67, places=1)
        self.assertTrue(gate.gate_ok(1_600, 1_000, 0.4, 1))
        self.assertFalse(gate.gate_ok(1_700, 1_000, 0.4, 1))

    def test_many_streams_gate_tends_to_the_fee_base(self):
        self.assertAlmostEqual(gate.gate_pool(1_000, 0.4, 50), 1_008.06, places=1)
        self.assertFalse(gate.gate_ok(1_100, 1_000, 0.4, 50))

    def test_widest_gate_streams(self):
        self.assertIsNone(gate.widest_gate_streams(900, 1_000))
        self.assertEqual(gate.widest_gate_streams(1_100, 1_000), 5)
        self.assertEqual(gate.widest_gate_streams(1_300, 1_000), 2)


class Splitting(unittest.TestCase):
    def test_split_cost_falls_and_bottoms_at_the_weight(self):
        costs = [gate.split_cost(0.4, k, 1_000) for k in (1, 3, 10, 100)]
        self.assertEqual(costs, sorted(costs, reverse=True))
        self.assertGreater(costs[-1], 0.4 * 1_000)
        self.assertLess(costs[-1], 0.41 * 1_000)

    def test_split_profit_rises_with_the_same_envelope(self):
        p = [gate.split_profit(0.4, k, 1_670, 1_000) for k in (1, 3, 10, 100)]
        self.assertEqual(p, sorted(p))
        self.assertGreater(p[-1], 260)

    def test_invalid_inputs(self):
        with self.assertRaises(ValueError):
            gate.split_cost(0.4, 0, 1_000)
        with self.assertRaises(ValueError):
            gate.gate_pool(1_000, 0.4, 0)


class CompositeCheck(unittest.TestCase):
    def test_the_composite_is_cheaper_for_the_attacker(self):
        # 40 counted clients against 25 honest ones is a 1.26x score advantage,
        # so a sub-cap weight costs 25/40 of the squared ratio, not the ratio.
        for w in (0.01, 0.1, 0.3, 0.4):
            s = gate.swarm_profit(w, 1_670, 1_000)
            self.assertTrue(s["composite_is_cheaper"], w)

    def test_composite_discount_at_the_cap(self):
        s = gate.swarm_profit(0.4, 1_670, 1_000)
        self.assertAlmostEqual(s["closed_form_spend"], 666.67, places=1)
        self.assertAlmostEqual(s["spend_usd_per_day"], 277.78, places=1)
        # and the profit the closed form reports is a lower bound
        self.assertGreater(s["profit_usd_per_day"], gate.profit(0.4, 1_670, 1_000))


if __name__ == "__main__":
    unittest.main()
