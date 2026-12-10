"""Write `f02/results/gate.md`: the cap is not a defence, the gate is.

Run from the repository root: python3 scripts/gate_run.py
Committed; CI fails if a rerun changes it.
"""

from __future__ import annotations

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from f02.indexer import gate  # noqa: E402

HEADER = """# The gate, verified: `P_open <= F_honest`, not `1.67 x F_honest`

FIP §7 derives the gate from one stream holding the 40% cap:

```
CAP x P_open > CAP/(1-CAP) x F   <=>   P_open > F_honest / (1-CAP)
```

At `CAP = 40%` that is `P_open > 1.67 x F_honest`, and §11 reads the cap as
`min(40%, a bound that tracks F_honest)`. This run checks both readings against
the same arithmetic at *every* cap, and against an owner that splits.

"""


def body(fee: float = 1_000.0) -> str:
    caps = (0.01, 0.05, 0.10, 0.20, 0.30, 0.40)
    out = ["## 1. Profit by cap, at five pool ratios", "",
           gate.report(fee), "",
           "## 2. The break-even cap is `1 - F_honest / P_open`, and every cap below it profits",
           "",
           "| P_open / F | break-even cap `1 - F/P` | profit at a 1% cap | profit at the 40% cap |",
           "| --- | --- | --- | --- |"]
    for r in (1.0, 1.2, 1.67, 2.0, 3.0):
        pool = r * fee
        be = 1 - fee / pool
        out.append(f"| {r:.2f}x | {be:.1%} | {gate.profit(0.01, pool, fee):,.0f} "
                   f"| {gate.profit(0.40, pool, fee):,.0f} |")

    out += ["", "## 3. What this does to the two sentences in the FIP", "",
            "**`P_open <= F_honest / (1-CAP)` is the gate for one stream at the cap, and it is",
            "the loosest case, not the binding one.** At `P_open = 1.67 F` a stream at the 40%",
            "cap breaks even, but a stream at a 10% cap earns "
            f"${gate.profit(0.10, 1.67 * fee, fee):,.0f}/day on "
            f"${gate.cost_to_weight(0.10, fee):,.0f} of spend — a 50% return on the attack.",
            "Since an attacker chooses the weight, the gate has to hold at the weight they",
            "choose, which is the smallest one that pays: `P_open <= F_honest`.",
            "",
            "**`min(40%, a bound that tracks F_honest)` runs the wrong way.** The unprofitable",
            "cap is `1 - F/P` *and every smaller cap is profitable*, so a rule that lowers the",
            "cap when the fee base is thin hands the attacker a cheaper attack, not a dearer",
            "one. A cap can bound a record and an owner (which is what the FIP needs it for);",
            "it cannot bound an attacker, and the FIP should stop saying it can.",
            "",
            "**The bootstrap value is already right; the step-up rule is not.** §7 starts",
            "`P_open` at 1% and steps it +0.5%/quarter to a 5% ceiling while the gate passes.",
            f"With `F_honest = ${fee:,.0f}/day` and a $100,000/day reward pool, `P_open <= F`",
            "means `P_open <= 1%` — so the bootstrap is exactly the correct gate, and the",
            "ceiling of 5% is five times the safe envelope. The gate should be evaluated as",
            "`P_open <= F_honest / reward` every quarter, and the ceiling removed or tied to",
            "the measured fee base rather than fixed at 5%.",
            ""]

    out += ["## 4. Splitting: the owner cap does not save the 1.67x gate", "",
            "`OWNER_CAP` caps an owner at 40% of the envelope but not the number of streams,",
            "and the cost of 40% falls from `0.67 F` on one stream to `0.40 F` on many:", "",
            "| streams | spend for 40% | profit at P = 1x F | profit at P = 1.67x F |",
            "| --- | --- | --- | --- |"]
    for k in (1, 2, 3, 5, 10, 50):
        out.append(f"| {k} | ${gate.split_cost(0.40, k, fee):,.0f} "
                   f"| ${gate.split_profit(0.40, k, fee, fee):,.0f} "
                   f"| ${gate.split_profit(0.40, k, 1.67 * fee, fee):,.0f} |")
    out += ["",
            "Splitting cannot make the attack pay at `P = F` (the column stays negative), and",
            "it sharply increases what a 1.67x envelope pays. That is the second reason the",
            "gate has to be `P <= F`, and it costs the FIP nothing to adopt: the number is",
            "the one it already bootstraps with.",
            ""]

    out += ["",
            "## 5. What the composite does depends on the honest population",
            "",
            "The closed form above is the fee-linear metric. Under the composite a full key",
            "swarm (`C_CAP = 40` counted clients, full retention) needs",
            "`(w/(1-w))^2 x F x C_honest / 40` in fees, so whether it is cheaper or dearer than",
            "the linear form turns on how many clients the honest remainder has:",
            "",
            "| honest clients | score factor vs a 40-key swarm | spend at w = 40%, P = 1.67F | vs linear $667 |",
            "| --- | --- | --- | --- |"]
    for c in (12, 25, 40, 64, 100):
        s_w = gate.swarm_profit(0.40, 1.67 * fee, fee, honest_clients=c)
        factor = (c / 40) ** 0.5
        out.append(f"| {c} | {factor:.2f}x | ${s_w['spend_usd_per_day']:,.0f} | "
                   f"{'cheaper' if s_w['composite_is_cheaper'] else 'dearer'} |")
    out += ["",
            "The baseline of §1 is a **fee-linear** metric — the shape the FIP's inequality",
            "assumes. Against the *volume* metric the same attack is dearer because it must burn",
            "fees rather than move volume, and that is the effect `f02/results/optimal.md`",
            "measures. Against a fee-linear baseline the square root makes a sub-cap weight",
            "cheaper: at 25 honest clients the swarm pays **$278 instead of $667** for the cap,",
            "so the profit in §1 is a lower bound, not a ceiling. Neither factor travels across",
            "populations, so the FIP should not quote one as if it did.",
            "What does travel is the gate: whatever the metric does to the *cost*, the attack",
            "pays at `P > F_honest` and fails at `P <= F_honest`, because revenue is `w x P` and",
            "the smallest `w` is the one that profits first.",
            "",
            "## Reproduce",
            "",
            "```",
            "python3 scripts/gate_run.py                # rewrites this file",
            "python3 -m unittest f02.tests.test_gate    # 13 tests",
            "```",
            ""]

    return "\n".join(out)


def main() -> None:
    path = ROOT / "f02" / "results" / "gate.md"
    text = HEADER + body()
    path.write_text(text)
    print("wrote", path, len(text), "chars")


if __name__ == "__main__":
    main()
