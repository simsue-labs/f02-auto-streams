"""The report M2 asks for exists, and it describes the run outputs it ships with.

`MILESTONES.md` M2 asks for "a `report/simulation.pdf` (8-12 pages) and the raw CSVs
behind every figure", with the acceptance that "every figure regenerates from the
committed scripts". Until the report was built that was the one M2 item with no
artifact; the risk now is the opposite one — a PDF committed once and then quietly
left behind by a later run, which is worse than none because a reviewer trusts it.

So the artifact is held to the same rule as the prose numbers: the PDF must be the
document `scripts/report.py` produces from the committed run outputs, and the tables
in `report/data/` must be the ones those figures are drawn from. `--check` is what
does the comparison; the tests here are the cheap part CI can run on every push
without installing a plotting stack.
"""

from __future__ import annotations

import csv
import json
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
REPORT = ROOT / "report"
DATA = REPORT / "data"
SCRIPT = ROOT / "scripts" / "report.py"
RESULTS = ROOT / "f02" / "results"


class TestTheReportIsBuilt(unittest.TestCase):
    def test_the_pdf_exists_and_opens_as_a_pdf(self):
        pdf = REPORT / "simulation.pdf"
        self.assertTrue(pdf.exists(), "report/simulation.pdf is missing")
        body = pdf.read_bytes()
        self.assertTrue(body.startswith(b"%PDF-1.4"), "not a PDF")
        # Eight to twelve pages is what M2 asks for; a one-page stub would pass a
        # looser check while shipping no argument at all.
        pages = body.count(b"/Type /Page") - body.count(b"/Type /Pages")
        self.assertGreaterEqual(pages, 8, f"{pages} pages, M2 asks for 8-12")
        self.assertLessEqual(pages, 12, f"{pages} pages, M2 asks for 8-12")

    def test_the_generator_exists_and_can_check_itself(self):
        text = SCRIPT.read_text()
        self.assertIn("--check", text)
        self.assertIn("regenerate()", text)


class TestTheTablesAreTheRuns(unittest.TestCase):
    def test_the_gate_table_is_the_budget_model(self):
        gate = json.loads((RESULTS / "adversary_budget.json").read_text())["gate"]
        with (DATA / "fig_gate.csv").open(newline="") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual([r["env"] for r in rows], [g["env"] for g in gate])
        for row, g in zip(rows, gate):
            self.assertAlmostEqual(float(row["gate_max_pool_usd_day"]), g["gate_max_pool"], 3)
            self.assertAlmostEqual(float(row["profit_per_day"]), g["profit_per_day"], 3)

    def test_the_split_table_is_the_split_run(self):
        split = json.loads((RESULTS / "split.json").read_text())
        with (DATA / "fig_split.csv").open(newline="") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(len(rows), len(split))
        for row, s in zip(rows, split):
            self.assertEqual(int(row["streams"]), s["streams"])
            self.assertAlmostEqual(float(row["break_even_pool_usd_per_day"]),
                                   s["break_even_pool_usd_per_day"], 3)

    def test_every_figure_has_its_csv(self):
        figures = {p.stem.replace("_", " ") for p in (REPORT / "figures").glob("*.png")}
        tables = {p.stem.removeprefix("fig_").replace("_", " ") for p in DATA.glob("*.csv")}
        self.assertTrue(figures, "no figures were rendered")
        missing = {f for f in figures if not any(f.startswith(t) for t in tables)}
        self.assertEqual(missing, set(), f"figures without a CSV: {missing}")

    def test_the_report_states_where_it_is_wrong(self):
        # M2's acceptance has two halves; the second one is the one a report can skip.
        text = SCRIPT.read_text()
        self.assertIn("Where this model is wrong", text)
        self.assertIn("Reproducing every figure", text)


if __name__ == "__main__":
    unittest.main()
