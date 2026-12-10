"""Real logs, audited: what the contract emitted, checked against what it must imply.

1. the committed fixture decodes with the same decoder the indexer uses (topic0 by
   signature, indexed fields by position, amounts by ABI word);
2. the fee split holds on every settlement, and so does the declared commission rate;
3. `settledUpTo` never rewinds on a rail, and a terminated rail is never settled past its
   `endEpoch`;
4. a log whose numbers do not add up is refused before any table is printed — the audit is
   a check, not a formatting step;
5. the totals the logs imply split exactly (gross = net + commission + network fee).

Run from the repository root: python3 -m unittest discover -s f02/tests -t .
"""

from __future__ import annotations

import copy
import unittest

from f02.indexer import real_logs


class RealLogs(unittest.TestCase):
    def setUp(self):
        self.entries = real_logs.load()

    def test_the_fixture_is_the_contract_emitting(self):
        report = real_logs.audit(self.entries)
        self.assertEqual(report["logs"], 23)
        self.assertEqual(len(report["rails"]), 2)
        self.assertEqual(report["terminated_rails"], 1)
        # two payers, one operator and one payee — the shape the generator creates
        self.assertEqual({r["operator"] for r in report["rails"]},
                         {"0x0fe2a70000000000000000000000000000000004"})
        self.assertEqual({r["payer"] for r in report["rails"]},
                         {"0xa11ce00000000000000000000000000000000001",
                          "0xb0b0000000000000000000000000000000000002"})

    def test_the_totals_split_exactly(self):
        t = real_logs.audit(self.entries)["totals"]
        self.assertAlmostEqual(t["gross"], t["net"] + t["commission"] + t["fee"], places=12)
        self.assertGreater(t["fee"], 0)
        self.assertGreater(t["commission"], 0)

    def test_a_rail_is_never_settled_past_its_end_epoch(self):
        rails = real_logs.fold(self.entries)
        terminated = [r for r in rails.values() if r["end_epoch"] is not None]
        self.assertEqual(len(terminated), 1)
        for settle in terminated[0]["settles"]:
            self.assertLessEqual(settle.settled_up_to, terminated[0]["end_epoch"])

    def test_a_tampered_amount_is_refused(self):
        broken = copy.deepcopy(self.entries)
        for entry in broken:
            event = real_logs.decode_log(entry)
            if event is not None and hasattr(event, "net_payee"):
                # break the split: claim a net larger than gross
                data = entry["data"]
                entry["data"] = data[:64] + ("ff" * 32) + data[128:]
                break
        with self.assertRaises(real_logs.AuditError):
            real_logs.audit(broken)

    def test_a_rewound_settlement_is_refused(self):
        broken = copy.deepcopy(self.entries)
        rails = real_logs.fold(broken)
        rail = [r for r in rails.values() if len(r["settles"]) > 1][0]
        positions = [i for i, e in enumerate(broken)
                     if getattr(real_logs.decode_log(e), "rail_id", None) == rail["rail_id"]
                     and hasattr(real_logs.decode_log(e), "settled_up_to")]
        self.assertEqual(len(positions), 2, "the fixture must settle one rail twice")
        i, j = positions
        broken[i], broken[j] = broken[j], broken[i]     # order reversed: settledUpTo rewinds
        with self.assertRaises(real_logs.AuditError):
            real_logs.audit(broken)

    def test_the_ticket_floor_is_the_first_gate_a_real_rail_meets(self):
        sc = real_logs.scenarios(self.entries)
        self.assertEqual(sum(s["clients"] for s in sc["at_the_floor"]["streams"]), 0)
        self.assertEqual(sum(sc["at_the_floor"]["weights"].values()), 0)
        # with the floor removed the same logs score, and one owner hits the 40% cap
        self.assertEqual(sum(s["clients"] for s in sc["floor_removed"]["streams"]), 2)
        self.assertGreater(sum(sc["floor_removed"]["weights"].values()), 0)
        self.assertAlmostEqual(max(sc["floor_removed"]["owner_shares"].values()), 0.4, places=6)

    def test_the_report_is_generated_from_the_fixture(self):
        text = real_logs.render(real_logs.report())
        self.assertIn("gross 1.060000", text)
        self.assertIn("…000001", text)
        self.assertIn("never settled past", text)
        self.assertIn("at the floor", text)


if __name__ == "__main__":
    unittest.main()
