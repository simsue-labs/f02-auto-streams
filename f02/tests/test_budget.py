"""The adversary budget's own claims, as assertions.

`results/adversary_budget.md` makes five statements. Each one is a test here, so
the table cannot drift from the mechanism: if a parameter moves and a claim
stops holding, the suite fails rather than the document ageing quietly.

The tests are deliberately about *relations* (more weight costs more, an extra
record buys nothing, a spike cannot reach the cap) rather than about today's
numbers, so a parameter change moves the table without breaking the suite --
except where the relation itself is the design claim.
"""

from __future__ import annotations

import json
import math
import pathlib
import subprocess
import sys
import unittest

from f02.sim import budget as B

OUT = pathlib.Path(__file__).resolve().parent.parent / "results"


class TestOneParameterSet(unittest.TestCase):
    def setUp(self) -> None:
        self.p = B.Params()

    def test_pool_matches_the_mechanism_module(self) -> None:
        from f02.sim import run
        self.assertEqual(self.p.pool, run.POOL_VALUE_PER_DAY)
        self.assertEqual(self.p.burn, run.REGISTRATION_BURN)

    def test_ticket_is_the_specs_week(self) -> None:
        self.assertEqual(self.p.ticket_usd, 100.0)
        self.assertEqual(self.p.ticket_period_days, 7.0)
        self.assertAlmostEqual(self.p.ticket_fee_per_day, 100.0 / 7 * 0.005)

    def test_honest_market_is_the_two_environments_the_model_defines(self) -> None:
        boot = B.honest("bootstrap", self.p)
        mature = B.honest("mature", self.p)
        self.assertAlmostEqual(boot["fees"], 40.0)
        self.assertAlmostEqual(mature["fees"], 320.0)
        self.assertLess(boot["clients"], mature["clients"])


class TestScoresAndShares(unittest.TestCase):
    def setUp(self) -> None:
        self.p = B.Params()

    def test_share_rises_with_spend_for_every_metric(self) -> None:
        for metric in ("volume", "fees", "clients", "composite"):
            last = -1.0
            for spend in (0.0, 1.0, 10.0, 100.0, 1_000.0):
                s = B.share(metric, spend, "bootstrap", self.p)
                self.assertGreaterEqual(s, last, metric)
                last = s

    def test_cost_to_share_is_monotone_in_the_target(self) -> None:
        prev = 0.0
        for w in (0.05, 0.1, 0.2, 0.4, 0.8):
            c = B.cost_to_share("fees", "bootstrap", w, self.p)
            self.assertIsNotNone(c)
            self.assertGreater(c, prev)
            prev = c

    def test_the_closed_form_for_fee_burn_holds(self) -> None:
        """cost(w) = w/(1-w) x F_honest, which is what SPEC §6.3 quotes."""
        f_h = B.honest("bootstrap", self.p)["fees"]
        for w in (0.1, 0.25, 0.4):
            c = B.cost_to_share("fees", "bootstrap", w, self.p)
            self.assertAlmostEqual(c, w / (1 - w) * f_h, places=4)

    def test_cost_to_share_rejects_impossible_fractions(self) -> None:
        with self.assertRaises(ValueError):
            B.cost_to_share("fees", "bootstrap", 1.0, self.p)
        with self.assertRaises(ValueError):
            B.cost_to_share("fees", "bootstrap", 0.0, self.p)


class TestBreadth(unittest.TestCase):
    """Claim: breadth is bounded by spend, and by C_CAP -- not by a ticket."""

    def setUp(self) -> None:
        self.p = B.Params()

    def test_a_client_costs_one_ticket_of_fees(self) -> None:
        p = self.p
        n = 10
        fees = n * p.ticket_fee_per_day
        self.assertEqual(B.clients_for_spend(fees, p), n)
        self.assertEqual(B.clients_for_spend(fees * 0.99, p), n - 1)

    def test_client_count_never_exceeds_the_cap(self) -> None:
        self.assertEqual(B.clients_for_spend(1e9, self.p), self.p.client_cap)

    def test_a_monthly_ticket_carries_more_keys_for_the_same_fee(self) -> None:
        from dataclasses import replace
        week = replace(self.p, ticket_period_days=7.0)
        month = replace(self.p, ticket_period_days=30.0)
        self.assertGreater(B.clients_for_spend(0.5, month),
                           B.clients_for_spend(0.5, week))

    def test_breadth_alone_is_the_cheapest_route_to_the_cap(self) -> None:
        rows = {r["attack"]: r for r in B.budget("bootstrap", self.p)}
        cheapest = min((r["cost_per_day"] for r in rows.values()
                        if r["cost_per_day"] is not None))
        self.assertEqual(rows["sybil clients (clients metric)"]["cost_per_day"],
                         cheapest)

    def test_a_mature_market_cannot_be_taken_with_keys_alone(self) -> None:
        row = B.breadth("mature", self.p)
        self.assertIsNone(row["cost_per_day"])


class TestRetentionIsTheCompositesLeaver(unittest.TestCase):
    """Claim: the composite prices patience, and patience is buyable."""

    def setUp(self) -> None:
        self.p = B.Params()

    def test_more_retention_means_less_cost_for_the_composite(self) -> None:
        costs = [r["cost_per_day"] for r in
                 B.wash_by_retention("composite", "bootstrap", self.p)]
        self.assertEqual(costs, sorted(costs, reverse=True))

    def test_a_patient_wash_attacker_beats_fee_burn(self) -> None:
        rows = {r["retention"]: r for r in
                B.wash_by_retention("composite", "bootstrap", self.p)}
        fee_only = B.wash("fees", "bootstrap", self.p)["cost_per_day"]
        self.assertLess(rows["R=1 (kept paying 90 days)"]["cost_per_day"], fee_only)

    def test_retention_buys_nothing_under_fee_burn(self) -> None:
        rows = {r["cost_per_day"] for r in
                B.wash_by_retention("fees", "bootstrap", self.p)}
        self.assertEqual(len(rows), 1)


class TestStreamsAndCartels(unittest.TestCase):
    """Claim: a second record for one owner buys nothing; a cartel pays for all."""

    def setUp(self) -> None:
        self.p = B.Params()

    def test_more_records_for_one_owner_buy_no_more_pool(self) -> None:
        shares = {k: B.sybil_streams("bootstrap", self.p, k)["revenue_per_day"]
                  for k in (1, 3, 5)}
        self.assertEqual(set(shares.values()), {shares[1]})

    def test_more_records_only_add_bonds_and_burns(self) -> None:
        one = B.sybil_streams("bootstrap", self.p, 1)
        five = B.sybil_streams("bootstrap", self.p, 5)
        self.assertGreater(five["cost_per_day"], one["cost_per_day"])
        self.assertEqual(five["locked_usd"], 5 * self.p.bond)

    def test_split_owner_is_held_at_the_owner_cap(self) -> None:
        row = B.sybil_streams("bootstrap", self.p, 5)
        self.assertAlmostEqual(row["revenue_per_day"],
                               self.p.owner_cap * self.p.pool)

    def test_the_cartel_pays_the_fee_bill_for_the_share_it_takes(self) -> None:
        f_h = B.honest("bootstrap", self.p)["fees"]
        row = B.cartel("bootstrap", self.p, 2)
        self.assertAlmostEqual(row["cost_per_day"], 0.8 / 0.2 * f_h, places=4)

    def test_a_cartel_is_unprofitable_in_both_environments(self) -> None:
        for env in B.ENVS:
            for members in (2, 3):
                row = B.cartel(env, self.p, members)
                self.assertLess(row["profit_per_day"], 0.0, (env, members))


class TestGriefing(unittest.TestCase):
    """Claim: evict-and-resell is negative-sum because the victim is paid."""

    def setUp(self) -> None:
        self.p = B.Params()

    def test_a_cycle_costs_the_bond_the_tenure_and_the_burn(self) -> None:
        row = B.griefing("bootstrap", self.p)
        tenure = self.p.tenure_bonus_days * self.p.owner_cap * self.p.pool
        self.assertAlmostEqual(row["per_cycle_usd"],
                               self.p.bond + tenure + self.p.burn)

    def test_a_cycle_earns_nothing(self) -> None:
        self.assertEqual(B.griefing("bootstrap", self.p)["revenue_per_day"], 0.0)

    def test_griefing_is_negative_sum_in_both_environments(self) -> None:
        for env in B.ENVS:
            self.assertLess(B.griefing(env, self.p)["profit_per_day"], 0.0)

    def test_the_min_lifetime_bounds_the_cycles(self) -> None:
        row = B.griefing("bootstrap", self.p)
        cycles = row["cycle_days"] and int(row["attack"].split("(")[1].split()[0])
        self.assertEqual(cycles, self.p.horizon_days // row["cycle_days"])
        self.assertLessEqual(cycles, 4)


class TestFlash(unittest.TestCase):
    """Claim: one spike buys one rate-limit step, and it decays first."""

    def setUp(self) -> None:
        self.p = B.Params()

    def test_the_spike_is_clipped_to_one_rate_limit_step(self) -> None:
        row = B.flash("bootstrap", self.p, 100.0)
        self.assertAlmostEqual(row["revenue_per_day"],
                               self.p.rate_max * self.p.pool)

    def test_the_cap_needs_more_cranks_than_the_spike_survives(self) -> None:
        row = B.flash("bootstrap", self.p, 100.0)
        self.assertGreaterEqual(row["cranks_to_cap"], 100)
        self.assertLess(row["share_when_cap_reachable"], self.p.cap)

    def test_the_spike_decays_by_the_time_the_cap_is_reachable(self) -> None:
        row = B.flash("bootstrap", self.p, 100.0)
        self.assertLess(row["share_when_cap_reachable"], row["day0_share"])

    def test_a_flash_is_a_loss_at_any_size(self) -> None:
        for multiple in (10.0, 100.0, 1_000.0):
            row = B.flash("bootstrap", self.p, multiple)
            self.assertLess(row["profit_per_day"], 0.0, multiple)


class TestTheGateDecides(unittest.TestCase):
    """The design's central claim, as a property of the budget."""

    def setUp(self) -> None:
        self.p = B.Params()

    def test_fee_burn_is_profitable_exactly_when_the_gate_is_breached(self) -> None:
        for env in B.ENVS:
            f_h = B.honest(env, self.p)["fees"]
            reached = self.p.pool > f_h / (1 - self.p.cap)
            profit = B.wash("fees", env, self.p)["profit_per_day"]
            self.assertEqual(profit > 0, reached, env)

    def test_bootstrap_pays_and_mature_does_not(self) -> None:
        self.assertGreater(B.wash("fees", "bootstrap", self.p)["profit_per_day"], 0)
        self.assertLess(B.wash("fees", "mature", self.p)["profit_per_day"], 0)

    def test_every_attack_row_carries_a_stop_and_a_cost(self) -> None:
        for env in B.ENVS:
            for row in B.budget(env, self.p):
                self.assertTrue(row["stopped_by"], row["attack"])
                self.assertIsNotNone(row["revenue_per_day"], row["attack"])
                self.assertIn("env", row)


class TestTheGeneratedTableIsCurrent(unittest.TestCase):
    """CI regenerates the table and diffs it; this catches it locally too."""

    def test_the_committed_markdown_matches_the_model(self) -> None:
        before = (OUT / "adversary_budget.md").read_text()
        subprocess.run([sys.executable, "-m", "f02.sim.budget"], check=True,
                       stdout=subprocess.DEVNULL,
                       cwd=pathlib.Path(__file__).resolve().parents[2])
        after = (OUT / "adversary_budget.md").read_text()
        self.assertEqual(before, after)

    def test_the_json_has_one_row_per_attack_per_environment(self) -> None:
        data = json.loads((OUT / "adversary_budget.json").read_text())
        for env in B.ENVS:
            self.assertEqual(len(data["budget"][env]), len(B.budget(env, B.Params())))

    def test_money_format_never_hides_a_missing_number(self) -> None:
        self.assertEqual(B._money(None), "unreachable")
        self.assertEqual(B._money(1.234), "1.2")
        self.assertFalse(math.isnan(float(B._money(0.0))))


if __name__ == "__main__":
    unittest.main()


class TestTheScalesAreTheSameMechanism(unittest.TestCase):
    """The FIP's $100k/day example is this model at a larger reward, not a story."""

    def test_the_bond_is_derived_from_the_cap_it_bounds(self) -> None:
        for env in B.ENVS:
            p = B.env_params(env)
            self.assertAlmostEqual(p.bond, p.bond_days * p.cap * p.pool, places=6)

    def test_the_reference_scale_is_the_fips_example(self) -> None:
        p = B.env_params("reference")
        self.assertEqual(p.pool, 3_000.0)          # 3% of a $100k/day reward
        self.assertEqual(p.bond, 36_000.0)         # the FIP's $36k bond
        self.assertAlmostEqual(B.honest("reference", p)["fees"], 1_000.0)

    def test_only_the_reward_bond_and_market_change_with_the_scale(self) -> None:
        base = B.Params()
        for env in B.ENVS:
            p = B.env_params(env)
            for field in ("fee_rate", "cap", "owner_cap", "slots", "ticket_usd",
                          "ticket_period_days", "client_cap", "rate_max",
                          "timelock_days", "min_lifetime_days"):
                self.assertEqual(getattr(p, field), getattr(base, field), field)


class TestTheGateIsExact(unittest.TestCase):
    """`P_open = F_honest/(1-CAP)` must leave the attacker with only the burn."""

    def test_at_the_gate_max_the_cap_is_worth_exactly_its_cost(self) -> None:
        for env in B.ENVS:
            row = B.gate_row(env, B.env_params(env))
            # the bisection stops at 1e-6 of spend, so equality holds to a
            # ten-thousandth of a dollar of the real thing
            self.assertAlmostEqual(row["cost_per_day"], row["revenue_per_day"],
                                   places=5, msg=env)
            self.assertAlmostEqual(row["profit_per_day"],
                                   -B.Params().burn / B.Params().horizon_days,
                                   places=5, msg=env)

    def test_the_gate_max_is_the_fee_base_divided_by_the_safe_share(self) -> None:
        p = B.Params()
        self.assertAlmostEqual(B.gate_max_pool("bootstrap", p),
                               40.0 / (1 - p.cap), places=9)

    def test_modelled_pools_are_on_the_side_of_the_gate_their_fees_buy(self) -> None:
        for env in B.ENVS:
            p = B.env_params(env)
            breached = p.pool > B.gate_max_pool(env, p)
            profit = B.wash("fees", env, p)["profit_per_day"]
            self.assertEqual(profit > 0, breached, env)
