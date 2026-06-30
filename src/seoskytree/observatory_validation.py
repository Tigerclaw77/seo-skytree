from __future__ import annotations

import json
import sqlite3
import uuid
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean
from typing import Any

from . import db
from .site_analysis import analyze_site, format_pct, round_float


DEFAULT_VALIDATION_REPORT = Path("reports/observatory_validation.md")
DEFAULT_SITE_REPORT_DIR = Path("reports/sprint5_site_analyses")
FORTUNE_ENTERPRISE_DOMAINS = {
    "amazon.com",
    "target.com",
    "homedepot.com",
    "chase.com",
    "capitalone.com",
    "fidelity.com",
    "ibm.com",
    "accenture.com",
    "deloitte.com",
    "walmart.com",
    "microsoft.com",
    "apple.com",
    "cvs.com",
    "walgreens.com",
    "fedex.com",
    "ups.com",
}
COHORT_TARGETS = [
    ("fortune_companies", 6, None),
    ("saas", 7, ["saas"]),
    ("healthcare", 7, ["healthcare"]),
    ("ecommerce", 7, ["ecommerce"]),
    ("publishers", 7, ["publishers"]),
    ("government", 6, ["government"]),
    ("directories", 5, ["directories"]),
    ("local_services", 5, ["local_businesses", "home_services"]),
]


def run_observatory_validation(
    db_path: str | Path = db.DEFAULT_DB_PATH,
    limit: int = 50,
    report_path: str | Path = DEFAULT_VALIDATION_REPORT,
    site_report_dir: str | Path = DEFAULT_SITE_REPORT_DIR,
) -> dict[str, Any]:
    db_path = Path(db_path)
    report_path = Path(report_path)
    site_report_dir = Path(site_report_dir)
    conn = db.connect(db_path)
    db.init_db(conn)
    batch_id = str(uuid.uuid4())
    now = db.utc_now()
    conn.execute(
        """
        INSERT INTO observatory_validation_batches
        (batch_id, started_at, updated_at, status, requested_sites)
        VALUES (?, ?, ?, 'running', ?)
        """,
        (batch_id, now, now, limit),
    )
    conn.commit()

    selected_sites = select_validation_sites(conn, limit)
    conn.close()

    completed = 0
    failed = 0
    site_reviews: list[dict[str, Any]] = []
    for site in selected_sites:
        result = analyze_site(
            db_path=db_path,
            domain=site["domain"],
            industry=site["industry"],
            max_pages=1,
            timeout=8,
            use_playwright=False,
            crawl=False,
            report_dir=site_report_dir,
        )
        status = result.get("status", "failed")
        if status == "completed":
            completed += 1
        else:
            failed += 1
        review = review_analysis(result)
        site_review = {
            "batch_id": batch_id,
            "analysis_id": result.get("analysis_id", ""),
            "domain": site["domain"],
            "industry": site["industry"],
            "cohort": site["cohort"],
            "status": status,
            **review,
        }
        site_reviews.append(site_review)
        conn = db.connect(db_path)
        db.init_db(conn)
        persist_site_review(conn, site_review)
        conn.execute(
            """
            UPDATE observatory_validation_batches
            SET analyzed_sites = ?, updated_at = ?
            WHERE batch_id = ?
            """,
            (completed + failed, db.utc_now(), batch_id),
        )
        conn.commit()
        conn.close()

    conn = db.connect(db_path)
    db.init_db(conn)
    analytics = compute_recommendation_analytics(conn, batch_id)
    metrics = validation_metrics(conn, batch_id, analytics)
    report_written = write_validation_report(
        conn,
        batch_id,
        report_path,
        selected_sites,
        site_reviews,
        analytics,
        metrics,
    )
    conn.execute(
        """
        UPDATE observatory_validation_batches
        SET status = 'completed', completed_at = ?, updated_at = ?,
            analyzed_sites = ?, report_path = ?, metrics_json = ?
        WHERE batch_id = ?
        """,
        (
            db.utc_now(),
            db.utc_now(),
            completed + failed,
            str(report_written),
            json.dumps(metrics, sort_keys=True),
            batch_id,
        ),
    )
    conn.commit()
    conn.close()
    return {
        "batch_id": batch_id,
        "requested_sites": limit,
        "selected_sites": len(selected_sites),
        "completed": completed,
        "failed": failed,
        "unique_recommendations": metrics["unique_recommendations"],
        "total_recommendations": metrics["total_recommendations"],
        "avg_confidence": metrics["avg_confidence"],
        "avg_usefulness": metrics["avg_usefulness"],
        "recommendations_to_remove": metrics["recommendations_to_remove"],
        "patterns_requiring_data": metrics["patterns_requiring_data"],
        "report_path": str(report_written),
    }


def select_validation_sites(conn: sqlite3.Connection, limit: int) -> list[dict[str, Any]]:
    candidates = load_analyzable_sites(conn)
    by_domain = {row["domain"]: row for row in candidates}
    selected: list[dict[str, Any]] = []
    selected_domains: set[str] = set()

    def add(row: dict[str, Any], cohort: str) -> None:
        if len(selected) >= limit or row["domain"] in selected_domains:
            return
        selected_domains.add(row["domain"])
        selected.append({**row, "cohort": cohort})

    for cohort, target, industries in COHORT_TARGETS:
        if len(selected) >= limit:
            break
        if cohort == "fortune_companies":
            rows = [
                by_domain[domain]
                for domain in FORTUNE_ENTERPRISE_DOMAINS
                if domain in by_domain
            ]
            rows.sort(key=lambda row: (-row["observation_count"], row["domain"]))
        else:
            rows = [
                row
                for row in candidates
                if row["industry"] in set(industries or [])
                and row["domain"] not in selected_domains
            ]
        for row in rows[:target]:
            add(row, cohort)

    for row in candidates:
        if len(selected) >= limit:
            break
        add(row, "balanced_fill")
    return selected[:limit]


def load_analyzable_sites(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return rows(
        conn.execute(
            """
            SELECT s.site_id, s.domain, s.industry, r.run_id,
                   r.pages_crawled, COUNT(o.observation_id) AS observation_count
            FROM sites s
            JOIN extraction_runs r ON r.site_id = s.site_id
            LEFT JOIN observations o ON o.run_id = r.run_id
            WHERE r.status = 'completed'
              AND r.pages_crawled > 0
              AND r.started_at = (
                  SELECT MAX(r2.started_at)
                  FROM extraction_runs r2
                  WHERE r2.site_id = s.site_id
                    AND r2.status = 'completed'
                    AND r2.pages_crawled > 0
              )
            GROUP BY s.site_id, r.run_id
            ORDER BY s.industry, observation_count DESC, s.domain
            """
        ).fetchall()
    )


def review_analysis(result: dict[str, Any]) -> dict[str, Any]:
    recommendations = result.get("recommendations", [])
    valuable = sorted(
        recommendations,
        key=lambda row: (
            -float(row.get("value_score") or 0),
            float(row.get("generic_risk") or 0),
            row.get("rank") or 999,
        ),
    )[:5]
    surprising_candidates = [
        row
        for row in recommendations
        if float(row.get("generic_risk") or 0) < 0.5
    ]
    surprising = sorted(
        surprising_candidates,
        key=lambda row: (
            -float(row.get("uniqueness_score") or 0),
            -float(row.get("industry_relevance") or 0),
            -float(row.get("confidence") or 0),
        ),
    )[:5]
    noisy = sorted(
        recommendations,
        key=lambda row: (
            -float(row.get("generic_risk") or 0),
            float(row.get("usefulness_score") or 0),
            float(row.get("confidence") or 0),
        ),
    )[:5]
    return {
        "valuable_json": [review_item(row, "valuable") for row in valuable],
        "surprising_json": [review_item(row, "surprising") for row in surprising],
        "noisy_json": [review_item(row, "generic_or_noisy") for row in noisy],
        "usefulness_score": round_float(mean_or_zero(row.get("usefulness_score") for row in recommendations)),
        "uniqueness_score": round_float(mean_or_zero(row.get("uniqueness_score") for row in recommendations)),
        "noise_score": round_float(mean_or_zero(row.get("generic_risk") for row in recommendations)),
    }


def review_item(row: dict[str, Any], label: str) -> dict[str, Any]:
    examples = row.get("evidence_examples_json") or row.get("evidence_examples") or []
    if isinstance(examples, str):
        examples = load_json(examples, [])
    return {
        "label": label,
        "rank": row.get("rank"),
        "missing_pattern": row.get("missing_pattern"),
        "category": row.get("category"),
        "confidence": round_float(row.get("confidence")),
        "prevalence": round_float(row.get("statistical_prevalence")),
        "value_score": round_float(row.get("value_score")),
        "usefulness_score": round_float(row.get("usefulness_score")),
        "uniqueness_score": round_float(row.get("uniqueness_score")),
        "generic_risk": round_float(row.get("generic_risk")),
        "why": review_reason(row, label),
        "evidence_examples": [
            {
                "domain": example.get("domain"),
                "source_url": example.get("source_url"),
                "evidence_text": example.get("evidence_text"),
            }
            for example in examples[:2]
        ],
    }


def review_reason(row: dict[str, Any], label: str) -> str:
    if label == "valuable":
        return (
            "High validation value: combines confidence, impact, evidence strength, "
            "industry relevance, and implementation effort."
        )
    if label == "surprising":
        return "High uniqueness or industry/top-peer relevance compared with generic audit checks."
    return "Likely noisy: high generic-risk score or weak usefulness after evidence weighting."


def persist_site_review(conn: sqlite3.Connection, review: dict[str, Any]) -> None:
    conn.execute(
        """
        INSERT INTO observatory_validation_sites
        (batch_id, analysis_id, domain, industry, cohort, status,
         valuable_json, surprising_json, noisy_json, usefulness_score,
         uniqueness_score, noise_score, reviewed_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            review["batch_id"],
            review["analysis_id"],
            review["domain"],
            review["industry"],
            review["cohort"],
            review["status"],
            json.dumps(review["valuable_json"], sort_keys=True),
            json.dumps(review["surprising_json"], sort_keys=True),
            json.dumps(review["noisy_json"], sort_keys=True),
            review["usefulness_score"],
            review["uniqueness_score"],
            review["noise_score"],
            db.utc_now(),
        ),
    )
    conn.commit()


def compute_recommendation_analytics(
    conn: sqlite3.Connection,
    batch_id: str,
) -> list[dict[str, Any]]:
    recs = rows(
        conn.execute(
            """
            SELECT r.*, a.industry, a.canonical_domain
            FROM site_analysis_recommendations r
            JOIN observatory_validation_sites vs ON vs.analysis_id = r.analysis_id
            JOIN site_analyses a ON a.analysis_id = r.analysis_id
            WHERE vs.batch_id = ?
              AND a.status = 'completed'
            """,
            (batch_id,),
        ).fetchall()
    )
    analysis_count = len(
        {
            row["analysis_id"]
            for row in recs
        }
    )
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in recs:
        grouped[row["missing_pattern"]].append(row)

    analytics: list[dict[str, Any]] = []
    for pattern, rows_for_pattern in grouped.items():
        frequency = len({row["analysis_id"] for row in rows_for_pattern})
        frequency_rate = frequency / analysis_count if analysis_count else 0
        industries = Counter(row["industry"] for row in rows_for_pattern)
        evidence = collect_evidence(rows_for_pattern)
        avg_confidence = mean_or_zero(row["confidence"] for row in rows_for_pattern)
        avg_prevalence = mean_or_zero(row["statistical_prevalence"] for row in rows_for_pattern)
        avg_value = mean_or_zero(row["value_score"] for row in rows_for_pattern)
        avg_usefulness = mean_or_zero(row["usefulness_score"] for row in rows_for_pattern)
        avg_uniqueness = mean_or_zero(row["uniqueness_score"] for row in rows_for_pattern)
        avg_generic = mean_or_zero(row["generic_risk"] for row in rows_for_pattern)
        avg_evidence = mean_or_zero(row["evidence_strength"] for row in rows_for_pattern)
        avg_industry = mean_or_zero(row["industry_relevance"] for row in rows_for_pattern)
        overlap_score = frequency_rate
        repetition_score = max(0.0, min(1.0, (frequency_rate - 0.18) / 0.42))
        classification, reason = classify_recommendation(
            frequency_rate,
            avg_confidence,
            avg_value,
            avg_usefulness,
            avg_uniqueness,
            avg_generic,
            avg_evidence,
            avg_industry,
            frequency,
        )
        analytics.append(
            {
                "batch_id": batch_id,
                "missing_pattern": pattern,
                "category": most_common(row["category"] for row in rows_for_pattern),
                "frequency": frequency,
                "analysis_count": analysis_count,
                "frequency_rate": round_float(frequency_rate),
                "industries": dict(industries),
                "avg_confidence": round_float(avg_confidence),
                "avg_prevalence": round_float(avg_prevalence),
                "avg_value_score": round_float(avg_value),
                "avg_usefulness_score": round_float(avg_usefulness),
                "avg_uniqueness_score": round_float(avg_uniqueness),
                "avg_generic_risk": round_float(avg_generic),
                "avg_evidence_strength": round_float(avg_evidence),
                "avg_industry_relevance": round_float(avg_industry),
                "overlap_score": round_float(overlap_score),
                "repetition_score": round_float(repetition_score),
                "supporting_evidence": evidence,
                "classification": classification,
                "reason": reason,
            }
        )

    conn.execute("DELETE FROM recommendation_analytics WHERE batch_id = ?", (batch_id,))
    now = db.utc_now()
    conn.executemany(
        """
        INSERT INTO recommendation_analytics
        (batch_id, missing_pattern, category, frequency, analysis_count,
         frequency_rate, industries_json, avg_confidence, avg_prevalence,
         avg_value_score, avg_usefulness_score, avg_uniqueness_score,
         avg_generic_risk, avg_evidence_strength, avg_industry_relevance,
         overlap_score, repetition_score, supporting_evidence_json,
         classification, reason, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                row["batch_id"],
                row["missing_pattern"],
                row["category"],
                row["frequency"],
                row["analysis_count"],
                row["frequency_rate"],
                json.dumps(row["industries"], sort_keys=True),
                row["avg_confidence"],
                row["avg_prevalence"],
                row["avg_value_score"],
                row["avg_usefulness_score"],
                row["avg_uniqueness_score"],
                row["avg_generic_risk"],
                row["avg_evidence_strength"],
                row["avg_industry_relevance"],
                row["overlap_score"],
                row["repetition_score"],
                json.dumps(row["supporting_evidence"], sort_keys=True),
                row["classification"],
                row["reason"],
                now,
            )
            for row in analytics
        ],
    )
    conn.commit()
    analytics.sort(
        key=lambda row: (
            row["classification"] != "high_value",
            -row["avg_value_score"],
            row["avg_generic_risk"],
            -row["frequency"],
            row["missing_pattern"],
        )
    )
    return analytics


def classify_recommendation(
    frequency_rate: float,
    confidence: float,
    value: float,
    usefulness: float,
    uniqueness: float,
    generic_risk: float,
    evidence_strength: float,
    industry_relevance: float,
    frequency: int,
) -> tuple[str, str]:
    if generic_risk >= 0.62 and usefulness < 0.58:
        return "remove", "Generic audit-style signal with low usefulness after evidence weighting."
    if frequency_rate >= 0.55 and generic_risk >= 0.58:
        return "remove", "Highly repetitive generic signal across validation reports."
    if frequency_rate >= 0.42 and uniqueness < 0.42 and generic_risk >= 0.45:
        return "remove", "Recommendation is becoming repetitive and not differentiated."
    if confidence < 0.45 or evidence_strength < 0.35 or (frequency <= 2 and industry_relevance < 0.5):
        return "needs_more_data", "Statistical association or supporting evidence is not strong enough yet."
    if value >= 0.62 and usefulness >= 0.55 and generic_risk < 0.55:
        return "high_value", "Strong evidence-weighted value with acceptable generic-risk level."
    return "monitor", "Useful enough to retain, but not yet a top-value recommendation."


def validation_metrics(
    conn: sqlite3.Connection,
    batch_id: str,
    analytics: list[dict[str, Any]],
) -> dict[str, Any]:
    rec_rows = rows(
        conn.execute(
            """
            SELECT r.*
            FROM site_analysis_recommendations r
            JOIN observatory_validation_sites vs ON vs.analysis_id = r.analysis_id
            WHERE vs.batch_id = ?
            """,
            (batch_id,),
        ).fetchall()
    )
    total = len(rec_rows)
    unique = len({row["missing_pattern"] for row in rec_rows})
    return {
        "total_recommendations": total,
        "unique_recommendations": unique,
        "recommendation_frequency": [
            {
                "missing_pattern": row["missing_pattern"],
                "frequency": row["frequency"],
                "frequency_rate": row["frequency_rate"],
            }
            for row in sorted(analytics, key=lambda item: (-item["frequency"], item["missing_pattern"]))[:20]
        ],
        "avg_confidence": round_float(mean_or_zero(row["confidence"] for row in rec_rows)),
        "avg_overlap": round_float(mean_or_zero(row["frequency_rate"] for row in analytics)),
        "avg_uniqueness": round_float(mean_or_zero(row["avg_uniqueness_score"] for row in analytics)),
        "avg_usefulness": round_float(mean_or_zero(row["usefulness_score"] for row in rec_rows)),
        "recommendations_to_remove": sum(1 for row in analytics if row["classification"] == "remove"),
        "patterns_requiring_data": sum(1 for row in analytics if row["classification"] == "needs_more_data"),
        "high_value_recommendations": sum(1 for row in analytics if row["classification"] == "high_value"),
        "repetitive_recommendations": sum(1 for row in analytics if row["repetition_score"] >= 0.6),
    }


def write_validation_report(
    conn: sqlite3.Connection,
    batch_id: str,
    report_path: Path,
    sites: list[dict[str, Any]],
    site_reviews: list[dict[str, Any]],
    analytics: list[dict[str, Any]],
    metrics: dict[str, Any],
) -> Path:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    top_value = [
        row
        for row in sorted(analytics, key=lambda item: (-item["avg_value_score"], item["avg_generic_risk"]))
        if row["classification"] != "remove"
    ]
    remove = [row for row in analytics if row["classification"] == "remove"]
    needs_data = [row for row in analytics if row["classification"] == "needs_more_data"]
    emerging = load_emerging_patterns(conn)
    lines = [
        "# SEO Skytree Observatory Validation",
        "",
        f"Batch ID: `{batch_id}`",
        "",
        "## Summary",
        "",
        f"- Sites analyzed: {len(site_reviews)}",
        f"- Total recommendations reviewed: {metrics['total_recommendations']}",
        f"- Unique recommendations: {metrics['unique_recommendations']}",
        f"- Average recommendation confidence: {metrics['avg_confidence']}",
        f"- Average recommendation usefulness: {metrics['avg_usefulness']}",
        f"- Average recommendation uniqueness: {metrics['avg_uniqueness']}",
        f"- Recommendations to remove: {metrics['recommendations_to_remove']}",
        f"- Patterns requiring more data: {metrics['patterns_requiring_data']}",
        "",
        "## Validation Set",
        "",
    ]
    cohort_counts = Counter(site["cohort"] for site in sites)
    industry_counts = Counter(site["industry"] for site in sites)
    lines.append(f"- Cohorts: {dict(cohort_counts)}")
    lines.append(f"- Industries: {dict(industry_counts)}")
    lines.append("")

    lines.extend(["## Recommendation Frequency", ""])
    for row in metrics["recommendation_frequency"]:
        lines.append(
            f"- `{row['missing_pattern']}`: {row['frequency']} analyses ({format_pct(row['frequency_rate'])})."
        )

    lines.extend(["", "## Top 50 Recommendations By Value", ""])
    append_analytics_table(lines, top_value[:50])

    lines.extend(["", "## Top Emerging Patterns", ""])
    if emerging:
        for row in emerging[:25]:
            lines.append(
                f"- `{row['feature_key']}` ({row['industry']}): {format_pct(row['first_prevalence'])} -> "
                f"{format_pct(row['latest_prevalence'])}, delta {row['delta']:.3f}, confidence {row['confidence']:.3f}."
            )
    else:
        lines.append("- No increasing trends are available yet.")

    lines.extend(["", "## Recommendations To Remove", ""])
    append_analytics_table(lines, remove[:50])

    lines.extend(["", "## Patterns Requiring Additional Data", ""])
    append_analytics_table(lines, needs_data[:50])

    lines.extend(["", "## Per-Site Review Labels", ""])
    for review in site_reviews:
        lines.append(
            f"### {review['domain']} ({review['industry']}, {review['cohort']})"
        )
        append_review_bucket(lines, "Most Valuable Discoveries", review["valuable_json"])
        append_review_bucket(lines, "Surprising Discoveries", review["surprising_json"])
        append_review_bucket(lines, "Probably Generic / Noisy", review["noisy_json"])
        lines.append("")

    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report_path


def append_analytics_table(lines: list[str], rows_for_table: list[dict[str, Any]]) -> None:
    if not rows_for_table:
        lines.append("- None.")
        return
    for row in rows_for_table:
        lines.append(
            f"- `{row['missing_pattern']}` [{row['category']}]: value {row['avg_value_score']:.3f}, "
            f"usefulness {row['avg_usefulness_score']:.3f}, confidence {row['avg_confidence']:.3f}, "
            f"frequency {row['frequency']}/{row['analysis_count']} ({format_pct(row['frequency_rate'])}), "
            f"generic risk {row['avg_generic_risk']:.3f}. {row['reason']}"
        )


def append_review_bucket(lines: list[str], title: str, items: list[dict[str, Any]]) -> None:
    lines.append(f"- {title}:")
    if not items:
        lines.append("  - None.")
        return
    for item in items[:5]:
        lines.append(
            f"  - `{item['missing_pattern']}` ({item['category']}): value {item['value_score']:.3f}, "
            f"confidence {item['confidence']:.3f}, generic risk {item['generic_risk']:.3f}. {item['why']}"
        )


def load_emerging_patterns(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return rows(
        conn.execute(
            """
            SELECT feature_key, industry, first_prevalence, latest_prevalence,
                   delta, confidence
            FROM signal_trends
            WHERE direction = 'increasing'
            ORDER BY delta DESC, confidence DESC
            LIMIT 50
            """
        ).fetchall()
    )


def collect_evidence(rows_for_pattern: list[dict[str, Any]]) -> list[dict[str, Any]]:
    evidence: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for row in rows_for_pattern:
        examples = load_json(row.get("evidence_examples_json"), [])
        for example in examples:
            key = (str(example.get("domain", "")), str(example.get("source_url", "")))
            if key in seen:
                continue
            seen.add(key)
            evidence.append(
                {
                    "domain": example.get("domain"),
                    "industry": example.get("industry"),
                    "source_url": example.get("source_url"),
                    "evidence_text": example.get("evidence_text"),
                    "confidence": example.get("confidence"),
                    "evidence_quality": example.get("evidence_quality"),
                }
            )
            if len(evidence) >= 8:
                return evidence
    return evidence


def most_common(values: Any) -> str:
    counter = Counter(value for value in values if value)
    return counter.most_common(1)[0][0] if counter else ""


def mean_or_zero(values: Any) -> float:
    numbers = [float(value) for value in values if value is not None]
    return mean(numbers) if numbers else 0.0


def load_json(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default


def rows(items: list[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(item) for item in items]
