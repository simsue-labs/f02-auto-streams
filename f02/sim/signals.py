"""Candidate share metrics for the open-stream pool.

Every metric reads the same smoothed flow state and returns an integer score.
The metrics are the four the RFP asks us to compare: volume (todays FPV),
network fees kept by the protocol (a burn, so paying it is a real cost),
distinct paying clients, and the composite the design proposes.

The composite is deliberately multiplicative and sub-linear in fees:

    score = sqrt(fees) * sqrt(min(clients, CLIENT_CAP)) * (1 + retention)

* sqrt(fees) makes the marginal score fall, so one large wash flow buys less
  than proportionally;
* sqrt(clients) rewards breadth but caps it, so splitting a single wash payer
  into keys stops paying at CLIENT_CAP;
* (1 + retention) pays for clients that keep paying past the retention window,
  which is the one thing a wash flow cannot fake without paying for months.
"""

from __future__ import annotations

import math

from .agents import Flow

CLIENT_CAP = 40
SCORE_SCALE = 10**6


def score(metric: str, flow: Flow) -> int:
    if metric == "volume":
        raw = flow.volume
    elif metric == "fees":
        raw = flow.fees
    elif metric == "clients":
        raw = flow.clients
    elif metric == "composite":
        raw = (math.sqrt(max(flow.fees, 0.0))
               * math.sqrt(min(flow.clients, CLIENT_CAP))
               * (1.0 + max(0.0, min(1.0, flow.retention))))
    else:
        raise ValueError(f"unknown metric {metric!r}")
    if math.isinf(raw) or math.isnan(raw) or raw < 0:
        raise ValueError(f"non-finite score for metric {metric!r}: {raw}")
    return int(round(min(raw, 1e12) * SCORE_SCALE))


def all_metrics() -> tuple[str, ...]:
    return ("volume", "fees", "clients", "composite")
