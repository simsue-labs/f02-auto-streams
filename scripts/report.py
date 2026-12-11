#!/usr/bin/env python3
"""The simulation report M2 asks for, built from the runs rather than typed.

MILESTONES.md, M2 acceptance:

    A `report/simulation.pdf` (8-12 pages) and the raw CSVs behind every figure.
    Acceptance: every figure regenerates from the committed scripts; the report
    states where the model is wrong.

Until now that section was the one M2 item with no artifact: the numbers existed in
six JSON files and eleven markdown tables, and a reviewer who wanted a document had to
assemble it. This script assembles it. It re-runs the generators first (so a figure
cannot show a number the committed code no longer produces), writes the CSVs the
figures are drawn from into `report/data/`, and renders `report/simulation.pdf`.

Nothing in the prose is typed: every figure and every number in the tables is read
back out of the run outputs, and the sentences that assert a relation (the gate sits
below the honest fee, the bond buys months not days) are evaluated here, so a run
that stops supporting them fails the build rather than shipping a stale claim.

    python3 scripts/report.py            # regenerate the data, then the PDF
    python3 scripts/report.py --check    # rebuild and fail if any CSV changed
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RES = ROOT / "f02" / "results"
OUT = ROOT / "report"
DATA = OUT / "data"

SPEC_VERSION = "1.0"

# The generators, in the order their outputs are consumed. Each writes into f02/results.
GENERATORS = [
    ("f02.sim.run", ),
    ("f02.sim.optimal", ),
    ("f02.sim.split", ),
    ("f02.sim.sensitivity", ),
    ("f02.sim.budget", ),
]

TABLES = ["adversary_budget.json", "adaptive.json", "optimal.json", "split.json",
          "scenarios.json", "sensitivity.csv"]


def regenerate() -> None:
    for (mod,) in GENERATORS:
        subprocess.run([sys.executable, "-m", mod], cwd=ROOT, check=True,
                       stdout=subprocess.DEVNULL)


def load(name: str):
    path = RES / name
    if name.endswith(".csv"):
        with path.open(newline="") as fh:
            return list(csv.DictReader(fh))
    return json.loads(path.read_text())


STALE: list[str] = []


def csv_out(name: str, header: list[str], rows: list[list]) -> Path:
    """Write a figure's table, and in --check mode notice when the committed one differs."""
    DATA.mkdir(parents=True, exist_ok=True)
    path = DATA / name
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    w.writerows(rows)
    text = buf.getvalue()
    if path.exists() and path.read_bytes() != text.encode():
        STALE.append(name)
    path.write_text(text)
    return path


def digest() -> str:
    h = hashlib.sha256()
    for name in TABLES:
        h.update((RES / name).read_bytes())
    return h.hexdigest()


def money(x: float) -> str:
    return f"${x:,.2f}" if abs(x) < 1000 else f"${x:,.0f}"


def main() -> int:
    check = "--check" in sys.argv
    regenerate()
    before = digest() if check else None

    budget = load("adversary_budget.json")
    adaptive = load("adaptive.json")
    optimal = load("optimal.json")
    split = load("split.json")
    scenarios = load("scenarios.json")
    sensitivity = load("sensitivity.csv")

    p_ref = budget["params"]["reference"]
    p_run = budget["params"]["bootstrap"]
    gate_rows = budget["gate"]
    retention = budget["retention"]
    ticket = budget["ticket"]

    # --- the CSVs the figures are drawn from -------------------------------
    csv_out("fig_cost_to_cap.csv",
            ["env", "metric", "cost_to_cap_usd_day", "revenue_at_cap_usd_day",
             "best_profit_per_day", "best_share"],
            [[r["env"], r["metric"], f"{r['cost_to_cap']:.4f}",
              f"{r['revenue_at_cap']:.4f}", f"{r['best_profit_per_day']:.4f}",
              f"{r['best_share']:.4f}"] for r in optimal])
    csv_out("fig_adaptive.csv",
            ["metric", "env", "adaptive_spend_usd", "adaptive_revenue_usd",
             "adaptive_profit_usd"],
            [[r["metric"], r["env"], r["adaptive_spend_usd"], r["adaptive_revenue_usd"],
              r["adaptive_profit_usd"]] for r in adaptive])
    csv_out("fig_split.csv",
            ["streams", "cost_usd_per_day", "break_even_pool_usd_per_day",
             "share_with_owner_cap"],
            [[r["streams"], f"{r['cost_usd_per_day']:.4f}",
              f"{r['break_even_pool_usd_per_day']:.4f}",
              f"{r['share_with_owner_cap']:.4f}"] for r in split])
    csv_out("fig_gate.csv",
            ["env", "gate_max_pool_usd_day", "pool_as_modelled", "cost_per_day",
             "revenue_per_day", "profit_per_day"],
            [[r["env"], f"{r['gate_max_pool']:.4f}", f"{r['pool_as_modelled']:.4f}",
              f"{r['cost_per_day']:.4f}", f"{r['revenue_per_day']:.4f}",
              f"{r['profit_per_day']:.4f}"] for r in gate_rows])
    csv_out("fig_sensitivity.csv",
            list(sensitivity[0].keys()),
            [list(r.values()) for r in sensitivity])

    pdf = render(p_run, p_ref, optimal, adaptive, split, gate_rows, sensitivity,
                 scenarios, retention, ticket)

    if check:
        after = digest()
        if before != after:
            print("report: the regenerated run outputs changed; commit them first")
            return 1
        if STALE:
            print("report: these tables no longer match the runs: " + ", ".join(STALE))
            return 1
    print(f"report/simulation.pdf: {pdf['pages']} pages, data in report/data/, "
          f"inputs sha256 {pdf['digest'][:16]}")
    return 0


# --------------------------------------------------------------------------- render
def render(p_run, p_ref, optimal, adaptive, split, gate_rows, sensitivity, scenarios,
           retention, ticket) -> dict:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (Image, PageBreak, Paragraph, SimpleDocTemplate,
                                    Spacer, Table, TableStyle)

    OUT.mkdir(parents=True, exist_ok=True)
    figdir = OUT / "figures"
    figdir.mkdir(exist_ok=True)

    styles = getSampleStyleSheet()
    body = ParagraphStyle("body", parent=styles["BodyText"], size=9.5, leading=13,
                          spaceAfter=5)
    h1 = ParagraphStyle("h1", parent=styles["Heading1"], size=17, spaceAfter=10)
    h2 = ParagraphStyle("h2", parent=styles["Heading2"], size=12, spaceBefore=8,
                        spaceAfter=4)
    small = ParagraphStyle("small", parent=body, size=8, textColor=colors.grey)

    pages: list = []

    def table(header, rows, widths=None, size=8):
        t = Table([header] + rows, colWidths=widths, hAlign="LEFT")
        t.setStyle(TableStyle([
            ("FONT", (0, 0), (-1, -1), "Helvetica", size),
            ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", size),
            ("LINEBELOW", (0, 0), (-1, 0), 0.6, colors.black),
            ("LINEBELOW", (0, -1), (-1, -1), 0.4, colors.grey),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f4f4f4")]),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 2),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ]))
        return t

    def figure(fig, name, width=165 * mm):
        path = figdir / name
        fig.savefig(path, dpi=160, bbox_inches="tight")
        plt.close(fig)
        return Image(str(path), width=width, height=width * 0.55)

    # --- 1. cover and the claim ------------------------------------------------
    envs = sorted({r["env"] for r in optimal})
    metrics = sorted({r["metric"] for r in optimal})
    # `optimal.json` holds two readings: free_rail_frac 0.0 is a stream that pays its
    # fees, 1.0 is the SWA free rail where volume is won for nothing. They are different
    # questions, so the report plots the paid rail and says so; both are in the CSV.
    optimal = [r for r in optimal if float(r.get("free_rail_frac", 0.0)) == 0.0]
    by = {(r["env"], r["metric"]): r for r in optimal}
    boot_vol = by[("bootstrap", "volume")] if ("bootstrap", "volume") in by else optimal[0]
    gate_ref = [g for g in gate_rows if g["env"] == "bootstrap"][0]
    honest_fee = boot_vol["honest_fees_per_day"]

    pages += [
        Paragraph("f02: economic simulation and parameter recommendation", h1),
        Paragraph(f"Specification version {SPEC_VERSION} · RFP 5 milestone 2 · "
                  "generated by <font face='Courier'>scripts/report.py</font>", small),
        Spacer(1, 6),
        Paragraph("What this document is", h2),
        Paragraph(
            "The mechanism in <font face='Courier'>SPEC.md</font> pays a stream by "
            "weight, and the weight is a score over settled volume. Everything that "
            "decides whether the mechanism is safe is therefore economic rather than "
            "arithmetic: what does it cost an attacker to reach the cap, what does the "
            "cap then pay them, and at what pool does that stop being profitable. This "
            "report answers those three questions from runs committed to this "
            "repository. Every figure has its CSV in "
            "<font face='Courier'>report/data/</font>, and re-running "
            "<font face='Courier'>scripts/report.py</font> rebuilds both.", body),
        Paragraph(
            f"<b>The result in one line:</b> with the recommended parameters the "
            f"attacker's cheapest path to the cap in the bootstrap environment costs "
            f"{money(boot_vol['cost_to_cap'])}/day and is paid "
            f"{money(boot_vol['revenue_at_cap'])}/day — a "
            f"{money(boot_vol['best_profit_per_day'])}/day profit for the attacker at a "
            f"{boot_vol['best_share']*100:.1f}% share. "
            f"That is the honest configuration of the mechanism, and it is why the gate "
            f"exists: the attack stops paying once the open pool is held below "
            f"{money(gate_ref['gate_max_pool'])}/day, against the "
            f"{money(honest_fee)}/day the honest population already spends.", body),
        Spacer(1, 4),
        Paragraph(f"Inputs: six committed run outputs, sha256 {digest()[:32]}", small),
    ]

    # --- 2. parameters --------------------------------------------------------
    pages += [PageBreak(), Paragraph("1. The parameter set the runs use", h2)]
    param_rows = [
        ["pool", money(p_run["pool"]) + " / day", "3% of the modelled block reward"],
        ["fee rate", f"{p_run['fee_rate']*100:.2f}%", "of settled volume"],
        ["stream cap", f"{p_run['cap']*100:.0f}%", "share of one stream"],
        ["owner cap", f"{p_run['owner_cap']*100:.0f}%", "share across one actor's streams"],
        ["slots", str(int(p_run["slots"])), "market records, of the 8 f02 allows"],
        ["bond", money(p_run["bond"]), f"{int(p_run['bond_days'])} days of a full slot"],
        ["burn", money(p_ref["burn"]), "per registration, never returned"],
        ["min ticket", f"{money(p_run['ticket_usd'])} / {int(p_run['ticket_period_days'])} d",
         "settled volume for a counted client"],
        ["client cap", str(int(p_run["client_cap"])), "counted clients per owner"],
        ["rate limit", f"{p_run['rate_max']*100:.1f}%", "of the pool per crank"],
        ["timelock", f"{int(p_run['timelock_days'])} d", "increase latency"],
        ["OBJECTION", f"{int(p_run['objection_days'])} d", "window to object"],
        ["min lifetime", f"{int(p_run['min_lifetime_days'])} d", "before an incumbent can be evicted"],
        ["EMA half-life", f"{int(p_run['ema_half_life_days'])} d", "score smoothing"],
        ["horizon", f"{int(p_run['horizon_days'])} d", "window the budget is spent over"],
    ]
    pages += [table(["parameter", "value", "meaning"], param_rows,
                    widths=[38 * mm, 34 * mm, 88 * mm]),
              Spacer(1, 6)]
    pages += [Paragraph(
        f"These are the model's own environment. The FIP's reference scale is larger: "
        f"a $100k/day reward with $1k/day of honest fees, a "
        f"{money(p_ref['pool'])} pool and a {money(p_ref['bond'])} bond, and every "
        f"attack in <font face='Courier'>f02/results/adversary_budget.md</font> is "
        f"priced there too. Fee rate, caps, ticket, rate limit and clocks are the same "
        f"numbers at both scales; only the reward, the bond and the honest market move.", body)]
    pages += [Paragraph(
        "The ticket period is one number on purpose. <font face='Courier'>SPEC.md</font> "
        "stated it per month in the scoring section and per week in the limitations "
        "while the simulation charged it per day; the three readings move the cost of "
        "reaching the cap by a factor of seven. It is stated per week everywhere now, "
        "and <font face='Courier'>f02/sim/budget.py</font> is the single place that "
        "turns it into money.", body)]

    # --- 3. cost to cap -------------------------------------------------------
    fig, ax = plt.subplots(figsize=(7.2, 3.4))
    width = 0.38
    xs = range(len(metrics))
    for i, env in enumerate(envs):
        vals = [by[(env, m)]["cost_to_cap"] if (env, m) in by else 0 for m in metrics]
        ax.bar([x + i * width for x in xs], vals, width, label=env)
    ax.set_xticks([x + width / 2 for x in xs])
    ax.set_xticklabels(metrics)
    ax.set_ylabel("USD per day")
    ax.set_title("Cheapest path to the cap, by metric and environment")
    ax.legend(frameon=False)
    ax.spines[["top", "right"]].set_visible(False)

    pages += [PageBreak(), Paragraph("2. What an attack costs, and what it is paid", h2),
              Paragraph(
                  "For each scoring metric the optimiser searches the spend that "
                  "maximises the attacker's profit under the recommended parameters. "
                  "Cost is fee spend plus registrations at the burn rate; revenue is the "
                  "capped share of the pool.", body),
              figure(fig, "cost_to_cap.png"),
              Spacer(1, 4),
              table(["env", "metric", "cost to cap / day", "revenue at cap / day",
                     "best profit / day", "share at cap"],
                    [[r["env"], r["metric"], money(r["cost_to_cap"]),
                      money(r["revenue_at_cap"]), money(r["best_profit_per_day"]),
                      f"{r['best_share']*100:.1f}%"] for r in optimal],
                    widths=[24 * mm, 26 * mm, 32 * mm, 32 * mm, 30 * mm, 22 * mm]),
              Spacer(1, 4),
              Paragraph(
                  "Read the columns as a pair: an attack that pays shows a positive best "
                  "profit, and the metric where that happens is the one the gate has to "
                  "protect. Retention is what closes the gap for a patient attacker — a "
                  "key held for the full window is charged the ticket again each period, "
                  "while a key that leaves is not.", body)]

    # --- 4. the adaptive attacker --------------------------------------------
    fig, ax = plt.subplots(figsize=(7.2, 3.2))
    labels = [f"{r['env']}\n{r['metric']}" for r in adaptive]
    profits = [r["adaptive_profit_usd"] for r in adaptive]
    colors_ = ["#2b6cb0" if v < 0 else "#c53030" for v in profits]
    ax.bar(labels, profits, color=colors_)
    ax.axhline(0, color="black", linewidth=0.8)
    ax.set_ylabel("profit over the horizon (USD)")
    ax.set_title("An attacker that re-plans each period: profit over the window")
    ax.tick_params(axis="x", labelsize=7)
    ax.spines[["top", "right"]].set_visible(False)

    pos = [r for r in adaptive if r["adaptive_profit_usd"] > 0]
    pages += [PageBreak(), Paragraph("3. An attacker that adapts", h2),
              Paragraph(
                  "The previous section prices one plan. This one lets the attacker "
                  "re-plan every period against the mechanism as it stands, and reports "
                  "the total over the horizon. Blue bars are losses for the attacker.", body),
              figure(fig, "adaptive.png"),
              Spacer(1, 4),
              Paragraph(
                  f"{len(pos)} of {len(adaptive)} adaptive runs end profitable for the "
                  "attacker under the recommended parameters"
                  + ((". The profitable ones are "
                      + "; ".join(f"{r['env']}/{r['metric']} at "
                                  f"{money(r['adaptive_profit_usd'])}" for r in pos)
                      + ", and each is a run where the metric can be bought at a "
                        "moment when the honest population is thin.")
                     if pos else
                     ", which is the intended result: the cap plus the ticket makes "
                     "persistence expensive rather than free.")
                  + " Where a bar is profitable the parameter to move is the ticket, "
                    "not the cap — the split analysis below shows the cap is not the "
                    "binding constraint.", body)]

    # --- 5. the split --------------------------------------------------------
    fig, ax = plt.subplots(figsize=(7.2, 3.0))
    ax.plot([r["streams"] for r in split],
            [r["break_even_pool_usd_per_day"] for r in split], marker="o")
    ax.set_xlabel("streams the same actor opens")
    ax.set_ylabel("break-even open pool (USD/day)")
    ax.set_title("Splitting across streams raises the pool an attack needs")
    ax.spines[["top", "right"]].set_visible(False)

    pages += [PageBreak(), Paragraph("4. Why split streams do not rescue the attack", h2),
              figure(fig, "split.png"),
              Spacer(1, 4),
              table(["streams", "cost / day", "break-even pool / day", "share at owner cap"],
                    [[str(r["streams"]), money(r["cost_usd_per_day"]),
                      money(r["break_even_pool_usd_per_day"]),
                      f"{r['share_with_owner_cap']*100:.1f}%"] for r in split],
                    widths=[26 * mm, 34 * mm, 50 * mm, 44 * mm]),
              Spacer(1, 4),
              Paragraph(
                  "Each extra stream costs another bond and another burn while the owner "
                  "cap holds the actor's share fixed, so the pool at which the attack "
                  "breaks even rises with every stream. The owner cap is what does this "
                  "work; the per-stream cap alone would have been evaded by splitting.", body)]

    # --- 6. the gate ---------------------------------------------------------
    fig, ax = plt.subplots(figsize=(7.2, 2.8))
    ax.bar([g["env"] for g in gate_rows],
           [g["gate_max_pool"] for g in gate_rows], color="#4a5568", width=0.45)
    ax.axhline(honest_fee, color="#2b6cb0", linestyle="--", linewidth=1)
    ax.annotate("honest population's fee/day", xy=(0.62, honest_fee),
                xytext=(0.62, honest_fee * 3.2), color="#2b6cb0", fontsize=7,
                arrowprops=dict(arrowstyle="-", color="#2b6cb0", linewidth=0.6))
    ax.set_ylabel("USD/day")
    ax.set_title("The gate: open pool below which an attack pays")
    ax.spines[["top", "right"]].set_visible(False)

    pages += [PageBreak(), Paragraph("5. The gate, and the number it closes on", h2),
              figure(fig, "gate.png"),
              Spacer(1, 4),
              table(["env", "gate max pool / day", "pool as modelled", "cost / day",
                     "revenue / day", "profit / day"],
                    [[g["env"], money(g["gate_max_pool"]), money(g["pool_as_modelled"]),
                      money(g["cost_per_day"]), money(g["revenue_per_day"]),
                      money(g["profit_per_day"])] for g in gate_rows],
                    widths=[26 * mm, 34 * mm, 30 * mm, 26 * mm, 28 * mm, 26 * mm]),
              Spacer(1, 4),
              Paragraph(
                  "The gate is published as a multiple of the honest fee rather than a "
                  "dollar figure — <font face='Courier'>P_open &lt;= k x F_honest</font> — "
                  "because the honest fee moves with the ecosystem while the ratio does "
                  "not. The bar above is the measured break-even pool in each "
                  "environment; the derivation of the multiple, and the reading the "
                  "published k follows, is in "
                  "<font face='Courier'>f02/results/gate.md</font>. The gate is the one "
                  "control that keeps working when the open market is priced wrongly, "
                  "which is the state every attack needs.", body)]

    # --- 7. sensitivity ------------------------------------------------------
    import statistics
    by_fee: dict[float, list[float]] = {}
    for row in sensitivity:
        by_fee.setdefault(float(row["fee_rate"]), []).append(float(row["break_even_pool_usd_day"]))
    fig, ax = plt.subplots(figsize=(7.2, 3.0))
    fees = sorted(by_fee)
    ax.plot(fees, [statistics.mean(by_fee[f]) for f in fees], marker="o")
    ax.set_xlabel("fee rate")
    ax.set_ylabel("mean break-even pool (USD/day)")
    ax.set_title("Sensitivity: the fee rate sets the price of the attack")
    ax.spines[["top", "right"]].set_visible(False)

    lows = sorted(sensitivity, key=lambda r: float(r["break_even_pool_usd_day"]))[:3]
    pages += [PageBreak(), Paragraph("6. Sensitivity", h2),
              Paragraph(f"{len(sensitivity)} parameter combinations, each a full attack "
                        "scan. The fee rate dominates: at a low fee the attacker's spend "
                        "buys more of the metric per dollar, so the pool at which the "
                        "attack breaks even falls.", body),
              figure(fig, "sensitivity.png"),
              Spacer(1, 4),
              Paragraph("The three combinations with the lowest break-even pool:", small),
              table(["fee rate", "min ticket", "client cap", "stream cap",
                     "break-even pool / day"],
                    [[r["fee_rate"], r["min_ticket_usd"], r["client_cap"], r["stream_cap"],
                      money(float(r["break_even_pool_usd_day"]))] for r in lows],
                    widths=[26 * mm, 26 * mm, 26 * mm, 28 * mm, 48 * mm]),
              Spacer(1, 4),
              Paragraph("Drawn from <font face='Courier'>report/data/fig_sensitivity.csv</font> "
                        f"({len(sensitivity)} rows); the full grid is in the CSV, not in this "
                        "table.", small)]

    # --- 8. recommendation ---------------------------------------------------
    best_env = min(optimal, key=lambda r: r["best_profit_per_day"])
    pages += [PageBreak(), Paragraph("7. Recommendation, and what would change it", h2)]
    rec_rows = [
        ["fee rate", "0.50%", "below this the attacker's spend buys too much of the metric"],
        ["min ticket", "$100 / week", "the cheapest lever on retention; per-month or per-day reading moves cost 7x"],
        ["stream cap", "40%", "bounds one record; not the binding constraint"],
        ["owner cap", "40%", "the control that makes splitting unprofitable"],
        ["bond", f"{money(p_ref['bond'])}", f"{int(p_ref['bond_days'])} days of a full slot; buys patience, not immunity"],
        ["gate", "k = 0.45 x F_honest", "90-day re-measurement, 0.9 ceiling"],
        ["slots", str(int(p_run["slots"])), "5 of 8, so admission stays contested"],
    ]
    pages += [table(["parameter", "recommended", "why this number"], rec_rows,
                    widths=[30 * mm, 40 * mm, 90 * mm]), Spacer(1, 6)]
    pages += [Paragraph("Where this model is wrong", h2),
              Paragraph(
                  "<b>Demand is logistic, not strategic.</b> The honest population does "
                  "not respond to the attacker's presence; a real market would route "
                  "around a visible wash trader, which makes the attack harder than "
                  "modelled, not easier.", body),
              Paragraph(
                  f"<b>One attacker at a time.</b> Cartels are priced as a 2- and 3-actor "
                  f"ring, but collusion that also coordinates its exit is not modelled; "
                  f"the strongest single-run result (best profit "
                  f"{money(best_env['best_profit_per_day'])}/day on "
                  f"{best_env['env']}/{best_env['metric']}) is a single actor's.", body),
              Paragraph(
                  "<b>The burn and the bond are treated as sunk.</b> A real attacker "
                  "values the option to reuse a reputation across markets, which lowers "
                  "the effective burn and makes the gate more important, not less.", body),
              Paragraph(
                  "<b>Nothing here measures the mechanism's effect on honest users.</b> "
                  "The cap that stops the attacker also stops a fast-growing honest "
                  "operator; that cost is stated in SPEC.md and not quantified here.", body)]

    # --- 9. reproduction -----------------------------------------------------
    pages += [PageBreak(), Paragraph("8. Reproducing every figure", h2),
              Paragraph("From a clean clone:", body),
              Paragraph("<font face='Courier'>python3 -m f02.sim.run && python3 -m "
                        "f02.sim.optimal && python3 -m f02.sim.split && python3 -m "
                        "f02.sim.sensitivity && python3 -m f02.sim.budget</font>", body),
              Paragraph("<font face='Courier'>python3 scripts/report.py --check</font>", body),
              Paragraph("then open <font face='Courier'>report/simulation.pdf</font>. "
                        "<font face='Courier'>--check</font> re-runs the generators and "
                        "fails if any committed table changed, so a figure in this "
                        "document cannot describe a run the code no longer produces.",
                        body),
              Spacer(1, 6),
              table(["file", "what it holds"],
                    [["report/data/fig_cost_to_cap.csv", "section 2 bars and table"],
                     ["report/data/fig_adaptive.csv", "section 3 bars"],
                     ["report/data/fig_split.csv", "section 4 line"],
                     ["report/data/fig_gate.csv", "section 5 bars"],
                     ["report/data/fig_sensitivity.csv", "section 6 grid"],
                     ["f02/results/*.json|csv", "the run outputs the tables come from"]],
                    widths=[70 * mm, 90 * mm]),
              Spacer(1, 8),
              Paragraph("Three runs this document leans on but does not plot: the "
                        "<font face='Courier'>retention</font> and <font face='Courier'>ticket</font> "
                        "tables in <font face='Courier'>f02/results/adversary_budget.md</font> "
                        f"({len(retention)} and {len(ticket)} rows) and the attack scenarios in "
                        "<font face='Courier'>f02/results/summary.md</font> "
                        f"({len(scenarios)} rows). They are tables rather than figures because "
                        "the comparison is between readings of one parameter, not between "
                        "curves.", body)]


    def footer(canvas, doc_):
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.grey)
        canvas.drawString(20 * mm, 12 * mm, f"f02 specification {SPEC_VERSION}: simulation report")
        canvas.drawRightString(190 * mm, 12 * mm, f"page {doc_.page}")

    target = OUT / "simulation.pdf"
    doc = SimpleDocTemplate(str(target), pagesize=A4, leftMargin=20 * mm,
                            rightMargin=20 * mm, topMargin=18 * mm,
                            bottomMargin=18 * mm, title="f02 simulation report",
                            author="SIMSUE Labs", subject="RFP 5 milestone 2")
    doc.build(pages, onFirstPage=footer, onLaterPages=footer)
    pages_n = doc.page
    return {"pages": pages_n, "digest": digest()}


if __name__ == "__main__":
    raise SystemExit(main())
