from __future__ import annotations

import json
import re
import sqlite3
import uuid
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from . import db
from .observatory_acquisition import MINING_REFUSAL_MESSAGE, check_mining_quality
from .pattern_model import lifecycle_for_pattern, observed_validation_for


DEFAULT_PATTERN_VALIDATION_REPORT = Path("reports/pattern_validation.md")
HYPOTHESIS_CONFIDENCE_CAP = 0.35


def stable_id(kind: str, *parts: object) -> str:
    raw = ":".join(str(part).strip() for part in parts)
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"skytree:{kind}:{raw}"))


def run_pattern_validation(
    db_path: str | Path = db.DEFAULT_DB_PATH,
    source_dataset: str = "observatory",
    report_path: str | Path | None = DEFAULT_PATTERN_VALIDATION_REPORT,
    hypothesis_only: bool = False,
) -> dict[str, Any]:
    conn = db.connect(db_path)
    db.init_db(conn)
    validation_run_id = str(uuid.uuid4())
    started_at = db.utc_now()
    quality_gate = check_mining_quality(conn)
    conn.execute(
        """
        INSERT INTO pattern_validation_runs
        (validation_run_id, started_at, status, source_dataset,
         hypothesis_only, quality_gate_json)
        VALUES (?, ?, 'running', ?, ?, ?)
        """,
        (
            validation_run_id,
            started_at,
            source_dataset,
            1 if hypothesis_only else 0,
            json.dumps(quality_gate, sort_keys=True),
        ),
    )
    conn.commit()

    if source_dataset != "observatory" and not hypothesis_only:
        message = "Non-Observatory pattern validation must be run as hypothesis-only."
        finish_validation_run(conn, validation_run_id, "refused", message)
        conn.close()
        return refused_result(validation_run_id, source_dataset, hypothesis_only, quality_gate, message)

    if source_dataset == "observatory" and not quality_gate["passes"]:
        clear_pattern_intelligence(conn, source_dataset)
        message = MINING_REFUSAL_MESSAGE
        finish_validation_run(conn, validation_run_id, "refused", message)
        conn.close()
        return refused_result(validation_run_id, source_dataset, hypothesis_only, quality_gate, message)

    pattern_rows = load_pattern_rows(conn, source_dataset)
    if not pattern_rows:
        clear_pattern_intelligence(conn, source_dataset)
        message = "No pattern rows are available for validation."
        finish_validation_run(conn, validation_run_id, "no_patterns", message)
        conn.close()
        return {
            "validation_run_id": validation_run_id,
            "status": "no_patterns",
            "message": message,
            "source_dataset": source_dataset,
            "hypothesis_only": hypothesis_only,
            "catalog_patterns": 0,
            "relationships": 0,
            "experiments": 0,
            "report_path": str(report_path) if report_path else None,
        }

    clear_pattern_intelligence(conn, source_dataset)
    catalog_count = build_pattern_catalog(
        conn,
        validation_run_id,
        pattern_rows,
        source_dataset,
        hypothesis_only,
    )
    relationship_count = build_pattern_relationships(
        conn,
        validation_run_id,
        source_dataset,
        hypothesis_only,
    )
    attach_relationship_summaries(conn, source_dataset)
    experiment_count = build_pattern_experiments(conn, validation_run_id, source_dataset)
    report_written = None
    if report_path:
        report_written = write_pattern_validation_report(
            conn,
            Path(report_path),
            validation_run_id,
            source_dataset,
            hypothesis_only,
        )
    status = "hypothesis_only" if hypothesis_only else "completed"
    message = (
        "Pattern hypotheses generated from non-admitted legacy data; do not treat as validated conclusions."
        if hypothesis_only
        else "Pattern validation completed from admitted Observatory members."
    )
    conn.execute(
        """
        UPDATE pattern_validation_runs
        SET completed_at = ?, status = ?, input_patterns = ?,
            catalog_patterns = ?, relationships = ?, experiments = ?,
            report_path = ?, message = ?
        WHERE validation_run_id = ?
        """,
        (
            db.utc_now(),
            status,
            sum(len(rows) for rows in pattern_rows.values()),
            catalog_count,
            relationship_count,
            experiment_count,
            str(report_written) if report_written else None,
            message,
            validation_run_id,
        ),
    )
    conn.commit()
    result = {
        "validation_run_id": validation_run_id,
        "status": status,
        "message": message,
        "source_dataset": source_dataset,
        "hypothesis_only": hypothesis_only,
        "catalog_patterns": catalog_count,
        "relationships": relationship_count,
        "experiments": experiment_count,
        "report_path": str(report_written) if report_written else None,
    }
    conn.close()
    return result


def refused_result(
    validation_run_id: str,
    source_dataset: str,
    hypothesis_only: bool,
    quality_gate: dict[str, Any],
    message: str,
) -> dict[str, Any]:
    return {
        "validation_run_id": validation_run_id,
        "status": "refused",
        "message": message,
        "source_dataset": source_dataset,
        "hypothesis_only": hypothesis_only,
        "quality_gate": quality_gate,
        "catalog_patterns": 0,
        "relationships": 0,
        "experiments": 0,
    }


def finish_validation_run(
    conn: sqlite3.Connection,
    validation_run_id: str,
    status: str,
    message: str,
) -> None:
    conn.execute(
        """
        UPDATE pattern_validation_runs
        SET completed_at = ?, status = ?, message = ?
        WHERE validation_run_id = ?
        """,
        (db.utc_now(), status, message, validation_run_id),
    )
    conn.commit()


def clear_pattern_intelligence(conn: sqlite3.Connection, source_dataset: str) -> None:
    conn.execute("DELETE FROM pattern_experiments WHERE source_dataset = ?", (source_dataset,))
    conn.execute("DELETE FROM pattern_relationships WHERE source_dataset = ?", (source_dataset,))
    conn.execute("DELETE FROM pattern_catalog WHERE source_dataset = ?", (source_dataset,))
    conn.commit()


def load_pattern_rows(
    conn: sqlite3.Connection,
    source_dataset: str,
) -> dict[str, list[sqlite3.Row]]:
    grouped: dict[str, list[sqlite3.Row]] = defaultdict(list)
    for row in conn.execute(
        """
        SELECT *
        FROM patterns
        WHERE source_dataset = ?
        ORDER BY feature_key, CASE WHEN industry = 'ALL' THEN 0 ELSE 1 END, industry
        """,
        (source_dataset,),
    ).fetchall():
        grouped[row["feature_key"]].append(row)
    return grouped


def build_pattern_catalog(
    conn: sqlite3.Connection,
    validation_run_id: str,
    pattern_rows: dict[str, list[sqlite3.Row]],
    source_dataset: str,
    hypothesis_only: bool,
) -> int:
    now = db.utc_now()
    inserted = 0
    for feature_key, rows_for_feature in sorted(pattern_rows.items()):
        all_row = next((row for row in rows_for_feature if row["industry"] == "ALL"), None)
        representative = all_row or max(rows_for_feature, key=lambda row: row["sample_size"])
        confidence = float(representative["confidence"])
        if hypothesis_only:
            confidence = min(confidence, HYPOTHESIS_CONFIDENCE_CAP)
        category = pattern_category(feature_key)
        industry_stats = industry_stats_for(rows_for_feature, hypothesis_only)
        industries = [
            row["industry"]
            for row in industry_stats
            if row["industry"] != "ALL" and row["prevalence"] >= 0.5
        ]
        trend_row = trend_for(conn, feature_key, source_dataset)
        stability = stability_label(trend_row)
        emergence_score = emergence_from_trend(trend_row)
        examples = safe_json_list(representative["evidence_sample_json"])
        pattern_uid = stable_id("pattern", source_dataset, feature_key)
        frequency_class = frequency_classification(float(representative["prevalence"]))
        supporting_observations = int(representative["supporting_observations"] or 0)
        observed_validation = observed_validation_for(int(representative["frequency"]))
        correlation_validation = correlation_validation_for(conn, feature_key, source_dataset)
        experimental_validation = "not_tested"
        google_documentation_validation = "not_assessed"
        lifecycle_state, lifecycle_evidence = lifecycle_for_pattern(
            frequency=int(representative["frequency"]),
            sample_size=int(representative["sample_size"]),
            prevalence=float(representative["prevalence"]),
            confidence=confidence,
            stability=stability,
            source_dataset=source_dataset,
            correlation_validation=correlation_validation,
            experimental_validation=experimental_validation,
            google_documentation_validation=google_documentation_validation,
        )
        conn.execute(
            """
            INSERT INTO pattern_catalog
            (pattern_uid, validation_run_id, feature_key, name, description,
             category, observable_definition, observable_evidence,
             detection_algorithm, validation_status, lifecycle_state,
             lifecycle_evidence_json, observed_validation, correlation_validation,
             experimental_validation, google_documentation_validation,
             frequency_class, stability, trend, prevalence, frequency,
             sample_size, confidence, emergence_score, supporting_observations,
             supporting_evidence_json, supporting_websites_json, industries_json,
             industry_stats_json, supporting_examples_json, first_observed_at,
             last_observed_at, source_dataset, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                pattern_uid,
                validation_run_id,
                feature_key,
                pattern_name(feature_key),
                pattern_description(feature_key, category),
                category,
                observable_definition(feature_key),
                observable_evidence(feature_key),
                detection_algorithm(feature_key),
                "hypothesis_only" if hypothesis_only else "validated_observatory",
                lifecycle_state,
                json.dumps(lifecycle_evidence, sort_keys=True),
                observed_validation,
                correlation_validation,
                experimental_validation,
                google_documentation_validation,
                frequency_class,
                stability,
                representative["trend"],
                float(representative["prevalence"]),
                int(representative["frequency"]),
                int(representative["sample_size"]),
                confidence,
                emergence_score,
                supporting_observations,
                json.dumps(examples, sort_keys=True),
                json.dumps(supporting_websites(examples), sort_keys=True),
                json.dumps(industries, sort_keys=True),
                json.dumps(industry_stats, sort_keys=True),
                json.dumps(examples, sort_keys=True),
                representative["first_seen_at"],
                representative["last_seen_at"],
                source_dataset,
                now,
            ),
        )
        inserted += 1
    conn.commit()
    return inserted


def industry_stats_for(rows_for_feature: list[sqlite3.Row], hypothesis_only: bool) -> list[dict[str, Any]]:
    stats = []
    for row in rows_for_feature:
        confidence = float(row["confidence"])
        if hypothesis_only:
            confidence = min(confidence, HYPOTHESIS_CONFIDENCE_CAP)
        stats.append(
            {
                "industry": row["industry"],
                "prevalence": round(float(row["prevalence"]), 4),
                "frequency": int(row["frequency"]),
                "sample_size": int(row["sample_size"]),
                "confidence": round(confidence, 3),
            }
        )
    return stats


def trend_for(conn: sqlite3.Connection, feature_key: str, source_dataset: str) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT *
        FROM signal_trends
        WHERE feature_key = ?
          AND industry = 'ALL'
          AND source_dataset = ?
        ORDER BY updated_at DESC
        LIMIT 1
        """,
        (feature_key, source_dataset),
    ).fetchone()


def correlation_validation_for(
    conn: sqlite3.Connection,
    feature_key: str,
    source_dataset: str,
) -> str:
    cooccurrence = conn.execute(
        """
        SELECT 1
        FROM pattern_cooccurrences
        WHERE source_dataset = ?
          AND (feature_a = ? OR feature_b = ?)
          AND confidence >= 0.5
        LIMIT 1
        """,
        (source_dataset, feature_key, feature_key),
    ).fetchone()
    if cooccurrence:
        return "correlated"
    industry_signal = conn.execute(
        """
        SELECT 1
        FROM industry_baselines
        WHERE source_dataset = ?
          AND feature_key = ?
          AND significance IN ('industry_specific', 'overrepresented', 'underrepresented')
          AND confidence >= 0.5
        LIMIT 1
        """,
        (source_dataset, feature_key),
    ).fetchone()
    return "correlated" if industry_signal else "not_assessed"


def supporting_websites(examples: list[Any]) -> list[dict[str, Any]]:
    websites: dict[str, dict[str, Any]] = {}
    for example in examples:
        if not isinstance(example, dict):
            continue
        domain = str(example.get("domain") or "").strip()
        if not domain:
            continue
        websites.setdefault(
            domain,
            {
                "domain": domain,
                "industry": example.get("industry", ""),
                "source_url": example.get("source_url", ""),
            },
        )
    return list(websites.values())


def build_pattern_relationships(
    conn: sqlite3.Connection,
    validation_run_id: str,
    source_dataset: str,
    hypothesis_only: bool,
) -> int:
    pattern_uids = {
        row["feature_key"]: row["pattern_uid"]
        for row in conn.execute(
            "SELECT feature_key, pattern_uid FROM pattern_catalog WHERE source_dataset = ?",
            (source_dataset,),
        ).fetchall()
    }
    count = 0
    for row in conn.execute(
        """
        SELECT *
        FROM pattern_cooccurrences
        WHERE source_dataset = ?
        ORDER BY confidence DESC, lift DESC, support DESC
        """,
        (source_dataset,),
    ).fetchall():
        feature_a = row["feature_a"]
        feature_b = row["feature_b"]
        if feature_a not in pattern_uids or feature_b not in pattern_uids:
            continue
        count += insert_relationship(
            conn,
            validation_run_id,
            source_dataset,
            hypothesis_only,
            pattern_uids,
            row,
            feature_a,
            feature_b,
            "co_occurs_with",
            cooccurrence_interpretation(row),
            float(row["confidence"]),
        )
        if float(row["confidence_a_to_b"]) >= 0.75 and float(row["lift"]) >= 1.2:
            count += insert_relationship(
                conn,
                validation_run_id,
                source_dataset,
                hypothesis_only,
                pattern_uids,
                row,
                feature_a,
                feature_b,
                "supports",
                f"{pattern_name(feature_a)} is frequently present when {pattern_name(feature_b)} is present.",
                min(float(row["confidence_a_to_b"]), float(row["confidence"])),
            )
        if float(row["confidence_b_to_a"]) >= 0.75 and float(row["lift"]) >= 1.2:
            count += insert_relationship(
                conn,
                validation_run_id,
                source_dataset,
                hypothesis_only,
                pattern_uids,
                row,
                feature_b,
                feature_a,
                "supports",
                f"{pattern_name(feature_b)} is frequently present when {pattern_name(feature_a)} is present.",
                min(float(row["confidence_b_to_a"]), float(row["confidence"])),
            )
        if float(row["lift"]) >= 1.5 and float(row["phi"]) >= 0.1:
            count += insert_relationship(
                conn,
                validation_run_id,
                source_dataset,
                hypothesis_only,
                pattern_uids,
                row,
                feature_a,
                feature_b,
                "strengthens",
                "These patterns appear together more often than expected in the observed corpus.",
                min(0.85, float(row["confidence"])),
            )
        if float(row["confidence_a_to_b"]) >= 0.9:
            count += insert_relationship(
                conn,
                validation_run_id,
                source_dataset,
                hypothesis_only,
                pattern_uids,
                row,
                feature_a,
                feature_b,
                "requires",
                f"When {pattern_name(feature_a)} appears, {pattern_name(feature_b)} usually appears too.",
                float(row["confidence_a_to_b"]),
            )
        if float(row["confidence_b_to_a"]) >= 0.9:
            count += insert_relationship(
                conn,
                validation_run_id,
                source_dataset,
                hypothesis_only,
                pattern_uids,
                row,
                feature_b,
                feature_a,
                "requires",
                f"When {pattern_name(feature_b)} appears, {pattern_name(feature_a)} usually appears too.",
                float(row["confidence_b_to_a"]),
            )
        if float(row["lift"]) <= 0.6 and float(row["phi"]) <= -0.1:
            count += insert_relationship(
                conn,
                validation_run_id,
                source_dataset,
                hypothesis_only,
                pattern_uids,
                row,
                feature_a,
                feature_b,
                "conflicts_with",
                "These patterns appear together less often than expected in the observed corpus.",
                min(0.7, float(row["confidence"])),
            )
        count += insert_temporal_relationship(
            conn,
            validation_run_id,
            source_dataset,
            hypothesis_only,
            pattern_uids,
            row,
        )
    conn.commit()
    return count


def insert_relationship(
    conn: sqlite3.Connection,
    validation_run_id: str,
    source_dataset: str,
    hypothesis_only: bool,
    pattern_uids: dict[str, str],
    row: sqlite3.Row,
    source_feature: str,
    target_feature: str,
    relationship_type: str,
    interpretation: str,
    confidence: float,
) -> int:
    confidence = min(confidence, HYPOTHESIS_CONFIDENCE_CAP) if hypothesis_only else confidence
    relationship_uid = stable_id(
        "pattern-relationship",
        source_dataset,
        relationship_type,
        row["industry"],
        source_feature,
        target_feature,
    )
    conn.execute(
        """
        INSERT INTO pattern_relationships
        (relationship_uid, validation_run_id, source_pattern_uid,
         target_pattern_uid, source_feature_key, target_feature_key,
         relationship_type, industry, support, sample_size, prevalence,
         lift, phi, p_value, confidence, evidence_json, interpretation,
         source_dataset, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(source_feature_key, target_feature_key, relationship_type, industry, source_dataset)
        DO UPDATE SET validation_run_id = excluded.validation_run_id,
                      source_pattern_uid = excluded.source_pattern_uid,
                      target_pattern_uid = excluded.target_pattern_uid,
                      support = excluded.support,
                      sample_size = excluded.sample_size,
                      prevalence = excluded.prevalence,
                      lift = excluded.lift,
                      phi = excluded.phi,
                      p_value = excluded.p_value,
                      confidence = excluded.confidence,
                      evidence_json = excluded.evidence_json,
                      interpretation = excluded.interpretation,
                      updated_at = excluded.updated_at
        """,
        (
            relationship_uid,
            validation_run_id,
            pattern_uids[source_feature],
            pattern_uids[target_feature],
            source_feature,
            target_feature,
            relationship_type,
            row["industry"],
            int(row["support"]),
            int(row["sample_size"]),
            float(row["support_prevalence"]),
            float(row["lift"]),
            float(row["phi"]),
            float(row["p_value"]),
            round(confidence, 3),
            row["example_observations_json"],
            interpretation,
            source_dataset,
            db.utc_now(),
        ),
    )
    return 1


def insert_temporal_relationship(
    conn: sqlite3.Connection,
    validation_run_id: str,
    source_dataset: str,
    hypothesis_only: bool,
    pattern_uids: dict[str, str],
    row: sqlite3.Row,
) -> int:
    first_a = row["first_observed_at"]
    first_b = row["first_observed_at"]
    feature_a = row["feature_a"]
    feature_b = row["feature_b"]
    source_first = first_seen_for_feature(conn, feature_a, row["industry"], source_dataset)
    target_first = first_seen_for_feature(conn, feature_b, row["industry"], source_dataset)
    if not source_first or not target_first or source_first == target_first:
        return 0
    if source_first < target_first:
        source_feature, target_feature = feature_a, feature_b
    else:
        source_feature, target_feature = feature_b, feature_a
    confidence = min(0.45, float(row["confidence"]))
    if hypothesis_only:
        confidence = min(confidence, HYPOTHESIS_CONFIDENCE_CAP)
    return insert_relationship(
        conn,
        validation_run_id,
        source_dataset,
        hypothesis_only,
        pattern_uids,
        row,
        source_feature,
        target_feature,
        "precedes",
        "The source pattern was first observed before the target pattern; this is temporal evidence only, not causation.",
        confidence,
    ) + insert_relationship(
        conn,
        validation_run_id,
        source_dataset,
        hypothesis_only,
        pattern_uids,
        row,
        target_feature,
        source_feature,
        "follows",
        "The source pattern was first observed after the target pattern; this is temporal evidence only, not causation.",
        confidence,
    )


def first_seen_for_feature(
    conn: sqlite3.Connection,
    feature_key: str,
    industry: str,
    source_dataset: str,
) -> str | None:
    row = conn.execute(
        """
        SELECT first_seen_at
        FROM patterns
        WHERE feature_key = ?
          AND industry = ?
          AND source_dataset = ?
        """,
        (feature_key, industry, source_dataset),
    ).fetchone()
    if row and row["first_seen_at"]:
        return str(row["first_seen_at"])
    row = conn.execute(
        """
        SELECT first_seen_at
        FROM patterns
        WHERE feature_key = ?
          AND industry = 'ALL'
          AND source_dataset = ?
        """,
        (feature_key, source_dataset),
    ).fetchone()
    return str(row["first_seen_at"]) if row and row["first_seen_at"] else None


def attach_relationship_summaries(conn: sqlite3.Connection, source_dataset: str) -> None:
    for row in conn.execute(
        "SELECT pattern_uid, feature_key FROM pattern_catalog WHERE source_dataset = ?",
        (source_dataset,),
    ).fetchall():
        feature_key = row["feature_key"]
        relationships = conn.execute(
            """
            SELECT relationship_type, target_feature_key, industry, support,
                   sample_size, prevalence, lift, phi, confidence, interpretation
            FROM pattern_relationships
            WHERE source_feature_key = ?
              AND source_dataset = ?
            ORDER BY confidence DESC, support DESC
            LIMIT 25
            """,
            (feature_key, source_dataset),
        ).fetchall()
        cooccurrences = [dict(rel) for rel in relationships if rel["relationship_type"] == "co_occurs_with"]
        dependencies = [dict(rel) for rel in relationships if rel["relationship_type"] == "requires"]
        conflicts = [dict(rel) for rel in relationships if rel["relationship_type"] == "conflicts_with"]
        relationship_rows = [dict(rel) for rel in relationships]
        conn.execute(
            """
            UPDATE pattern_catalog
            SET relationships_json = ?, cooccurrences_json = ?, dependencies_json = ?, conflicts_json = ?,
                updated_at = ?
            WHERE pattern_uid = ?
            """,
            (
                json.dumps(relationship_rows[:25], sort_keys=True),
                json.dumps(cooccurrences[:10], sort_keys=True),
                json.dumps(dependencies[:10], sort_keys=True),
                json.dumps(conflicts[:10], sort_keys=True),
                db.utc_now(),
                row["pattern_uid"],
            ),
        )
    conn.commit()


def build_pattern_experiments(
    conn: sqlite3.Connection,
    validation_run_id: str,
    source_dataset: str,
) -> int:
    count = 0
    for row in conn.execute(
        """
        SELECT pattern_uid, feature_key, name, category, validation_status
        FROM pattern_catalog
        WHERE source_dataset = ?
        ORDER BY confidence DESC, prevalence DESC
        """,
        (source_dataset,),
    ).fetchall():
        experiment = experiment_for_pattern(dict(row))
        now = db.utc_now()
        conn.execute(
            """
            INSERT INTO pattern_experiments
            (experiment_uid, validation_run_id, pattern_uid, feature_key,
             hypothesis_question, test_design, required_data_json,
             primary_metrics_json, segmentation_json, risks_json,
             minimum_sample, causation_warning, status, source_dataset,
             created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'proposed', ?, ?, ?)
            ON CONFLICT(feature_key, source_dataset)
            DO UPDATE SET validation_run_id = excluded.validation_run_id,
                          pattern_uid = excluded.pattern_uid,
                          hypothesis_question = excluded.hypothesis_question,
                          test_design = excluded.test_design,
                          required_data_json = excluded.required_data_json,
                          primary_metrics_json = excluded.primary_metrics_json,
                          segmentation_json = excluded.segmentation_json,
                          risks_json = excluded.risks_json,
                          minimum_sample = excluded.minimum_sample,
                          causation_warning = excluded.causation_warning,
                          updated_at = excluded.updated_at
            """,
            (
                stable_id("pattern-experiment", source_dataset, row["feature_key"]),
                validation_run_id,
                row["pattern_uid"],
                row["feature_key"],
                experiment["question"],
                experiment["design"],
                json.dumps(experiment["required_data"], sort_keys=True),
                json.dumps(experiment["primary_metrics"], sort_keys=True),
                json.dumps(experiment["segmentation"], sort_keys=True),
                json.dumps(experiment["risks"], sort_keys=True),
                experiment["minimum_sample"],
                "This experiment can test association and likely impact, but it must not be interpreted as causal without controls.",
                source_dataset,
                now,
                now,
            ),
        )
        count += 1
    conn.commit()
    return count


def experiment_for_pattern(pattern: dict[str, Any]) -> dict[str, Any]:
    category = pattern["category"]
    name = pattern["name"]
    feature_key = pattern["feature_key"]
    required_data = [
        "Pre/post Search Console page-query data",
        "Matched control pages or sites without the pattern",
        "Crawl observations proving treatment pages exhibit the pattern",
        "Change log with implementation date",
        "Exclusion list for brand-only or seasonal query noise",
    ]
    primary_metrics = [
        "Non-branded Google organic clicks",
        "Google organic impressions",
        "Average position by stable query set",
        "Click-through rate",
    ]
    segmentation = [
        "Industry",
        "Website type",
        "Page type",
        "Query intent",
        "Baseline traffic tier",
    ]
    risks = [
        "Regression to the mean",
        "Seasonality",
        "Concurrent content or technical changes",
        "Indexing delays",
        "Brand-demand contamination",
    ]
    minimum_sample = "At least 50 treatment URLs and 50 matched control URLs over 8-12 weeks."
    if category in {"Architecture", "Internal Linking"}:
        design = (
            f"Run a matched-page rollout: add or strengthen {name} on comparable pages, "
            "hold similar pages unchanged, and compare normalized Search Console movement."
        )
    elif category in {"Schema", "Technical SEO"}:
        design = (
            f"Use a stepped technical rollout for {name}; validate implementation with crawls, "
            "then compare eligible pages against matched controls."
        )
    elif category == "Content":
        design = (
            f"Create or revise a controlled set of pages to include {name}; compare against "
            "pages with similar query intent and baseline rankings."
        )
    elif category in {"Trust", "Conversion"}:
        design = (
            f"Apply {name} to matched commercial or YMYL pages and monitor organic visibility "
            "separately from conversion outcomes."
        )
    else:
        design = (
            f"Introduce {name} in a controlled rollout and compare treatment pages with matched controls."
        )
    return {
        "question": f"Would adding or improving {name} ({feature_key}) improve organic search performance for comparable pages?",
        "design": design,
        "required_data": required_data,
        "primary_metrics": primary_metrics,
        "segmentation": segmentation,
        "risks": risks,
        "minimum_sample": minimum_sample,
    }


def explore_patterns(
    db_path: str | Path = db.DEFAULT_DB_PATH,
    source_dataset: str = "observatory",
    industry: str = "",
    website_type: str = "",
    category: str = "",
    min_confidence: float = 0.0,
    stability: str = "",
    frequency_class: str = "",
    emergence: str = "",
    validation_status: str = "",
    limit: int = 50,
) -> list[dict[str, Any]]:
    conn = db.connect(db_path)
    db.init_db(conn)
    clauses = ["source_dataset = ?"]
    params: list[Any] = [source_dataset]
    if category:
        clauses.append("category = ?")
        params.append(category)
    if min_confidence:
        clauses.append("confidence >= ?")
        params.append(float(min_confidence))
    if stability:
        clauses.append("stability = ?")
        params.append(stability)
    if frequency_class:
        clauses.append("frequency_class = ?")
        params.append(frequency_class)
    if validation_status:
        clauses.append("validation_status = ?")
        params.append(validation_status)
    if emergence == "emerging":
        clauses.append("emergence_score > 0")
    if industry:
        clauses.append("(industries_json LIKE ? OR industry_stats_json LIKE ?)")
        params.extend([f"%{industry}%", f"%\"industry\": \"{industry}\"%"])
    if website_type:
        # Website type is reserved for future stratified pattern rows.
        clauses.append("industry_stats_json LIKE ?")
        params.append(f"%{website_type}%")
    where = "WHERE " + " AND ".join(clauses)
    rows = conn.execute(
        f"""
        SELECT pattern_uid, feature_key, name, category, validation_status,
               frequency_class, stability, prevalence, frequency, sample_size,
               confidence, emergence_score, industries_json, first_observed_at,
               last_observed_at
        FROM pattern_catalog
        {where}
        ORDER BY confidence DESC, prevalence DESC, frequency DESC, feature_key
        LIMIT ?
        """,
        params + [limit],
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def write_pattern_validation_report(
    conn: sqlite3.Connection,
    report_path: Path,
    validation_run_id: str,
    source_dataset: str,
    hypothesis_only: bool,
) -> Path:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    run = conn.execute(
        "SELECT * FROM pattern_validation_runs WHERE validation_run_id = ?",
        (validation_run_id,),
    ).fetchone()
    catalog_count = conn.execute(
        "SELECT COUNT(*) AS count FROM pattern_catalog WHERE source_dataset = ?",
        (source_dataset,),
    ).fetchone()["count"]
    rel_counts = [
        dict(row)
        for row in conn.execute(
            """
            SELECT relationship_type, COUNT(*) AS count
            FROM pattern_relationships
            WHERE source_dataset = ?
            GROUP BY relationship_type
            ORDER BY count DESC
            """,
            (source_dataset,),
        ).fetchall()
    ]
    top_universal = top_catalog_rows(conn, source_dataset, "frequency_class = 'nearly_universal'")
    top_industry = top_catalog_rows(conn, source_dataset, "json_array_length(industries_json) > 0")
    top_emerging = top_catalog_rows(conn, source_dataset, "emergence_score > 0")
    top_dependencies = top_relationships(conn, source_dataset, "requires")
    top_conflicts = top_relationships(conn, source_dataset, "conflicts_with")
    lines = [
        "# SEO Skytree Pattern Validation",
        "",
        f"Generated: {db.utc_now()}",
        f"Validation run: `{validation_run_id}`",
        f"Source dataset: `{source_dataset}`",
        f"Mode: `{'hypothesis_only' if hypothesis_only else 'strict_observatory'}`",
        "",
    ]
    if hypothesis_only:
        lines.extend(
            [
                "> These are hypothesis-only pattern objects from non-admitted data. They are for experiment design, not trustworthy conclusions.",
                "",
            ]
        )
    lines.extend(
        [
            "## Summary",
            "",
            f"- Catalog patterns: {catalog_count}",
            f"- Relationships: {sum(row['count'] for row in rel_counts)}",
            f"- Experiments: {conn.execute('SELECT COUNT(*) AS count FROM pattern_experiments WHERE source_dataset = ?', (source_dataset,)).fetchone()['count']}",
            "",
            "## Relationship Counts",
            "",
            markdown_table(rel_counts, ["relationship_type", "count"]),
            "",
            "## Nearly Universal Patterns",
            "",
            markdown_table(top_universal, ["name", "category", "prevalence", "confidence", "stability"]),
            "",
            "## Industry-Specific / Overrepresented Patterns",
            "",
            markdown_table(top_industry, ["name", "category", "prevalence", "confidence", "industries_json"]),
            "",
            "## Emerging / Growing Patterns",
            "",
            markdown_table(top_emerging, ["name", "category", "prevalence", "confidence", "stability", "emergence_score"]),
            "",
            "## Dependency Candidates",
            "",
            markdown_table(top_dependencies, ["source_feature_key", "target_feature_key", "industry", "confidence", "interpretation"]),
            "",
            "## Conflict Candidates",
            "",
            markdown_table(top_conflicts, ["source_feature_key", "target_feature_key", "industry", "confidence", "interpretation"]),
            "",
            "## Experiment Policy",
            "",
            "Every cataloged pattern has a proposed experiment in `pattern_experiments`. These experiments are designed to test whether the pattern is associated with improved search outcomes under controls; they do not claim causation.",
        ]
    )
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report_path


def top_catalog_rows(conn: sqlite3.Connection, source_dataset: str, extra_where: str) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in conn.execute(
            f"""
            SELECT name, category, ROUND(prevalence, 3) AS prevalence,
                   ROUND(confidence, 3) AS confidence, stability,
                   ROUND(emergence_score, 3) AS emergence_score,
                   industries_json
            FROM pattern_catalog
            WHERE source_dataset = ?
              AND {extra_where}
            ORDER BY confidence DESC, prevalence DESC, frequency DESC
            LIMIT 20
            """,
            (source_dataset,),
        ).fetchall()
    ]


def top_relationships(
    conn: sqlite3.Connection,
    source_dataset: str,
    relationship_type: str,
) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in conn.execute(
            """
            SELECT source_feature_key, target_feature_key, industry,
                   ROUND(confidence, 3) AS confidence, interpretation
            FROM pattern_relationships
            WHERE source_dataset = ?
              AND relationship_type = ?
            ORDER BY confidence DESC, support DESC
            LIMIT 20
            """,
            (source_dataset, relationship_type),
        ).fetchall()
    ]


def markdown_table(rows: list[dict[str, Any]], columns: list[str]) -> str:
    if not rows:
        return "- None."
    lines = [
        "| " + " | ".join(columns) + " |",
        "| " + " | ".join("---" for _ in columns) + " |",
    ]
    for row in rows:
        values = [str(row.get(column, "")).replace("|", "\\|")[:240] for column in columns]
        lines.append("| " + " | ".join(values) + " |")
    return "\n".join(lines)


def pattern_category(feature_key: str) -> str:
    key = feature_key.lower()
    if any(term in key for term in ["breadcrumb", "url_depth", "pagination"]):
        return "Architecture"
    if any(term in key for term in ["taxonomy", "page_type"]):
        return "Information Architecture"
    if any(term in key for term in ["internal_link", "navigation", "link_count"]):
        return "Internal Linking"
    if any(term in key for term in ["schema", "jsonld", "structured"]):
        return "Schema"
    if any(term in key for term in ["canonical", "hreflang", "robots", "sitemap", "meta", "open_graph", "twitter", "rendered"]):
        return "Technical SEO"
    if any(term in key for term in ["word_count", "h1", "title", "description", "faq", "blog", "article"]):
        return "Content Structure"
    if any(term in key for term in ["about", "contact", "review", "testimonial", "author", "trust"]):
        return "Trust"
    if any(term in key for term in ["cta", "form", "pricing", "conversion", "commercial"]):
        return "Conversion Architecture"
    if any(term in key for term in ["llms", "entity", "semantic", "answer"]):
        return "AI Readability"
    return "General"


def pattern_name(feature_key: str) -> str:
    text = feature_key
    text = text.replace(">=", " at least ")
    text = text.replace("<=", " at most ")
    text = text.replace(":", " ")
    text = re.sub(r"[_\-]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:1].upper() + text[1:]


def pattern_description(feature_key: str, category: str) -> str:
    return (
        f"Observed {category.lower()} pattern represented by `{feature_key}`. "
        "This describes recurring structure in observed pages or sites; it is not a causal SEO claim."
    )


def observable_definition(feature_key: str) -> str:
    return (
        f"The pattern is observable when Skytree extracts a positive signal for `{feature_key}` "
        "from an admitted Observatory website or page."
    )


def observable_evidence(feature_key: str) -> str:
    return (
        f"Evidence comes from persisted observations where `feature_key = {feature_key}` "
        "and linked evidence/source URLs recorded during extraction."
    )


def detection_algorithm(feature_key: str) -> str:
    return (
        "Run the standard crawler and feature extractors, convert observations through "
        "`signals_from_observation`, then count admitted Observatory websites whose latest "
        f"eligible crawl includes `{feature_key}`."
    )


def frequency_classification(prevalence: float) -> str:
    if prevalence >= 0.95:
        return "nearly_universal"
    if prevalence >= 0.80:
        return "widespread"
    if prevalence >= 0.50:
        return "common"
    if prevalence >= 0.20:
        return "optional"
    return "rare"


def stability_label(trend_row: sqlite3.Row | None) -> str:
    if trend_row is None:
        return "unknown"
    direction = str(trend_row["direction"])
    delta = float(trend_row["delta"])
    latest = float(trend_row["latest_prevalence"])
    if latest < 0.2 and delta >= 0.08:
        return "emerging"
    if direction == "increasing" and delta > 0.03:
        return "growing"
    if direction == "decreasing" and delta < -0.03:
        return "declining"
    return "stable"


def emergence_from_trend(trend_row: sqlite3.Row | None) -> float:
    if trend_row is None:
        return 0.0
    delta = float(trend_row["delta"])
    latest = float(trend_row["latest_prevalence"])
    if delta <= 0:
        return 0.0
    return round(delta * (1 - min(1.0, latest)), 4)


def safe_json_list(value: str | None) -> list[Any]:
    if not value:
        return []
    try:
        parsed = json.loads(value)
        return parsed if isinstance(parsed, list) else []
    except json.JSONDecodeError:
        return []


def cooccurrence_interpretation(row: sqlite3.Row) -> str:
    return (
        f"{row['feature_a']} and {row['feature_b']} co-occur in "
        f"{row['support']} of {row['sample_size']} {row['industry']} observations "
        f"(lift {float(row['lift']):.2f})."
    )
