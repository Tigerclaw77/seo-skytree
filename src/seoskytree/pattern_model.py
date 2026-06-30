from __future__ import annotations

import json
import sqlite3
from typing import Any


PATTERN_CATEGORIES = {
    "Architecture",
    "Navigation",
    "Internal Linking",
    "Schema",
    "Entity Structure",
    "Information Architecture",
    "Commercial Intent",
    "Content Structure",
    "Programmatic SEO",
    "Trust",
    "AI Readability",
    "Conversion Architecture",
    "Technical SEO",
    "General",
}

PATTERN_LIFECYCLE_STATES = {
    "Observed",
    "Repeated",
    "Candidate",
    "Strong",
    "Established",
    "Deprecated",
    "Rejected",
}

PATTERN_RELATIONSHIP_TYPES = {
    "supports",
    "requires",
    "strengthens",
    "conflicts_with",
    "replaces",
    "precedes",
    "follows",
    "co_occurs_with",
}

OBSERVATION_VALIDATION_STATES = {
    "not_observed",
    "observed",
    "repeated",
}

CORRELATION_VALIDATION_STATES = {
    "not_assessed",
    "correlated",
}

EXPERIMENTAL_VALIDATION_STATES = {
    "not_tested",
    "experiment_proposed",
    "experiment_running",
    "experimentally_validated",
    "experimentally_weakened",
}

GOOGLE_DOCUMENTATION_STATES = {
    "not_assessed",
    "not_documented",
    "google_documented",
}


def pattern_record_from_row(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    data = dict(row)
    return {
        "id": data["pattern_uid"],
        "name": data["name"],
        "description": data["description"],
        "category": data["category"],
        "observable_definition": data.get("observable_definition")
        or data.get("observable_evidence", ""),
        "detection_algorithm": data.get("detection_algorithm", ""),
        "confidence": round_float(data.get("confidence")),
        "lifecycle_state": data.get("lifecycle_state", "Observed"),
        "lifecycle_evidence": load_json(data.get("lifecycle_evidence_json"), []),
        "validation": {
            "observed": data.get("observed_validation", "not_observed"),
            "correlated": data.get("correlation_validation", "not_assessed"),
            "experimentally_validated": data.get(
                "experimental_validation", "not_tested"
            ),
            "google_documented": data.get(
                "google_documentation_validation", "not_assessed"
            ),
        },
        "supporting_observations": int(data.get("supporting_observations") or 0),
        "supporting_evidence": load_json(
            data.get("supporting_evidence_json")
            or data.get("supporting_examples_json"),
            [],
        ),
        "supporting_websites": load_json(data.get("supporting_websites_json"), []),
        "industries": load_json(data.get("industries_json"), []),
        "industry_stats": load_json(data.get("industry_stats_json"), []),
        "frequency": {
            "class": data.get("frequency_class", ""),
            "prevalence": round_float(data.get("prevalence")),
            "count": int(data.get("frequency") or 0),
            "sample_size": int(data.get("sample_size") or 0),
        },
        "stability": data.get("stability", ""),
        "first_observed": data.get("first_observed_at"),
        "last_observed": data.get("last_observed_at"),
        "trend": data.get("trend", ""),
        "relationships": load_json(data.get("relationships_json"), []),
        "source_dataset": data.get("source_dataset", ""),
        "updated_at": data.get("updated_at", ""),
        "feature_key": data.get("feature_key", ""),
    }


def pattern_graph_from_rows(rows: list[sqlite3.Row | dict[str, Any]]) -> dict[str, Any]:
    edges = []
    nodes: dict[str, dict[str, Any]] = {}
    for row in rows:
        data = dict(row)
        source = data["source_pattern_uid"]
        target = data["target_pattern_uid"]
        nodes.setdefault(source, {"id": source})
        nodes.setdefault(target, {"id": target})
        edges.append(
            {
                "id": data["relationship_uid"],
                "source": source,
                "target": target,
                "type": data["relationship_type"],
                "industry": data["industry"],
                "confidence": round_float(data.get("confidence")),
                "support": int(data.get("support") or 0),
                "sample_size": int(data.get("sample_size") or 0),
                "evidence": load_json(data.get("evidence_json"), []),
                "interpretation": data.get("interpretation", ""),
            }
        )
    return {"nodes": list(nodes.values()), "edges": edges}


def lifecycle_for_pattern(
    *,
    frequency: int,
    sample_size: int,
    prevalence: float,
    confidence: float,
    stability: str,
    source_dataset: str,
    correlation_validation: str,
    experimental_validation: str,
    google_documentation_validation: str,
) -> tuple[str, list[str]]:
    evidence = [
        f"Observed on {frequency} of {sample_size} eligible websites.",
        f"Computed prevalence {prevalence:.3f} with confidence {confidence:.3f}.",
        f"Stability label: {stability}.",
    ]
    if frequency <= 0:
        return "Rejected", evidence + ["No current supporting observations."]
    state = "Observed"
    if frequency >= 2:
        state = "Repeated"
    if frequency >= 5 and sample_size >= 10 and confidence >= 0.35:
        state = "Candidate"
    if frequency >= 15 and sample_size >= 30 and confidence >= 0.6:
        state = "Strong"
    if (
        frequency >= 30
        and sample_size >= 50
        and confidence >= 0.75
        and source_dataset == "observatory"
        and stability in {"stable", "growing", "unknown"}
    ):
        state = "Established"
    if stability == "declining" and prevalence < 0.2:
        state = "Deprecated"
        evidence.append("Current prevalence is low and trend is declining.")
    if correlation_validation == "correlated":
        evidence.append("Correlation validation exists independently of observation.")
    if experimental_validation == "experimentally_validated":
        evidence.append("Experimental validation exists independently of observation.")
    if google_documentation_validation == "google_documented":
        evidence.append("Google documentation support exists independently of observation.")
    return state, evidence


def observed_validation_for(frequency: int) -> str:
    if frequency <= 0:
        return "not_observed"
    if frequency == 1:
        return "observed"
    return "repeated"


def load_json(value: Any, default: Any) -> Any:
    if value in (None, ""):
        return default
    if isinstance(value, (list, dict)):
        return value
    try:
        parsed = json.loads(str(value))
    except json.JSONDecodeError:
        return default
    return parsed


def round_float(value: Any, digits: int = 3) -> float:
    try:
        return round(float(value), digits)
    except (TypeError, ValueError):
        return 0.0
