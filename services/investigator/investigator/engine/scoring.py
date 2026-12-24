from __future__ import annotations

import math
from typing import Any

from investigator.models import CheckResult, CheckResultStatus, Hypothesis


def score_hypotheses(
    hypotheses: list[Hypothesis],
    results_by_hypothesis: dict[str, list[CheckResult]],
    scoring_cfg: dict[str, Any],
) -> tuple[list[Hypothesis], dict[str, Any]]:
    cfg = scoring_cfg
    thresholds = cfg.get("thresholds", {})
    unknown_fixed = float(cfg.get("unknown", {}).get("fixed_score", 0.0))

    scored: list[Hypothesis] = []
    per_h: dict[str, dict[str, Any]] = {}

    for h in hypotheses:
        results = results_by_hypothesis.get(h.hypothesis_id, [])
        score, detail = _score_one(h, results, cfg)
        h.score = round(score, 6)
        per_h[h.hypothesis_id] = detail
        scored.append(h)

    # UNKNOWN hypothesis
    unknown = Hypothesis(
        hypothesis_id="H_UNKNOWN",
        component="unknown",
        failure_domain=h.failure_domain if False else _default_other_domain(),
        mechanism="Insufficient evidence to support a specific root cause.",
        causal_chain=[],
        checks=[],
        prior=0.0,
        source="system",
        score=unknown_fixed,
    )
    unknown_detail = {
        "score": unknown_fixed,
        "source_contributions": {},
        "independent_support_sources": 0,
        "independent_refute_sources": 0,
        "notes": ["Fixed-score fallback hypothesis."],
    }
    all_h = scored + [unknown]
    per_h[unknown.hypothesis_id] = unknown_detail

    # softmax confidence (temperature from versioned scoring config)
    temperature = max(0.05, float(cfg.get("softmax_temperature", 1.0)))
    max_score = max(h.score for h in all_h)
    exps = [math.exp((h.score - max_score) / temperature) for h in all_h]
    z = sum(exps) or 1.0
    for h, e in zip(all_h, exps, strict=False):
        h.confidence = round(e / z, 6)

    # cap confidence when <2 independent supporting sources
    min_sources = int(thresholds.get("min_independent_sources_for_confident", 2))
    max_conf_single = float(thresholds.get("max_confidence_when_single_source", 0.5))
    capped_ids: set[str] = set()
    for h in all_h:
        support_sources = per_h.get(h.hypothesis_id, {}).get("independent_support_sources", 0)
        if h.hypothesis_id != "H_UNKNOWN" and support_sources < min_sources:
            if h.confidence > max_conf_single:
                h.confidence = max_conf_single
                capped_ids.add(h.hypothesis_id)

    # Renormalize so confidences sum to 1.0, but never push capped hypotheses above cap.
    if capped_ids:
        capped_sum = sum(h.confidence for h in all_h if h.hypothesis_id in capped_ids)
        uncapped = [h for h in all_h if h.hypothesis_id not in capped_ids]
        uncapped_sum = sum(h.confidence for h in uncapped)
        remaining = max(0.0, 1.0 - capped_sum)
        if uncapped_sum > 0:
            for h in uncapped:
                h.confidence = remaining * (h.confidence / uncapped_sum)
        else:
            # fallback: put remaining mass on UNKNOWN
            for h in uncapped:
                h.confidence = remaining if h.hypothesis_id == "H_UNKNOWN" else 0.0
    else:
        total = sum(h.confidence for h in all_h) or 1.0
        for h in all_h:
            h.confidence = h.confidence / total

    for h in all_h:
        h.confidence = round(h.confidence, 6)

    # Prefer UNKNOWN on exact score ties so we don't claim a diagnosis without evidence advantage.
    ranked = sorted(all_h, key=lambda x: (x.score, -(0 if x.hypothesis_id == "H_UNKNOWN" else 1), x.confidence), reverse=True)
    top = ranked[0]
    unknown_h = next(h for h in ranked if h.hypothesis_id == "H_UNKNOWN")
    margin = round(top.score - unknown_h.score, 6)
    min_score = float(thresholds.get("min_score_for_diagnosis", 0.55))
    min_margin = float(thresholds.get("min_margin_over_unknown", 0.10))
    inconclusive_below = float(thresholds.get("inconclusive_below_confidence", 0.45))

    is_inconclusive = (
        top.hypothesis_id == "H_UNKNOWN"
        or top.score < min_score
        or margin < min_margin
        or top.confidence < inconclusive_below
    )

    explanation = {
        "ranked": [
            {
                "hypothesis_id": h.hypothesis_id,
                "component": h.component,
                "mechanism": h.mechanism,
                "score": h.score,
                "confidence": h.confidence,
            }
            for h in ranked
        ],
        "per_hypothesis": per_h,
        "top_hypothesis_id": top.hypothesis_id,
        "unknown_score": unknown_h.score,
        "margin_over_unknown": margin,
        "inconclusive": is_inconclusive,
        "rules": {
            "softmax_temperature": temperature,
            "min_score_for_diagnosis": min_score,
            "min_margin_over_unknown": min_margin,
            "min_independent_sources_for_confident": min_sources,
            "max_confidence_when_single_source": max_conf_single,
            "inconclusive_below_confidence": inconclusive_below,
        },
    }
    return ranked, explanation


def _score_one(h: Hypothesis, results: list[CheckResult], cfg: dict[str, Any]) -> tuple[float, dict[str, Any]]:
    # Group by source_kind; take strongest support and strongest refute per source.
    by_source: dict[str, list[CheckResult]] = {}
    for r in results:
        if r.status == CheckResultStatus.UNAVAILABLE:
            continue
        by_source.setdefault(r.source_kind, []).append(r)

    source_contributions: dict[str, dict[str, Any]] = {}
    total = float(h.prior)
    support_sources = 0
    refute_sources = 0
    weight_cfg = cfg.get("weights", {})

    def wval(r):
        # config is source of truth; fall back to value carried by check
        return float(weight_cfg.get(r.weight_name, r.weight_value))

    for source, rs in by_source.items():
        supports = [wval(r) for r in rs if r.status == CheckResultStatus.SUPPORTS]
        refutes = [wval(r) for r in rs if r.status == CheckResultStatus.REFUTES]
        best_support = max(supports) if supports else 0.0
        # refutes are negative values; strongest refute is most negative
        best_refute = min(refutes) if refutes else 0.0
        chosen = 0.0
        # include both strongest support and strongest refute if present (they are informative)
        if supports:
            chosen += best_support
            support_sources += 1
        if refutes:
            chosen += best_refute
            refute_sources += 1
        total += chosen
        source_contributions[source] = {
            "best_support": best_support,
            "best_refute": best_refute,
            "net": chosen,
            "evidence_count": len(rs),
        }
    return total, {
        "score": round(total, 6),
        "prior": h.prior,
        "source_contributions": source_contributions,
        "independent_support_sources": support_sources,
        "independent_refute_sources": refute_sources,
    }


def _default_other_domain():
    # local import to avoid circularity in typing edge cases
    from investigator.models import FailureDomain

    return FailureDomain.OTHER
