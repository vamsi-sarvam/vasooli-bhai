"""Root-cause analysis primitives.

Two reusable building blocks the orchestrator can call:
  - `compare_to_baseline`: current period vs comparison period for a metric
    across one or more dimensions, returning sorted contribution to delta.
  - `segment_breakdown`: decompose a single metric across a dimension to
    surface outsized contributors.

These are deliberately backend-agnostic — they take a list of dict rows
(as returned by `QueryResult.rows`) and return structured findings.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Iterable

from copilot.analytics.response_models import RCAFinding


def compare_to_baseline(
    *,
    current: Iterable[dict[str, float]],
    baseline: Iterable[dict[str, float]],
    dimension: str,
    measure: str,
    top_n: int = 5,
) -> RCAFinding:
    """Return the dimensions contributing most to the delta `current - baseline`."""
    cur_map: dict[str, float] = defaultdict(float)
    base_map: dict[str, float] = defaultdict(float)
    for r in current:
        cur_map[str(r.get(dimension))] += float(r.get(measure, 0) or 0)
    for r in baseline:
        base_map[str(r.get(dimension))] += float(r.get(measure, 0) or 0)

    keys = set(cur_map) | set(base_map)
    deltas = sorted(
        (
            (k, cur_map.get(k, 0.0) - base_map.get(k, 0.0))
            for k in keys
        ),
        key=lambda kv: abs(kv[1]),
        reverse=True,
    )[:top_n]

    total_delta = sum(cur_map.values()) - sum(base_map.values())
    drivers = [f"{k}: Δ {v:+.2f}" for k, v in deltas]
    impact = {k: v for k, v in deltas}

    return RCAFinding(
        headline=f"Total Δ in {measure}: {total_delta:+.2f}",
        drivers=drivers,
        quantified_impact=impact,
        confidence=0.7 if abs(total_delta) > 0 else 0.0,
        evidence=[f"top {top_n} {dimension} buckets by |Δ|"],
        next_checks=[
            f"inspect top driver `{deltas[0][0]}` in {dimension}" if deltas else "no data"
        ],
    )


def segment_breakdown(
    *,
    rows: Iterable[dict[str, float]],
    dimension: str,
    measure: str,
    top_n: int = 5,
) -> RCAFinding:
    """Sort by `measure`, surface top N segments by that measure."""
    agg: dict[str, float] = defaultdict(float)
    for r in rows:
        agg[str(r.get(dimension))] += float(r.get(measure, 0) or 0)

    ranked = sorted(agg.items(), key=lambda kv: kv[1], reverse=True)[:top_n]
    drivers = [f"{k}: {v:.2f}" for k, v in ranked]
    return RCAFinding(
        headline=f"Top {top_n} {dimension} by {measure}",
        drivers=drivers,
        quantified_impact=dict(ranked),
        confidence=0.6 if ranked else 0.0,
        evidence=[f"ranked by {measure} desc"],
    )
