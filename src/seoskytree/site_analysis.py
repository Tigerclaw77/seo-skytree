from __future__ import annotations

import json
import re
import sqlite3
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Any

from . import db
from .crawler import CrawlEngine, canonical_host, normalize_root_url
from .patterns import evidence_samples, signals_from_observation


CATEGORIES = [
    "Architecture",
    "Technical SEO",
    "Trust",
    "Internal Linking",
    "Programmatic SEO",
    "Content Structure",
    "Schema",
    "AI Visibility",
    "Crawlability",
    "Conversion",
]
DEFAULT_REPORT_DIR = Path("reports")


def create_analysis_record(
    db_path: str | Path,
    domain: str,
    industry: str | None = None,
    max_pages: int = 4,
    timeout: int = 8,
    use_playwright: bool = True,
    crawl: bool = True,
) -> str:
    conn = db.connect(db_path)
    db.init_db(conn)
    try:
        canonical_domain = canonicalize_domain(domain)
        resolved_industry = resolve_industry(conn, canonical_domain, industry)
        analysis_id = str(uuid.uuid4())
        now = db.utc_now()
        conn.execute(
            """
            INSERT INTO site_analyses
            (analysis_id, domain, canonical_domain, industry, status, stage,
             progress, started_at, updated_at, max_pages, timeout_seconds,
             use_playwright, crawled)
            VALUES (?, ?, ?, ?, 'queued', 'queued', 0, ?, ?, ?, ?, ?, ?)
            """,
            (
                analysis_id,
                domain,
                canonical_domain,
                resolved_industry,
                now,
                now,
                max_pages,
                timeout,
                int(use_playwright),
                int(crawl),
            ),
        )
        add_event(conn, analysis_id, "queued", "Analysis queued.", 0)
        db.register_audit_target(conn, canonical_domain, resolved_industry, analysis_id)
        conn.commit()
        return analysis_id
    finally:
        conn.close()


def analyze_site(
    db_path: str | Path = db.DEFAULT_DB_PATH,
    domain: str = "",
    industry: str | None = None,
    max_pages: int = 4,
    timeout: int = 8,
    use_playwright: bool = True,
    crawl: bool = True,
    analysis_id: str | None = None,
    report_dir: str | Path = DEFAULT_REPORT_DIR,
) -> dict[str, Any]:
    if not domain.strip():
        raise ValueError("domain is required")

    db_path = Path(db_path)
    report_dir = Path(report_dir)
    canonical_domain = canonicalize_domain(domain)

    if not analysis_id:
        analysis_id = create_analysis_record(
            db_path,
            domain,
            industry,
            max_pages,
            timeout,
            use_playwright,
            crawl,
        )

    conn = db.connect(db_path)
    db.init_db(conn)
    crawl_result: dict[str, Any] = {}
    try:
        resolved_industry = resolve_industry(conn, canonical_domain, industry)
        update_analysis(
            conn,
            analysis_id,
            status="running",
            stage="crawl" if crawl else "load_latest_run",
            progress=0.08,
            industry=resolved_industry,
            message="Starting bounded crawl." if crawl else "Using latest stored crawl.",
        )
        conn.close()

        if crawl:
            engine = CrawlEngine(
                db_path=db_path,
                max_pages=max_pages,
                timeout=timeout,
                use_playwright=use_playwright,
                dataset_role="audit_target",
            )
            crawl_result = engine.crawl_domain(canonical_domain, resolved_industry)
        else:
            crawl_result = {"status": "skipped", "domain": canonical_domain}

        conn = db.connect(db_path)
        db.init_db(conn)
        update_analysis(
            conn,
            analysis_id,
            stage="extract_observations",
            progress=0.25,
            crawl_result=crawl_result,
            message="Loading observations for comparison.",
        )

        run = latest_successful_run(conn, canonical_domain, crawl_result.get("run_id"))
        if not run:
            error_text = "No successful crawl with observations is available for analysis."
            update_analysis(
                conn,
                analysis_id,
                status="failed",
                stage="failed",
                progress=1.0,
                error_text=error_text,
                message=error_text,
            )
            conn.commit()
            return analysis_summary(conn, analysis_id)
        db.register_audit_target(
            conn,
            canonical_domain,
            run["industry"],
            analysis_id,
            site_id=run["site_id"],
        )

        observations = load_site_observations(conn, run["run_id"])
        site_signals, site_evidence = extract_site_signals(observations)
        update_analysis(
            conn,
            analysis_id,
            stage="compare_patterns",
            progress=0.45,
            site_id=run["site_id"],
            run_id=run["run_id"],
            industry=run["industry"],
            message=f"Detected {len(site_signals)} observation signals.",
        )

        catalog = load_pattern_catalog(conn, run["industry"])
        coverage = compute_pattern_coverage(catalog, site_signals)
        scores = compute_scores(catalog, site_signals)
        recommendations = build_recommendations(
            conn,
            catalog,
            site_signals,
            site_evidence,
            canonical_domain,
            run["industry"],
        )
        update_analysis(
            conn,
            analysis_id,
            stage="score",
            progress=0.68,
            message=f"Scored {len(catalog)} observed Observatory patterns.",
        )

        industry_comparison = build_industry_comparison(
            conn,
            run["industry"],
            site_signals,
        )
        summary = build_summary(
            canonical_domain,
            run["industry"],
            scores,
            coverage,
            recommendations,
            site_signals,
            len(observations),
        )
        report_path = write_analysis_report(
            report_dir,
            analysis_id,
            canonical_domain,
            run["industry"],
            summary,
            scores,
            coverage,
            industry_comparison,
            recommendations,
        )

        update_analysis(
            conn,
            analysis_id,
            stage="persist",
            progress=0.86,
            scores=scores,
            summary=summary,
            industry_comparison=industry_comparison,
            pattern_coverage=coverage,
            overall_score=scores["Overall SEO Skytree Score"],
            report_path=report_path,
            message="Saving recommendations and report.",
        )
        persist_recommendations(conn, analysis_id, recommendations)
        update_analysis(
            conn,
            analysis_id,
            status="completed",
            stage="completed",
            progress=1.0,
            completed=True,
            message="Site analysis completed.",
        )
        conn.commit()
        result = analysis_summary(conn, analysis_id)
        conn.close()
        try:
            from .firstvault_exporter import export_site_analysis

            result["firstvault_sync"] = export_site_analysis(db_path, analysis_id)
        except Exception as exc:
            result["firstvault_sync"] = {
                "status": "failed",
                "last_error": f"{type(exc).__name__}: {exc}",
            }
        return result
    except Exception as exc:
        try:
            conn.close()
        except Exception:
            pass
        fail_conn = db.connect(db_path)
        db.init_db(fail_conn)
        update_analysis(
            fail_conn,
            analysis_id,
            status="failed",
            stage="failed",
            progress=1.0,
            error_text=f"{type(exc).__name__}: {exc}",
            message=f"Analysis failed: {type(exc).__name__}: {exc}",
        )
        fail_conn.commit()
        result = analysis_summary(fail_conn, analysis_id)
        fail_conn.close()
        return result
    finally:
        try:
            conn.close()
        except Exception:
            pass


def canonicalize_domain(domain: str) -> str:
    return canonical_host(normalize_root_url(domain))


def resolve_industry(
    conn: sqlite3.Connection,
    canonical_domain: str,
    requested: str | None,
) -> str:
    if requested and requested.strip():
        return requested.strip()
    row = conn.execute(
        "SELECT industry FROM sites WHERE domain = ?",
        (canonical_domain,),
    ).fetchone()
    if row and row["industry"]:
        return str(row["industry"])
    return "unknown"


def latest_successful_run(
    conn: sqlite3.Connection,
    canonical_domain: str,
    preferred_run_id: str | None = None,
) -> sqlite3.Row | None:
    if preferred_run_id:
        row = conn.execute(
            """
            SELECT r.run_id, r.site_id, s.domain, s.industry, r.pages_crawled
            FROM extraction_runs r
            JOIN sites s ON s.site_id = r.site_id
            WHERE r.run_id = ?
              AND r.status = 'completed'
              AND r.pages_crawled > 0
              AND r.dataset_role = 'audit_target'
            """,
            (preferred_run_id,),
        ).fetchone()
        if row:
            return row
    return conn.execute(
        """
        SELECT r.run_id, r.site_id, s.domain, s.industry, r.pages_crawled
        FROM extraction_runs r
        JOIN sites s ON s.site_id = r.site_id
        WHERE s.domain = ?
          AND r.status = 'completed'
          AND r.pages_crawled > 0
          AND r.dataset_role = 'audit_target'
        ORDER BY r.started_at DESC
        LIMIT 1
        """,
        (canonical_domain,),
    ).fetchone()


def load_site_observations(
    conn: sqlite3.Connection,
    run_id: str,
) -> list[dict[str, Any]]:
    return rows(
        conn.execute(
            """
            SELECT o.observation_id, o.feature_key, o.feature_value,
                   o.value_type, o.source_url, o.extraction_method,
                   o.observed_at, o.confidence, o.completeness_score,
                   o.evidence_quality, e.evidence_text
            FROM observations o
            JOIN evidence e ON e.evidence_id = o.evidence_id
            WHERE o.run_id = ?
            ORDER BY o.observation_id
            """,
            (run_id,),
        ).fetchall()
    )


def extract_site_signals(
    observations: list[dict[str, Any]],
) -> tuple[set[str], dict[str, list[dict[str, Any]]]]:
    signals: set[str] = set()
    evidence_by_signal: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in observations:
        value = db.deserialize_value(row["feature_value"])
        for signal in signals_from_observation(row["feature_key"], value):
            if not is_actionable_signal(signal):
                continue
            signals.add(signal)
            if len(evidence_by_signal[signal]) < 8:
                evidence_by_signal[signal].append(
                    {
                        "observation_id": row["observation_id"],
                        "feature_key": row["feature_key"],
                        "source_url": row["source_url"],
                        "extraction_method": row["extraction_method"],
                        "evidence": row["evidence_text"],
                        "confidence": round_float(row["confidence"]),
                        "completeness_score": round_float(row["completeness_score"]),
                        "evidence_quality": round_float(row["evidence_quality"]),
                        "observed_at": row["observed_at"],
                    }
                )
    return signals, dict(evidence_by_signal)


def load_pattern_catalog(conn: sqlite3.Connection, industry: str) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []

    for row in rows(
        conn.execute(
            """
            SELECT feature_key, prevalence, frequency, sample_size, confidence,
                   supporting_observations, trend, first_seen_at, last_seen_at,
                   evidence_sample_json
            FROM patterns
            WHERE industry = 'ALL'
              AND source_dataset = 'observatory'
              AND prevalence >= 0.5
              AND confidence >= 0.35
            ORDER BY prevalence DESC, confidence DESC
            """
        ).fetchall()
    ):
        add_catalog_candidate(candidates, row, "universal", "verified Observatory winners")

    if industry and industry != "unknown":
        for row in rows(
            conn.execute(
                """
                SELECT feature_key, prevalence, overall_prevalence, deviation,
                       z_score, p_value, significance, sample_size,
                       overall_sample_size, supporting_observations,
                       confidence, first_observed_at, last_observed_at
                FROM industry_baselines
                WHERE industry = ?
                  AND source_dataset = 'observatory'
                  AND significance IN ('industry_specific', 'overrepresented')
                  AND prevalence >= 0.2
                  AND confidence >= 0.3
                ORDER BY ABS(z_score) DESC, prevalence DESC
                """,
                (industry,),
            ).fetchall()
        ):
            if not is_actionable_signal(row["feature_key"]):
                continue
            samples = evidence_samples(conn, row["feature_key"], industry, 5)
            candidates.append(
                {
                    "feature_key": row["feature_key"],
                    "source": "industry_baseline",
                "population": f"verified {industry} Observatory sites",
                    "prevalence": row["prevalence"],
                    "overall_prevalence": row["overall_prevalence"],
                    "frequency": None,
                    "sample_size": row["sample_size"],
                    "confidence": row["confidence"],
                    "supporting_observations": row["supporting_observations"],
                    "trend": row["significance"],
                    "first_observed": row["first_observed_at"],
                    "last_observed": row["last_observed_at"],
                    "deviation": row["deviation"],
                    "z_score": row["z_score"],
                    "p_value": row["p_value"],
                    "evidence_examples": samples,
                    "categories": categories_for_signal(row["feature_key"]),
                }
            )

    for row in rows(
        conn.execute(
            """
            SELECT feature_key, top_prevalence, rest_prevalence, delta,
                   z_score, p_value, top_support, top_sample_size,
                   confidence, evidence_sample_json
            FROM top_performer_patterns
            WHERE top_prevalence >= 0.2
              AND source_dataset = 'observatory'
              AND delta >= 0.18
              AND confidence >= 0.35
            ORDER BY delta DESC, confidence DESC
            """
        ).fetchall()
    ):
        if not is_actionable_signal(row["feature_key"]):
            continue
        candidates.append(
            {
                "feature_key": row["feature_key"],
                "source": "top_performer_peer",
                "population": "verified Observatory peer set",
                "prevalence": row["top_prevalence"],
                "rest_prevalence": row["rest_prevalence"],
                "frequency": row["top_support"],
                "sample_size": row["top_sample_size"],
                "confidence": row["confidence"],
                "supporting_observations": row["top_support"],
                "trend": "top_peer_distinction",
                "first_observed": None,
                "last_observed": None,
                "deviation": row["delta"],
                "z_score": row["z_score"],
                "p_value": row["p_value"],
                "evidence_examples": load_json(row["evidence_sample_json"], []),
                "categories": categories_for_signal(row["feature_key"]),
            }
        )

    return collapse_catalog(candidates)


def add_catalog_candidate(
    candidates: list[dict[str, Any]],
    row: dict[str, Any],
    source: str,
    population: str,
) -> None:
    signal = row["feature_key"]
    if not is_actionable_signal(signal):
        return
    candidates.append(
        {
            "feature_key": signal,
            "source": source,
            "population": population,
            "prevalence": row["prevalence"],
            "overall_prevalence": row.get("prevalence"),
            "frequency": row.get("frequency"),
            "sample_size": row.get("sample_size"),
            "confidence": row["confidence"],
            "supporting_observations": row.get("supporting_observations", 0),
            "trend": row.get("trend"),
            "first_observed": row.get("first_seen_at"),
            "last_observed": row.get("last_seen_at"),
            "deviation": 0,
            "z_score": None,
            "p_value": None,
            "evidence_examples": load_json(row.get("evidence_sample_json"), []),
            "categories": categories_for_signal(signal),
        }
    )


def collapse_catalog(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for candidate in candidates:
        signal = candidate["feature_key"]
        evidence = candidate.get("evidence_examples") or []
        if not evidence:
            continue
        if signal not in merged:
            candidate["sources"] = [source_summary(candidate)]
            merged[signal] = candidate
            continue
        current = merged[signal]
        current["sources"].append(source_summary(candidate))
        current["categories"] = sorted(
            set(current["categories"]) | set(candidate["categories"]),
            key=lambda item: CATEGORIES.index(item) if item in CATEGORIES else 999,
        )
        current["evidence_examples"] = unique_examples(
            current.get("evidence_examples", []) + evidence
        )
        if pattern_weight(candidate) > pattern_weight(current):
            for key in (
                "source",
                "population",
                "prevalence",
                "overall_prevalence",
                "frequency",
                "sample_size",
                "confidence",
                "supporting_observations",
                "trend",
                "first_observed",
                "last_observed",
                "deviation",
                "z_score",
                "p_value",
            ):
                current[key] = candidate.get(key)
    return sorted(
        merged.values(),
        key=lambda row: (-pattern_weight(row), row["feature_key"]),
    )


def source_summary(candidate: dict[str, Any]) -> dict[str, Any]:
    return {
        "source": candidate["source"],
        "population": candidate["population"],
        "prevalence": round_float(candidate["prevalence"]),
        "confidence": round_float(candidate["confidence"]),
        "sample_size": candidate.get("sample_size"),
        "supporting_observations": candidate.get("supporting_observations"),
        "deviation": round_float(candidate.get("deviation", 0)),
        "p_value": round_float(candidate.get("p_value")),
    }


def compute_pattern_coverage(
    catalog: list[dict[str, Any]],
    site_signals: set[str],
) -> dict[str, Any]:
    def bucket(min_prev: float) -> dict[str, Any]:
        rows_for_bucket = [
            row
            for row in catalog
            if row["source"] == "universal" and row["prevalence"] >= min_prev
        ]
        return coverage_stats(rows_for_bucket, site_signals)

    category_stats = {}
    for category in CATEGORIES:
        category_stats[category] = coverage_stats(
            [row for row in catalog if category in row["categories"]],
            site_signals,
        )
    return {
        "observed_signal_count": len(site_signals),
        "catalog_pattern_count": len(catalog),
        "universal_95": bucket(0.95),
        "universal_80": bucket(0.80),
        "universal_50": bucket(0.50),
        "industry_baselines": coverage_stats(
            [row for row in catalog if any(src["source"] == "industry_baseline" for src in row["sources"])],
            site_signals,
        ),
        "top_performer_peer_patterns": coverage_stats(
            [row for row in catalog if any(src["source"] == "top_performer_peer" for src in row["sources"])],
            site_signals,
        ),
        "by_category": category_stats,
    }


def coverage_stats(patterns: list[dict[str, Any]], site_signals: set[str]) -> dict[str, Any]:
    total = len(patterns)
    present = sum(1 for row in patterns if row["feature_key"] in site_signals)
    return {
        "present": present,
        "total": total,
        "coverage": round_float(present / total if total else 0),
        "missing": total - present,
    }


def compute_scores(
    catalog: list[dict[str, Any]],
    site_signals: set[str],
) -> dict[str, Any]:
    scores: dict[str, Any] = {}
    for category in CATEGORIES:
        rows_for_category = [row for row in catalog if category in row["categories"]]
        scores[category] = weighted_score(rows_for_category, site_signals)
    category_values = [
        value
        for key, value in scores.items()
        if key in CATEGORIES and isinstance(value, (int, float))
    ]
    scores["Overall SEO Skytree Score"] = round_float(
        sum(category_values) / len(category_values) if category_values else 0
    )
    return scores


def weighted_score(
    patterns: list[dict[str, Any]],
    site_signals: set[str],
) -> float:
    if not patterns:
        return 0.0
    total_weight = sum(pattern_weight(row) for row in patterns)
    if total_weight <= 0:
        return 0.0
    present_weight = sum(
        pattern_weight(row)
        for row in patterns
        if row["feature_key"] in site_signals
    )
    return round_float(100 * present_weight / total_weight)


def build_recommendations(
    conn: sqlite3.Connection,
    catalog: list[dict[str, Any]],
    site_signals: set[str],
    site_evidence: dict[str, list[dict[str, Any]]],
    domain: str,
    industry: str,
) -> list[dict[str, Any]]:
    recommendations = []
    for row in catalog:
        signal = row["feature_key"]
        if signal in site_signals:
            continue
        examples = unique_examples(row.get("evidence_examples", []))[:5]
        if not examples:
            continue
        category = primary_category(row["categories"])
        impact = estimate_impact(row)
        effort = estimate_effort(signal, category)
        quality = recommendation_quality(row, signal, category, impact, effort, examples)
        recommendation = {
            "category": category,
            "priority": priority_from_effort(effort),
            "missing_pattern": signal,
            "title": f"Observed pattern missing: {human_signal(signal)}",
            "description": (
                f"SEO Skytree did not detect `{signal}` on {domain}. "
                f"The pattern appears in {format_pct(row['prevalence'])} of {row['population']} "
                f"with confidence {row['confidence']:.3f}."
            ),
            "supporting_evidence": {
                "domain": domain,
                "industry": industry,
                "pattern": signal,
                "detected_on_site": False,
                "site_evidence_for_pattern": site_evidence.get(signal, []),
                "sources": row.get("sources", []),
            },
            "statistical_prevalence": round_float(row["prevalence"]),
            "confidence": round_float(row["confidence"]),
            "estimated_impact": impact,
            "implementation_effort": effort,
            "evidence_examples": examples,
            "value_score": quality["value_score"],
            "usefulness_score": quality["usefulness_score"],
            "uniqueness_score": quality["uniqueness_score"],
            "generic_risk": quality["generic_risk"],
            "evidence_strength": quality["evidence_strength"],
            "industry_relevance": quality["industry_relevance"],
            "rank_score": quality["value_score"],
        }
        recommendations.append(recommendation)

    recommendations.sort(key=lambda item: (-item["rank_score"], item["generic_risk"], item["category"], item["missing_pattern"]))
    for rank, recommendation in enumerate(recommendations[:40], start=1):
        recommendation["rank"] = rank
    return recommendations[:40]


def build_industry_comparison(
    conn: sqlite3.Connection,
    industry: str,
    site_signals: set[str],
) -> dict[str, Any]:
    if not industry or industry == "unknown":
        return {"industry": industry, "available": False, "patterns": []}
    rows_for_industry = rows(
        conn.execute(
            """
            SELECT feature_key, prevalence, overall_prevalence, deviation,
                   z_score, p_value, significance, sample_size,
                   supporting_observations, confidence
            FROM industry_baselines
            WHERE industry = ?
              AND source_dataset = 'observatory'
              AND significance IN ('industry_specific', 'overrepresented', 'underrepresented')
            ORDER BY ABS(z_score) DESC, ABS(deviation) DESC
            LIMIT 60
            """,
            (industry,),
        ).fetchall()
    )
    patterns = []
    for row in rows_for_industry:
        if not is_actionable_signal(row["feature_key"]):
            continue
        patterns.append(
            {
                **row,
                "present_on_site": row["feature_key"] in site_signals,
            }
        )
    present = sum(1 for row in patterns if row["present_on_site"])
    return {
        "industry": industry,
        "available": True,
        "present": present,
        "total": len(patterns),
        "coverage": round_float(present / len(patterns) if patterns else 0),
        "patterns": patterns,
    }


def build_summary(
    domain: str,
    industry: str,
    scores: dict[str, Any],
    coverage: dict[str, Any],
    recommendations: list[dict[str, Any]],
    site_signals: set[str],
    observation_count: int,
) -> dict[str, Any]:
    quick = [row for row in recommendations if row["priority"] == "quick_win"]
    medium = [row for row in recommendations if row["priority"] == "medium_effort"]
    major = [row for row in recommendations if row["priority"] == "major_opportunity"]
    weakest = sorted(
        [(category, scores.get(category, 0)) for category in CATEGORIES],
        key=lambda item: item[1],
    )[:3]
    strongest = sorted(
        [(category, scores.get(category, 0)) for category in CATEGORIES],
        key=lambda item: item[1],
        reverse=True,
    )[:3]
    return {
        "domain": domain,
        "industry": industry,
        "overall_score": scores["Overall SEO Skytree Score"],
        "observed_signals": len(site_signals),
        "observations_loaded": observation_count,
        "catalog_patterns_compared": coverage["catalog_pattern_count"],
        "recommendation_count": len(recommendations),
        "quick_wins": len(quick),
        "medium_effort": len(medium),
        "major_opportunities": len(major),
        "weakest_categories": [
            {"category": category, "score": score} for category, score in weakest
        ],
        "strongest_categories": [
            {"category": category, "score": score} for category, score in strongest
        ],
        "universal_95_coverage": coverage["universal_95"],
        "industry_baseline_coverage": coverage["industry_baselines"],
        "top_peer_coverage": coverage["top_performer_peer_patterns"],
    }


def persist_recommendations(
    conn: sqlite3.Connection,
    analysis_id: str,
    recommendations: list[dict[str, Any]],
) -> None:
    conn.execute(
        "DELETE FROM site_analysis_recommendations WHERE analysis_id = ?",
        (analysis_id,),
    )
    now = db.utc_now()
    conn.executemany(
        """
        INSERT INTO site_analysis_recommendations
        (analysis_id, rank, category, priority, missing_pattern, title,
         description, supporting_evidence_json, statistical_prevalence,
         confidence, estimated_impact, implementation_effort,
         evidence_examples_json, value_score, usefulness_score, uniqueness_score,
         generic_risk, evidence_strength, industry_relevance, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                analysis_id,
                row["rank"],
                row["category"],
                row["priority"],
                row["missing_pattern"],
                row["title"],
                row["description"],
                json.dumps(row["supporting_evidence"], sort_keys=True),
                row["statistical_prevalence"],
                row["confidence"],
                row["estimated_impact"],
                row["implementation_effort"],
                json.dumps(row["evidence_examples"], sort_keys=True),
                row.get("value_score", 0),
                row.get("usefulness_score", 0),
                row.get("uniqueness_score", 0),
                row.get("generic_risk", 0),
                row.get("evidence_strength", 0),
                row.get("industry_relevance", 0),
                now,
            )
            for row in recommendations
        ],
    )
    conn.commit()


def update_analysis(
    conn: sqlite3.Connection,
    analysis_id: str,
    *,
    status: str | None = None,
    stage: str | None = None,
    progress: float | None = None,
    industry: str | None = None,
    site_id: int | None = None,
    run_id: str | None = None,
    crawl_result: dict[str, Any] | None = None,
    scores: dict[str, Any] | None = None,
    summary: dict[str, Any] | None = None,
    industry_comparison: dict[str, Any] | None = None,
    pattern_coverage: dict[str, Any] | None = None,
    overall_score: float | None = None,
    report_path: str | None = None,
    error_text: str | None = None,
    completed: bool = False,
    message: str | None = None,
) -> None:
    updates = ["updated_at = ?"]
    params: list[Any] = [db.utc_now()]
    if status is not None:
        updates.append("status = ?")
        params.append(status)
    if stage is not None:
        updates.append("stage = ?")
        params.append(stage)
    if progress is not None:
        updates.append("progress = ?")
        params.append(max(0.0, min(1.0, progress)))
    if industry is not None:
        updates.append("industry = ?")
        params.append(industry)
    if site_id is not None:
        updates.append("site_id = ?")
        params.append(site_id)
    if run_id is not None:
        updates.append("run_id = ?")
        params.append(run_id)
    if crawl_result is not None:
        updates.append("crawl_result_json = ?")
        params.append(json.dumps(crawl_result, sort_keys=True))
    if scores is not None:
        updates.append("scores_json = ?")
        params.append(json.dumps(scores, sort_keys=True))
    if summary is not None:
        updates.append("summary_json = ?")
        params.append(json.dumps(summary, sort_keys=True))
    if industry_comparison is not None:
        updates.append("industry_comparison_json = ?")
        params.append(json.dumps(industry_comparison, sort_keys=True))
    if pattern_coverage is not None:
        updates.append("pattern_coverage_json = ?")
        params.append(json.dumps(pattern_coverage, sort_keys=True))
    if overall_score is not None:
        updates.append("overall_score = ?")
        params.append(overall_score)
    if report_path is not None:
        updates.append("report_path = ?")
        params.append(report_path)
    if error_text is not None:
        updates.append("error_text = ?")
        params.append(error_text)
    if completed:
        updates.append("completed_at = ?")
        params.append(db.utc_now())
    params.append(analysis_id)
    conn.execute(
        f"UPDATE site_analyses SET {', '.join(updates)} WHERE analysis_id = ?",
        params,
    )
    if message:
        add_event(
            conn,
            analysis_id,
            stage or "analysis",
            message,
            progress if progress is not None else current_progress(conn, analysis_id),
        )
    conn.commit()


def current_progress(conn: sqlite3.Connection, analysis_id: str) -> float:
    row = conn.execute(
        "SELECT progress FROM site_analyses WHERE analysis_id = ?",
        (analysis_id,),
    ).fetchone()
    return float(row["progress"]) if row else 0.0


def add_event(
    conn: sqlite3.Connection,
    analysis_id: str,
    stage: str,
    message: str,
    progress: float,
) -> None:
    conn.execute(
        """
        INSERT INTO site_analysis_events
        (analysis_id, created_at, stage, message, progress)
        VALUES (?, ?, ?, ?, ?)
        """,
        (analysis_id, db.utc_now(), stage, message, max(0.0, min(1.0, progress))),
    )


def analysis_summary(conn: sqlite3.Connection, analysis_id: str) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT analysis_id, domain, canonical_domain, industry, site_id, run_id,
               status, stage, progress, started_at, updated_at, completed_at,
               max_pages, timeout_seconds, use_playwright, crawled,
               crawl_result_json, scores_json, summary_json,
               industry_comparison_json, pattern_coverage_json, overall_score,
               report_path, error_text
        FROM site_analyses
        WHERE analysis_id = ?
        """,
        (analysis_id,),
    ).fetchone()
    if not row:
        return {}
    result = dict(row)
    for key in (
        "crawl_result_json",
        "scores_json",
        "summary_json",
        "industry_comparison_json",
        "pattern_coverage_json",
    ):
        result[key] = load_json(result.get(key), {})
    result["recommendations"] = rows(
        conn.execute(
            """
            SELECT rank, category, priority, missing_pattern, title,
                   description, statistical_prevalence, confidence,
                   estimated_impact, implementation_effort,
                   value_score, usefulness_score, uniqueness_score,
                   generic_risk, evidence_strength, industry_relevance,
                   supporting_evidence_json, evidence_examples_json
            FROM site_analysis_recommendations
            WHERE analysis_id = ?
            ORDER BY rank
            LIMIT 40
            """,
            (analysis_id,),
        ).fetchall()
    )
    for rec in result["recommendations"]:
        rec["supporting_evidence_json"] = load_json(rec["supporting_evidence_json"], {})
        rec["evidence_examples_json"] = load_json(rec["evidence_examples_json"], [])
    return result


def write_analysis_report(
    report_dir: Path,
    analysis_id: str,
    domain: str,
    industry: str,
    summary: dict[str, Any],
    scores: dict[str, Any],
    coverage: dict[str, Any],
    industry_comparison: dict[str, Any],
    recommendations: list[dict[str, Any]],
) -> str:
    report_dir.mkdir(parents=True, exist_ok=True)
    safe_domain = re.sub(r"[^A-Za-z0-9._-]+", "_", domain)
    report_path = report_dir / f"site_analysis_{safe_domain}_{analysis_id[:8]}.md"
    quick = [row for row in recommendations if row["priority"] == "quick_win"]
    medium = [row for row in recommendations if row["priority"] == "medium_effort"]
    major = [row for row in recommendations if row["priority"] == "major_opportunity"]

    lines = [
        f"# SEO Skytree Site Analysis: {domain}",
        "",
        f"Analysis ID: `{analysis_id}`",
        f"Industry: `{industry}`",
        "",
        "## Executive Summary",
        "",
        f"- Overall SEO Skytree Score: {summary['overall_score']}/100",
        f"- Observed signals: {summary['observed_signals']}",
        f"- Observatory patterns compared: {summary['catalog_patterns_compared']}",
        f"- Recommendations generated from observed patterns only: {summary['recommendation_count']}",
        f"- Quick wins: {summary['quick_wins']}; medium effort: {summary['medium_effort']}; major opportunities: {summary['major_opportunities']}",
        "",
        "## Detailed Findings",
        "",
    ]
    for category in CATEGORIES:
        lines.append(f"- {category}: {scores.get(category, 0)}/100")

    lines.extend(["", "## Quick Wins (<2 hours)", ""])
    append_recommendations(lines, quick)
    lines.extend(["", "## Medium Effort", ""])
    append_recommendations(lines, medium)
    lines.extend(["", "## Major Opportunities", ""])
    append_recommendations(lines, major)

    lines.extend(["", "## Industry Comparison", ""])
    if industry_comparison.get("available"):
        lines.append(
            f"- Industry baseline coverage: {industry_comparison['present']}/{industry_comparison['total']} "
            f"({format_pct(industry_comparison['coverage'])})."
        )
        for row in industry_comparison.get("patterns", [])[:15]:
            status = "present" if row["present_on_site"] else "missing"
            lines.append(
                f"- `{row['feature_key']}` is {status}; industry prevalence "
                f"{format_pct(row['prevalence'])}, overall {format_pct(row['overall_prevalence'])}, "
                f"label `{row['significance']}`, confidence {row['confidence']:.3f}."
            )
    else:
        lines.append("- No industry baseline is available for this domain yet.")

    lines.extend(["", "## Pattern Coverage", ""])
    for key in ("universal_95", "universal_80", "universal_50", "industry_baselines", "top_performer_peer_patterns"):
        row = coverage[key]
        lines.append(
            f"- {key}: {row['present']}/{row['total']} ({format_pct(row['coverage'])}); missing {row['missing']}."
        )
    lines.append("")
    lines.append("## Overall SEO Skytree Score")
    lines.append("")
    lines.append(f"{scores['Overall SEO Skytree Score']}/100")
    lines.append("")
    report_path.write_text("\n".join(lines), encoding="utf-8")
    return str(report_path)


def append_recommendations(lines: list[str], recommendations: list[dict[str, Any]]) -> None:
    if not recommendations:
        lines.append("- No observed-pattern recommendation in this effort band.")
        return
    for row in recommendations[:15]:
        lines.extend(
            [
                f"- {row['title']}",
                f"  Missing pattern: `{row['missing_pattern']}`",
                f"  Category: {row['category']}; prevalence {format_pct(row['statistical_prevalence'])}; "
                f"confidence {row['confidence']:.3f}; impact {row['estimated_impact']}; effort {row['implementation_effort']}.",
            ]
        )
        examples = row.get("evidence_examples", [])[:3]
        if examples:
            links = []
            for sample in examples:
                domain = sample.get("domain", "observed site")
                url = sample.get("source_url", "")
                links.append(f"{domain}: {url}")
            lines.append("  Evidence examples: " + "; ".join(links))


def is_actionable_signal(signal: str) -> bool:
    lower = signal.lower()
    excluded_exact = {
        "site_pages_crawled",
        "page_rendered_with_playwright",
        "site_rendered_page_count",
        "site_rendered_page_count>=1",
        "robots_allows_candidate_url",
    }
    if signal in excluded_exact:
        return False
    return not (
        "fetch_error" in lower
        or lower.endswith("_reason")
        or lower.startswith("failure_")
    )


def categories_for_signal(signal: str) -> list[str]:
    lower = signal.lower()
    categories: set[str] = set()
    if any(token in lower for token in ("breadcrumb", "navigation", "url_depth", "page_count_estimate", "sitemap_url_count", "page_type:category", "page_type:location")):
        categories.add("Architecture")
    if any(token in lower for token in ("canonical", "hreflang", "robots_directive", "meta_robots", "title", "meta_description", "open_graph", "twitter", "jsonld", "schema_page_coverage")):
        categories.add("Technical SEO")
    if any(token in lower for token in ("about", "contact", "organization", "person", "localbusiness", "postaladdress", "contactpoint", "review", "aggregaterating", "medicalorganization", "newsmediaorganization", "collegeoruniversity")):
        categories.add("Trust")
    if any(token in lower for token in ("internal_link", "navigation_link", "site_navigation")):
        categories.add("Internal Linking")
    if any(token in lower for token in ("page_count_estimate>=", "sitemap_url_count_estimate>=", "page_type:location", "page_type:category", "page_type:product", "page_type:service", "page_type:blog_article")):
        categories.add("Programmatic SEO")
    if any(token in lower for token in ("word_count", "h1", "meta_description", "page_type:blog_article", "page_type:service", "page_type:product", "page_type:comparison", "page_type:faq", "faqpage", "question", "answer")):
        categories.add("Content Structure")
    if "schema" in lower or "jsonld" in lower:
        categories.add("Schema")
    if any(token in lower for token in ("llms", "faqpage", "question", "answer", "webpage", "website", "searchaction", "organization", "hreflang", "h1", "word_count")):
        categories.add("AI Visibility")
    if any(token in lower for token in ("robots_txt", "sitemap_present", "robots_sitemap", "canonical", "noindex", "sitemap_url_count")):
        categories.add("Crawlability")
    if any(token in lower for token in ("forms_count", "pricing", "offer", "product", "review", "aggregaterating", "contact", "open_graph", "breadcrumb")):
        categories.add("Conversion")
    if not categories:
        categories.add("Technical SEO")
    return sorted(categories, key=lambda item: CATEGORIES.index(item))


def primary_category(categories: list[str]) -> str:
    return categories[0] if categories else "Technical SEO"


def pattern_weight(row: dict[str, Any]) -> float:
    prevalence = float(row.get("prevalence") or 0)
    confidence = float(row.get("confidence") or 0)
    deviation = abs(float(row.get("deviation") or 0))
    source_bonus = {
        "universal": 1.0,
        "industry_baseline": 1.15,
        "top_performer_peer": 1.25,
    }.get(row.get("source"), 1.0)
    return max(0.01, (prevalence * 0.65 + confidence * 0.25 + deviation * 0.1) * source_bonus)


def recommendation_quality(
    row: dict[str, Any],
    signal: str,
    category: str,
    impact: str,
    effort: str,
    examples: list[dict[str, Any]],
) -> dict[str, float]:
    sources = row.get("sources") or []
    source_types = {source.get("source") for source in sources}
    confidence = round_float(row.get("confidence"))
    prevalence = round_float(row.get("prevalence"))
    deviation = max(abs(round_float(source.get("deviation"))) for source in sources) if sources else abs(round_float(row.get("deviation")))
    supporting = max(
        [int(source.get("supporting_observations") or 0) for source in sources] + [int(row.get("supporting_observations") or 0)]
    )
    avg_evidence_quality = 0.0
    if examples:
        avg_evidence_quality = sum(round_float(item.get("evidence_quality")) for item in examples) / len(examples)

    evidence_strength = min(1.0, (min(supporting, 80) / 80) * 0.55 + avg_evidence_quality * 0.45)
    industry_relevance = 0.35
    if "industry_baseline" in source_types:
        industry_relevance = 1.0
    elif "top_performer_peer" in source_types:
        industry_relevance = 0.78
    if len(source_types) > 1:
        industry_relevance = min(1.0, industry_relevance + 0.12)

    prevalence_uniqueness = 1.0 - min(1.0, max(0.0, prevalence - 0.35) / 0.65)
    uniqueness_score = min(
        1.0,
        max(0.12, prevalence_uniqueness * 0.45 + min(1.0, deviation * 2.2) * 0.35 + industry_relevance * 0.2),
    )
    generic_risk = generic_risk_for_signal(signal, source_types, prevalence, category)
    effort_value = {"<2 hours": 1.0, "Medium": 0.65, "Major": 0.35}.get(effort, 0.5)
    impact_value = {"High": 1.0, "Medium": 0.65, "Low": 0.35}.get(impact, 0.5)

    value_score = (
        confidence * 0.22
        + impact_value * 0.2
        + effort_value * 0.12
        + evidence_strength * 0.16
        + industry_relevance * 0.18
        + uniqueness_score * 0.12
        - generic_risk * 0.32
    )
    value_score = max(0.0, min(1.0, value_score))
    usefulness_score = max(
        0.0,
        min(1.0, value_score * 0.78 + impact_value * 0.12 + evidence_strength * 0.1 - generic_risk * 0.26),
    )
    return {
        "value_score": round_float(value_score),
        "usefulness_score": round_float(usefulness_score),
        "uniqueness_score": round_float(uniqueness_score),
        "generic_risk": round_float(generic_risk),
        "evidence_strength": round_float(evidence_strength),
        "industry_relevance": round_float(industry_relevance),
    }


def generic_risk_for_signal(
    signal: str,
    source_types: set[str],
    prevalence: float,
    category: str,
) -> float:
    lower = signal.lower()
    generic_fragments = (
        "page_title_present",
        "page_meta_description_present",
        "page_canonical_present",
        "page_open_graph",
        "open_graph_tag:og:title",
        "open_graph_tag:og:description",
        "open_graph_tag:og:image",
        "open_graph_tag:og:url",
        "open_graph_tag:og:type",
        "open_graph_tag:og:site_name",
        "open_graph_tag:og:locale",
        "page_twitter_card_present",
        "page_meta_robots_directives",
        "robots_directive:index",
        "robots_directive:follow",
        "robots_directive:max-",
        "page_h1_count",
        "page_word_count",
        "page_internal_link_count",
    )
    risk = 0.15
    if any(fragment in lower for fragment in generic_fragments):
        risk = 0.72
    if lower.startswith("robots_directive:"):
        risk = 0.9
    if lower == "page_meta_robots_directives":
        risk = 0.84
    if lower.startswith("open_graph_tag:og:"):
        risk = 0.78
    if lower in {"site_llms_txt_present", "site_llms_txt_valid"}:
        risk = 0.22
    if lower.startswith("schema_type:"):
        risk = 0.28
    if "industry_baseline" in source_types:
        risk *= 0.55
    elif "top_performer_peer" in source_types:
        risk *= 0.75
    if prevalence >= 0.85 and category in {"Technical SEO", "Crawlability"}:
        risk = min(1.0, risk + 0.12)
    return round_float(max(0.0, min(1.0, risk)))


def estimate_impact(row: dict[str, Any]) -> str:
    prevalence = float(row.get("prevalence") or 0)
    confidence = float(row.get("confidence") or 0)
    deviation = abs(float(row.get("deviation") or 0))
    if prevalence >= 0.8 or deviation >= 0.35 or (prevalence >= 0.6 and confidence >= 0.75):
        return "High"
    if prevalence >= 0.45 or deviation >= 0.18:
        return "Medium"
    return "Low"


def estimate_effort(signal: str, category: str) -> str:
    lower = signal.lower()
    if any(token in lower for token in ("title", "meta_description", "open_graph", "twitter", "robots_directive", "llms_txt", "canonical")):
        return "<2 hours"
    if any(token in lower for token in ("schema", "jsonld", "breadcrumb", "internal_link", "navigation", "h1", "forms_count")):
        return "Medium"
    if category in {"Architecture", "Programmatic SEO"} or any(token in lower for token in ("page_count_estimate", "sitemap_url_count", "page_type:")):
        return "Major"
    return "Medium"


def priority_from_effort(effort: str) -> str:
    if effort == "<2 hours":
        return "quick_win"
    if effort == "Major":
        return "major_opportunity"
    return "medium_effort"


def recommendation_rank(row: dict[str, Any], impact: str, effort: str) -> float:
    impact_score = {"High": 1.0, "Medium": 0.65, "Low": 0.35}[impact]
    effort_score = {"<2 hours": 0.2, "Medium": 0.45, "Major": 0.75}[effort]
    return round_float(pattern_weight(row) + impact_score - effort_score)


def human_signal(signal: str) -> str:
    text = signal.replace("schema_type:", "schema type: ")
    text = text.replace("open_graph_tag:", "Open Graph tag: ")
    text = text.replace("robots_directive:", "robots directive: ")
    text = text.replace("_", " ")
    text = text.replace(">=", " at least ")
    return " ".join(text.split())


def format_pct(value: Any) -> str:
    try:
        return f"{float(value) * 100:.1f}%"
    except (TypeError, ValueError):
        return "0.0%"


def round_float(value: Any, digits: int = 3) -> float:
    if value is None:
        return 0.0
    try:
        return round(float(value), digits)
    except (TypeError, ValueError):
        return 0.0


def load_json(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default


def unique_examples(examples: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[str, str]] = set()
    result = []
    for item in examples:
        key = (str(item.get("domain", "")), str(item.get("source_url", "")))
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result[:8]


def rows(items: list[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(item) for item in items]
