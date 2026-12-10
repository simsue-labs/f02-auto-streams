# Milestones and deliverables

Request: **10,000 USDC**, 10 weeks, three milestones. Each milestone ships
public, reproducible work in this repository; no production contracts and no
governance vote (out of scope per the RFP).

## M1 — Specification v1 and the invariant model (weeks 1–4, 3,500 USDC)

* `SPEC.md` v1: slot layout, admission/bond/eviction, score, envelope, timelock,
  objection, safety rails, migration, f02/SWA change list, FIP outline.
* `f02/sim/mechanism.py` + `f02/tests/`: the six invariants under randomised
  operation order (≥ 500 seeds in CI), apply-time clamp, exact fixed point.
* `ATTACKS.md` v1 with the wash/Sybil/cartel model.
* Acceptance: CI green on a clean clone; the invariant suite runs in < 60 s; a
  reviewer can break an invariant in a fork and watch a test fail.

## M2 — Economic simulation and metric comparison (weeks 5–7, 3,500 USDC)

* Agent-based simulation with an optimising attacker (wash, Sybil swarm with
  minimum-ticket keys, cartel ring, slot griefer), and an honest population with
  logistic demand growth and churn.
* Comparison of volume, fee burn, client count and the composite, with the
  break-even condition `P_open ≤ F_honest/(1 − CAP)` derived from the runs.
* Sensitivity analysis over fee rate, minimum ticket, client cap, EMA half-life,
  pool size and bond size; a parameter recommendation table with the
  assumptions spelled out.
* A `report/simulation.pdf` (8–12 pages) and the raw CSVs behind every figure.
* Delivered ahead of schedule: the reference indexer that M3 asks for
  (`f02/indexer/`) plus a run of it (`f02/results/attribution.md`), because the
  attribution question turned out to bound M2's ticket parameter.
* Acceptance: every figure regenerates from the committed scripts; the report
  states where the model is wrong.

## M3 — FRC-ready interface, adversarial review, and handover (weeks 8–10, 3,000 USDC)

* The attribution interface as a draft FRC text: `Attributed(...)` event,
  recomputation rules, fee-waiver tagging, and a reference indexer that rebuilds
  weights from Filecoin Pay settlement events on Calibration.
  **Indexer done** (`f02/indexer/`, 30 tests, `f02/results/attribution.md`);
  the FRC text remains.
* A red-team pass with an explicit adversary budget: for each attack in
  `ATTACKS.md`, the cheapest path to the cap under the recommended parameters,
  and the parameter change that would close it.
* Two independent reviews (external reviewer plus an AI reviewer) with the
  responses published in `review/`.
* Handover: a single `FIP-DRAFT.md` a core contributor can turn into a FIP, and
  a 30-minute walkthrough recording.
* Acceptance: the FRC draft describes every field and every refusal; a reader
  who has not seen this repository can implement the SWA write path from it.
