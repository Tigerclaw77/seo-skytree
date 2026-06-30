from __future__ import annotations

import csv
import json
import math
import re
import sqlite3
import urllib.parse
import urllib.request
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import db
from .crawler import canonical_host, normalize_root_url
from .patterns import (
    build_mining_dataset,
    evidence_samples,
    load_latest_analyzable_runs,
    two_proportion_z_test,
)


DEFAULT_INTELLIGENCE_REPORT = Path("reports/skytree_intelligence.md")
DIRECT_OUTCOME_METRICS = {
    "estimated_organic_traffic",
    "estimated_ranking_keyword_count",
    "referring_domains",
    "domain_authority",
    "authority_score",
}
SUPPORTED_METRICS = DIRECT_OUTCOME_METRICS | {
    "indexed_page_count_estimate",
    "brand_search_demand_proxy",
    "business_size_proxy",
    "domain_age_years",
    "public_search_result_count",
}
METRIC_WEIGHTS = {
    "estimated_organic_traffic": 0.35,
    "estimated_ranking_keyword_count": 0.25,
    "referring_domains": 0.15,
    "domain_authority": 0.10,
    "authority_score": 0.10,
    "indexed_page_count_estimate": 0.08,
    "brand_search_demand_proxy": 0.05,
    "business_size_proxy": 0.03,
    "domain_age_years": 0.03,
    "public_search_result_count": 0.04,
}
LOG_SCALED_METRICS = {
    "estimated_organic_traffic",
    "estimated_ranking_keyword_count",
    "referring_domains",
    "indexed_page_count_estimate",
    "brand_search_demand_proxy",
    "business_size_proxy",
    "public_search_result_count",
}


def run_skytree_intelligence(
    db_path: str | Path = db.DEFAULT_DB_PATH,
    csv_path: str | Path | None = None,
    report_path: str | Path = DEFAULT_INTELLIGENCE_REPORT,
    rdap: bool = False,
    search_counts: bool = False,
    limit: int = 0,
) -> dict[str, Any]:
    conn = db.connect(db_path)
    db.init_db(conn)
    outcome_run_id = str(uuid.uuid4())
    sources = ["skytree_crawl_observations"]
    if csv_path:
        sources.append("manual_csv")
    if rdap:
        sources.append("rdap_domain_metadata")
    if search_counts:
        sources.append("public_search_result_counts")
    conn.execute(
        """
        INSERT INTO outcome_ingestion_runs
        (outcome_run_id, started_at, status, sources_json)
        VALUES (?, ?, 'running', ?)
        """,
        (outcome_run_id, db.utc_now(), json.dumps(sources)),
    )
    conn.commit()

    errors: list[str] = []
    try:
        sites = load_sites(conn, limit)
        metrics_written = ingest_existing_skytree_metrics(conn, outcome_run_id, sites)
        if csv_path:
            metrics_written += ingest_manual_csv(conn, outcome_run_id, Path(csv_path))
        if rdap:
            metrics_written += ingest_rdap_domain_age(conn, outcome_run_id, sites, errors)
        if search_counts:
            metrics_written += ingest_public_search_counts(conn, outcome_run_id, sites, errors)

        profile_count = build_outcome_profiles(conn, outcome_run_id)
        tier_count = classify_performance_tiers(conn, outcome_run_id)
        control_count = build_matched_controls(conn, outcome_run_id)
        pattern_count = compute_outcome_peer_patterns(conn, outcome_run_id)
        conn.execute(
            """
            UPDATE outcome_ingestion_runs
            SET completed_at = ?, status = 'completed', sites_seen = ?,
                metrics_written = ?, error_json = ?
            WHERE outcome_run_id = ?
            """,
            (
                db.utc_now(),
                len(sites),
                metrics_written,
                json.dumps(errors),
                outcome_run_id,
            ),
        )
        conn.commit()
        report_written = write_intelligence_report(conn, outcome_run_id, Path(report_path))
        result = {
            "outcome_run_id": outcome_run_id,
            "sites_seen": len(sites),
            "metrics_written": metrics_written,
            "profiles": profile_count,
            "tiers": tier_count,
            "matched_controls": control_count,
            "outcome_peer_patterns": pattern_count,
            "peer_group_status": peer_group_status_summary(conn, outcome_run_id),
            "report_path": str(report_written),
            "errors": errors,
        }
        conn.close()
        try:
            from .firstvault_exporter import export_intelligence_run

            result["firstvault_sync"] = export_intelligence_run(
                db_path,
                outcome_run_id,
                str(report_written),
            )
        except Exception as exc:
            result["firstvault_sync"] = {
                "status": "failed",
                "last_error": f"{type(exc).__name__}: {exc}",
            }
        return result
    except Exception as exc:
        errors.append(f"{type(exc).__name__}: {exc}")
        conn.execute(
            """
            UPDATE outcome_ingestion_runs
            SET completed_at = ?, status = 'failed', error_json = ?
            WHERE outcome_run_id = ?
            """,
            (db.utc_now(), json.dumps(errors), outcome_run_id),
        )
        conn.commit()
        raise
    finally:
        conn.close()


def load_sites(conn: sqlite3.Connection, limit: int = 0) -> list[dict[str, Any]]:
    sql = """
        SELECT s.site_id, s.domain, s.industry, r.run_id
        FROM sites s
        JOIN site_dataset_memberships m ON m.site_id = s.site_id
        JOIN extraction_runs r ON r.site_id = s.site_id
        WHERE r.status = 'completed'
          AND r.dataset_role = 'observatory'
          AND r.pages_crawled > 0
          AND m.dataset = 'observatory'
          AND m.eligible_for_mining = 1
          AND r.started_at = (
              SELECT MAX(r2.started_at)
              FROM extraction_runs r2
              WHERE r2.site_id = s.site_id
                AND r2.status = 'completed'
                AND r2.dataset_role = 'observatory'
                AND r2.pages_crawled > 0
          )
        ORDER BY s.industry, s.domain
    """
    rows_for_sites = rows(conn.execute(sql).fetchall())
    return rows_for_sites[:limit] if limit else rows_for_sites


def ingest_existing_skytree_metrics(
    conn: sqlite3.Connection,
    outcome_run_id: str,
    sites: list[dict[str, Any]],
) -> int:
    written = 0
    for site in sites:
        best_estimate = latest_numeric_observation(
            conn,
            site["site_id"],
            site["run_id"],
            ["site_sitemap_url_count_estimate", "site_page_count_estimate"],
        )
        if best_estimate:
            written += insert_metric(
                conn,
                outcome_run_id,
                site["site_id"],
                site["domain"],
                "indexed_page_count_estimate",
                best_estimate["value"],
                None,
                source="skytree_sitemap_or_crawl_estimate",
                source_detail=best_estimate["source_detail"],
                confidence=min(0.65, best_estimate["confidence"] * 0.7),
            )
            business_size = math.log1p(max(0.0, best_estimate["value"]))
            written += insert_metric(
                conn,
                outcome_run_id,
                site["site_id"],
                site["domain"],
                "business_size_proxy",
                business_size,
                None,
                source="derived_from_indexed_page_estimate",
                source_detail="log1p(indexed_page_count_estimate); proxy only, not outcome evidence",
                confidence=0.25,
            )
    return written


def latest_numeric_observation(
    conn: sqlite3.Connection,
    site_id: int,
    run_id: str,
    feature_keys: list[str],
) -> dict[str, Any] | None:
    placeholders = ",".join("?" for _ in feature_keys)
    candidates = []
    for row in conn.execute(
        f"""
        SELECT feature_key, feature_value, source_url, extraction_method,
               evidence_quality, confidence, observed_at
        FROM observations
        WHERE site_id = ?
          AND run_id = ?
          AND feature_key IN ({placeholders})
        ORDER BY observed_at DESC
        """,
        [site_id, run_id] + feature_keys,
    ).fetchall():
        value = db.deserialize_value(row["feature_value"])
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            continue
        if numeric <= 0:
            continue
        priority = 1 if row["feature_key"] == "site_sitemap_url_count_estimate" else 0
        candidates.append(
            {
                "value": numeric,
                "confidence": float(row["confidence"]),
                "priority": priority,
                "source_detail": (
                    f"{row['feature_key']} from {row['source_url']} via {row['extraction_method']}"
                ),
            }
        )
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item["priority"], item["confidence"], item["value"]), reverse=True)
    return candidates[0]


def ingest_manual_csv(
    conn: sqlite3.Connection,
    outcome_run_id: str,
    csv_path: Path,
) -> int:
    if not csv_path.exists():
        raise FileNotFoundError(csv_path)
    written = 0
    with csv_path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            domain_value = (row.get("domain") or row.get("site") or "").strip()
            if not domain_value:
                continue
            domain = canonical_host(normalize_root_url(domain_value))
            site_row = conn.execute(
                "SELECT site_id, industry FROM sites WHERE domain = ?",
                (domain,),
            ).fetchone()
            if not site_row:
                site_id = db.get_or_create_site(
                    conn,
                    domain,
                    normalize_root_url(domain),
                    row.get("industry") or "unknown",
                )
            else:
                site_id = int(site_row["site_id"])
            source = (row.get("source") or "manual_csv").strip()
            confidence = clamp_float(row.get("confidence"), 0.75)
            for metric in SUPPORTED_METRICS:
                if metric not in row or row[metric] in {"", None}:
                    continue
                value = parse_metric_value(row[metric])
                written += insert_metric(
                    conn,
                    outcome_run_id,
                    site_id,
                    domain,
                    metric,
                    value if isinstance(value, (int, float)) else None,
                    str(value) if not isinstance(value, (int, float)) else None,
                    source=source,
                    source_detail=f"manual CSV import: {csv_path}",
                    confidence=confidence,
                )
    return written


def ingest_rdap_domain_age(
    conn: sqlite3.Connection,
    outcome_run_id: str,
    sites: list[dict[str, Any]],
    errors: list[str],
) -> int:
    written = 0
    for site in sites:
        try:
            url = f"https://rdap.org/domain/{urllib.parse.quote(site['domain'])}"
            with urllib.request.urlopen(url, timeout=8) as response:
                payload = json.loads(response.read().decode("utf-8", errors="replace"))
            created = rdap_created_at(payload)
            if not created:
                continue
            age_years = max(0.0, (datetime.now(timezone.utc) - created).days / 365.25)
            written += insert_metric(
                conn,
                outcome_run_id,
                site["site_id"],
                site["domain"],
                "domain_age_years",
                age_years,
                None,
                source="rdap_domain_metadata",
                source_detail=url,
                confidence=0.72,
            )
        except Exception as exc:
            errors.append(f"rdap:{site['domain']}:{type(exc).__name__}:{exc}")
    return written


def ingest_public_search_counts(
    conn: sqlite3.Connection,
    outcome_run_id: str,
    sites: list[dict[str, Any]],
    errors: list[str],
) -> int:
    written = 0
    for site in sites:
        try:
            query = urllib.parse.quote(f"site:{site['domain']}")
            url = f"https://www.bing.com/search?q={query}"
            request = urllib.request.Request(url, headers={"User-Agent": "SEO-Skytree-Research/0.1"})
            with urllib.request.urlopen(request, timeout=8) as response:
                html = response.read().decode("utf-8", errors="replace")
            count = parse_search_result_count(html)
            if count is None:
                continue
            written += insert_metric(
                conn,
                outcome_run_id,
                site["site_id"],
                site["domain"],
                "public_search_result_count",
                count,
                None,
                source="public_search_result_count",
                source_detail=f"Bing site: query; unstable public estimate: {url}",
                confidence=0.25,
            )
        except Exception as exc:
            errors.append(f"search_count:{site['domain']}:{type(exc).__name__}:{exc}")
    return written


def rdap_created_at(payload: dict[str, Any]) -> datetime | None:
    for event in payload.get("events", []):
        action = str(event.get("eventAction", "")).lower()
        if action in {"registration", "registered", "domain registration"}:
            date_text = event.get("eventDate")
            if date_text:
                return parse_datetime(str(date_text))
    return None


def parse_datetime(value: str) -> datetime | None:
    try:
        if value.endswith("Z"):
            value = value[:-1] + "+00:00"
        return datetime.fromisoformat(value).astimezone(timezone.utc)
    except ValueError:
        return None


def parse_search_result_count(html: str) -> float | None:
    patterns = [
        r"About ([0-9,]+) results",
        r"([0-9,]+) results",
        r"sb_count[^>]*>(?:About )?([0-9,]+)",
    ]
    for pattern in patterns:
        match = re.search(pattern, html, flags=re.I)
        if match:
            return float(match.group(1).replace(",", ""))
    return None


def parse_metric_value(value: Any) -> float | str:
    if value is None:
        return ""
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "")
    if not text:
        return ""
    try:
        return float(text)
    except ValueError:
        return str(value).strip()


def insert_metric(
    conn: sqlite3.Connection,
    outcome_run_id: str,
    site_id: int,
    domain: str,
    metric_key: str,
    metric_value: float | None,
    metric_text: str | None,
    source: str,
    source_detail: str,
    confidence: float,
) -> int:
    if metric_key not in SUPPORTED_METRICS:
        return 0
    conn.execute(
        """
        INSERT OR REPLACE INTO site_outcome_metrics
        (outcome_run_id, site_id, domain, metric_key, metric_value,
         metric_text, source, source_detail, observed_at, confidence)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            outcome_run_id,
            site_id,
            domain,
            metric_key,
            metric_value,
            metric_text,
            source,
            source_detail[:1000],
            db.utc_now(),
            max(0.0, min(1.0, float(confidence))),
        ),
    )
    conn.commit()
    return 1


def build_outcome_profiles(conn: sqlite3.Connection, outcome_run_id: str) -> int:
    metrics_by_site: dict[int, dict[str, dict[str, Any]]] = defaultdict(dict)
    site_rows: dict[int, dict[str, Any]] = {}
    for row in rows(
        conn.execute(
            """
            SELECT m.*, s.industry
            FROM site_outcome_metrics m
            JOIN sites s ON s.site_id = m.site_id
            WHERE m.outcome_run_id = ?
            ORDER BY m.confidence DESC
            """,
            (outcome_run_id,),
        ).fetchall()
    ):
        site_id = int(row["site_id"])
        site_rows[site_id] = {
            "site_id": site_id,
            "domain": row["domain"],
            "industry": row["industry"],
        }
        key = row["metric_key"]
        if key not in metrics_by_site[site_id]:
            metrics_by_site[site_id][key] = row

    values_by_industry_metric: dict[tuple[str, str], list[float]] = defaultdict(list)
    for site_id, metric_rows in metrics_by_site.items():
        industry = site_rows[site_id]["industry"]
        for key, row in metric_rows.items():
            if row["metric_value"] is not None:
                values_by_industry_metric[(industry, key)].append(float(row["metric_value"]))

    count = 0
    now = db.utc_now()
    for site_id, metric_rows in metrics_by_site.items():
        site = site_rows[site_id]
        score_parts = []
        confidence_parts = []
        source_coverage = Counter()
        has_direct = any(key in DIRECT_OUTCOME_METRICS for key in metric_rows)
        for key, row in metric_rows.items():
            if row["metric_value"] is None:
                continue
            value = float(row["metric_value"])
            normalized = normalize_metric(
                key,
                value,
                values_by_industry_metric.get((site["industry"], key), []),
            )
            weight = METRIC_WEIGHTS.get(key, 0.01)
            score_parts.append((normalized, weight))
            confidence_parts.append((float(row["confidence"]), weight))
            source_coverage[row["source"]] += 1
        total_weight = sum(weight for _, weight in score_parts)
        composite = (
            sum(value * weight for value, weight in score_parts) / total_weight
            if total_weight
            else 0.0
        )
        confidence = (
            sum(value * weight for value, weight in confidence_parts) / total_weight
            if total_weight
            else 0.0
        )
        if not has_direct:
            confidence = min(confidence, 0.35)
        peer_status = peer_group_status(has_direct, confidence)
        metrics_json = {
            key: {
                "value": row["metric_value"],
                "text": row["metric_text"],
                "source": row["source"],
                "confidence": row["confidence"],
            }
            for key, row in metric_rows.items()
        }
        conn.execute(
            """
            INSERT INTO site_outcome_profiles
            (outcome_run_id, site_id, domain, industry, metrics_json,
             source_coverage_json, composite_score, composite_confidence,
             has_direct_outcome_metric, peer_group_status, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                outcome_run_id,
                site_id,
                site["domain"],
                site["industry"],
                json.dumps(metrics_json, sort_keys=True),
                json.dumps(dict(source_coverage), sort_keys=True),
                round(composite, 6),
                round(confidence, 6),
                int(has_direct),
                peer_status,
                now,
            ),
        )
        count += 1
    conn.commit()
    return count


def normalize_metric(metric_key: str, value: float, industry_values: list[float]) -> float:
    if metric_key in {"domain_authority", "authority_score"}:
        return max(0.0, min(1.0, value / 100.0))
    if metric_key == "domain_age_years":
        return max(0.0, min(1.0, value / 30.0))
    transformed = math.log1p(max(0.0, value)) if metric_key in LOG_SCALED_METRICS else value
    if not industry_values:
        return 0.0
    transformed_values = [
        math.log1p(max(0.0, item)) if metric_key in LOG_SCALED_METRICS else item
        for item in industry_values
    ]
    low = min(transformed_values)
    high = max(transformed_values)
    if high <= low:
        return 0.5 if transformed > 0 else 0.0
    return max(0.0, min(1.0, (transformed - low) / (high - low)))


def peer_group_status(has_direct: bool, confidence: float) -> str:
    if has_direct and confidence >= 0.6:
        return "outcome_supported"
    if has_direct:
        return "partial_outcome_data"
    if confidence > 0:
        return "unverified_proxy_only"
    return "missing_outcome_data"


def classify_performance_tiers(conn: sqlite3.Connection, outcome_run_id: str) -> int:
    profiles = rows(
        conn.execute(
            """
            SELECT *
            FROM site_outcome_profiles
            WHERE outcome_run_id = ?
            ORDER BY industry, composite_score
            """,
            (outcome_run_id,),
        ).fetchall()
    )
    by_industry: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for profile in profiles:
        by_industry[profile["industry"]].append(profile)

    now = db.utc_now()
    count = 0
    for industry, industry_profiles in by_industry.items():
        industry_profiles.sort(key=lambda row: (row["composite_score"], row["composite_confidence"]))
        n = len(industry_profiles)
        for index, profile in enumerate(industry_profiles):
            percentile = index / (n - 1) if n > 1 else 1.0
            tier = tier_for_percentile(percentile, profile["composite_confidence"])
            conn.execute(
                """
                INSERT INTO site_performance_tiers
                (outcome_run_id, site_id, domain, industry, tier,
                 industry_percentile, composite_score, composite_confidence,
                 peer_group_status, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    outcome_run_id,
                    profile["site_id"],
                    profile["domain"],
                    industry,
                    tier,
                    round(percentile, 6),
                    profile["composite_score"],
                    profile["composite_confidence"],
                    profile["peer_group_status"],
                    now,
                ),
            )
            count += 1
    conn.commit()
    return count


def tier_for_percentile(percentile: float, confidence: float) -> str:
    if confidence <= 0:
        return "weak / unknown"
    if percentile >= 0.99:
        return "top 1%"
    if percentile >= 0.90:
        return "top 10%"
    if percentile >= 0.60:
        return "above average"
    if percentile >= 0.35:
        return "median"
    return "weak / unknown"


def build_matched_controls(conn: sqlite3.Connection, outcome_run_id: str) -> int:
    industries = [
        row["industry"]
        for row in conn.execute(
            "SELECT DISTINCT industry FROM site_performance_tiers WHERE outcome_run_id = ?",
            (outcome_run_id,),
        ).fetchall()
    ]
    now = db.utc_now()
    count = 0
    for industry in industries:
        rows_for_industry = rows(
            conn.execute(
                """
                SELECT tier, peer_group_status, COUNT(*) AS count
                FROM site_performance_tiers
                WHERE outcome_run_id = ? AND industry = ?
                GROUP BY tier, peer_group_status
                """,
                (outcome_run_id, industry),
            ).fetchall()
        )
        high = sum(row["count"] for row in rows_for_industry if row["tier"] in {"top 1%", "top 10%"})
        median = sum(row["count"] for row in rows_for_industry if row["tier"] == "median")
        weak = sum(row["count"] for row in rows_for_industry if row["tier"] == "weak / unknown")
        statuses = Counter(row["peer_group_status"] for row in rows_for_industry for _ in range(row["count"]))
        status = "outcome_supported" if statuses.get("outcome_supported", 0) >= max(3, high) else "unverified"
        notes = (
            "Outcome-supported matched controls available."
            if status == "outcome_supported"
            else "Matched controls are proxy-only or incomplete; do not treat winner patterns as proven."
        )
        conn.execute(
            """
            INSERT INTO outcome_matched_controls
            (outcome_run_id, industry, high_outcome_sites, median_sites,
             weak_unknown_sites, peer_group_status, notes, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (outcome_run_id, industry, high, median, weak, status, notes, now),
        )
        count += 1
    conn.commit()
    return count


def compute_outcome_peer_patterns(conn: sqlite3.Connection, outcome_run_id: str) -> int:
    latest_runs = load_latest_analyzable_runs(conn)
    if not latest_runs:
        return 0
    dataset = build_mining_dataset(conn, latest_runs)
    tier_rows = rows(
        conn.execute(
            """
            SELECT site_id, industry, tier, peer_group_status
            FROM site_performance_tiers
            WHERE outcome_run_id = ?
            """,
            (outcome_run_id,),
        ).fetchall()
    )
    tier_by_site = {int(row["site_id"]): row for row in tier_rows}
    industries = sorted({row["industry"] for row in tier_rows})
    now = db.utc_now()
    inserted = 0
    for industry in industries:
        industry_site_ids = {
            int(row["site_id"])
            for row in tier_rows
            if row["industry"] == industry
        }
        winner_ids = {
            site_id
            for site_id in industry_site_ids
            if tier_by_site[site_id]["tier"] in {"top 1%", "top 10%", "above average"}
        }
        control_ids = {
            site_id
            for site_id in industry_site_ids
            if tier_by_site[site_id]["tier"] in {"median", "weak / unknown"}
        }
        if len(winner_ids) < 3 or len(control_ids) < 3:
            continue
        status = comparison_status(tier_by_site, winner_ids)
        for signal, signal_site_ids in dataset.signal_sites.items():
            winner_support = len(signal_site_ids & winner_ids)
            control_support = len(signal_site_ids & control_ids)
            if winner_support < 2:
                continue
            winner_prevalence = winner_support / len(winner_ids)
            control_prevalence = control_support / len(control_ids)
            delta = winner_prevalence - control_prevalence
            if delta <= 0.15:
                continue
            z_score, p_value = two_proportion_z_test(
                winner_support,
                len(winner_ids),
                control_support,
                len(control_ids),
            )
            confidence = outcome_pattern_confidence(delta, p_value, len(winner_ids), status)
            conn.execute(
                """
                INSERT INTO outcome_peer_patterns
                (outcome_run_id, feature_key, industry, peer_group_status,
                 winner_tier, control_tier, winner_support, winner_sample_size,
                 control_support, control_sample_size, winner_prevalence,
                 control_prevalence, delta, z_score, p_value, confidence,
                 evidence_sample_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    outcome_run_id,
                    signal,
                    industry,
                    status,
                    "top 10% / above average",
                    "median / weak unknown",
                    winner_support,
                    len(winner_ids),
                    control_support,
                    len(control_ids),
                    winner_prevalence,
                    control_prevalence,
                    delta,
                    z_score,
                    p_value,
                    confidence,
                    json.dumps(evidence_samples(conn, signal, industry, 5), sort_keys=True),
                    now,
                ),
            )
            inserted += 1
    conn.commit()
    return inserted


def comparison_status(tier_by_site: dict[int, dict[str, Any]], winner_ids: set[int]) -> str:
    statuses = Counter(tier_by_site[site_id]["peer_group_status"] for site_id in winner_ids)
    if statuses.get("outcome_supported", 0) >= max(3, round(len(winner_ids) * 0.6)):
        return "outcome_supported"
    if statuses.get("partial_outcome_data", 0) + statuses.get("outcome_supported", 0) >= max(3, round(len(winner_ids) * 0.6)):
        return "partial_outcome_data"
    return "unverified_proxy_only"


def outcome_pattern_confidence(delta: float, p_value: float, winner_n: int, status: str) -> float:
    base = min(1.0, 0.25 + min(0.35, delta) + min(0.2, winner_n / 50))
    if p_value <= 0.01:
        base += 0.15
    elif p_value <= 0.05:
        base += 0.08
    status_cap = {
        "outcome_supported": 1.0,
        "partial_outcome_data": 0.72,
        "unverified_proxy_only": 0.45,
    }.get(status, 0.35)
    return round(max(0.0, min(status_cap, base)), 3)


def write_intelligence_report(
    conn: sqlite3.Connection,
    outcome_run_id: str,
    report_path: Path,
) -> Path:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    run = conn.execute(
        "SELECT * FROM outcome_ingestion_runs WHERE outcome_run_id = ?",
        (outcome_run_id,),
    ).fetchone()
    coverage = outcome_coverage(conn, outcome_run_id)
    source_confidence = confidence_by_source(conn, outcome_run_id)
    tier_counts = tier_summary(conn, outcome_run_id)
    controls = rows(
        conn.execute(
            """
            SELECT industry, high_outcome_sites, median_sites,
                   weak_unknown_sites, peer_group_status, notes
            FROM outcome_matched_controls
            WHERE outcome_run_id = ?
            ORDER BY industry
            """,
            (outcome_run_id,),
        ).fetchall()
    )
    strongest = rows(
        conn.execute(
            """
            SELECT feature_key, industry, peer_group_status, winner_support,
                   winner_sample_size, control_support, control_sample_size,
                   ROUND(winner_prevalence, 3) AS winner_prevalence,
                   ROUND(control_prevalence, 3) AS control_prevalence,
                   ROUND(delta, 3) AS delta,
                   ROUND(p_value, 6) AS p_value,
                   ROUND(confidence, 3) AS confidence
            FROM outcome_peer_patterns
            WHERE outcome_run_id = ?
            ORDER BY CASE peer_group_status
                       WHEN 'outcome_supported' THEN 0
                       WHEN 'partial_outcome_data' THEN 1
                       ELSE 2
                     END,
                     confidence DESC, delta DESC
            LIMIT 50
            """,
            (outcome_run_id,),
        ).fetchall()
    )
    overvalued = previously_overvalued_patterns(conn, outcome_run_id)
    status_summary = peer_group_status_summary(conn, outcome_run_id)

    lines = [
        "# Skytree Intelligence",
        "",
        f"Outcome run: `{outcome_run_id}`",
        f"Generated: {db.utc_now()}",
        "",
        "## Summary",
        "",
        f"- Sites seen: {run['sites_seen'] if run else 0}",
        f"- Outcome metrics written: {run['metrics_written'] if run else 0}",
        f"- Peer group status: {status_summary}",
        "",
        "Skytree Intelligence does not create client-facing recommendations. It separates outcome-supported peer analysis from the older research-rich peer proxy.",
        "",
        "## Outcome Data Coverage",
        "",
        markdown_table(coverage, ["metric_key", "sites", "avg_confidence", "sources"]),
        "",
        "## Confidence By Source",
        "",
        markdown_table(source_confidence, ["source", "metrics", "avg_confidence"]),
        "",
        "## Performance Tiers",
        "",
        markdown_table(tier_counts, ["industry", "tier", "peer_group_status", "sites"]),
        "",
        "## Matched Controls",
        "",
        markdown_table(controls, ["industry", "high_outcome_sites", "median_sites", "weak_unknown_sites", "peer_group_status", "notes"]),
        "",
        "## Strongest Winner-Associated Patterns",
        "",
        "Rows with `peer_group_status = unverified_proxy_only` are not proven search-winner signals; they are proxy-only candidates awaiting direct outcome data.",
        "",
    ]
    if strongest:
        lines.append(markdown_table(strongest, [
            "feature_key",
            "industry",
            "peer_group_status",
            "winner_support",
            "winner_sample_size",
            "control_support",
            "control_sample_size",
            "winner_prevalence",
            "control_prevalence",
            "delta",
            "confidence",
        ]))
    else:
        lines.append("- No outcome-supported winner patterns were computed. This is expected when only proxy metrics are available.")

    lines.extend(
        [
            "",
            "## Patterns Previously Overvalued",
            "",
            markdown_table(overvalued, ["pattern", "reason"]),
            "",
            "## Remaining Biases",
            "",
            "- Most current outcome data is proxy-only because no paid traffic, keyword, backlink, or authority exports have been imported.",
            "- Indexed page estimates and sitemap counts are scale proxies, not proof of organic search performance.",
            "- Public search result counts are optional and low-confidence because search engines expose unstable approximations.",
            "- RDAP domain age, when used, is a maturity proxy and not a ranking outcome.",
            "- Manual CSV import is required before Skytree can identify true outcome-supported winners.",
            "- Existing recommendations should remain gated; do not use outcome peer patterns for client recommendations until direct outcome coverage improves.",
            "",
            "## Manual CSV Import Format",
            "",
            "Supported columns: `domain`, `industry`, `source`, `confidence`, `estimated_organic_traffic`, `estimated_ranking_keyword_count`, `referring_domains`, `domain_authority`, `authority_score`, `indexed_page_count_estimate`, `brand_search_demand_proxy`, `business_size_proxy`, `domain_age_years`.",
        ]
    )
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report_path


def outcome_coverage(conn: sqlite3.Connection, outcome_run_id: str) -> list[dict[str, Any]]:
    result = []
    for row in rows(
        conn.execute(
            """
            SELECT metric_key, COUNT(DISTINCT site_id) AS sites,
                   ROUND(AVG(confidence), 3) AS avg_confidence
            FROM site_outcome_metrics
            WHERE outcome_run_id = ?
            GROUP BY metric_key
            ORDER BY sites DESC, metric_key
            """,
            (outcome_run_id,),
        ).fetchall()
    ):
        sources = [
            source_row["source"]
            for source_row in conn.execute(
                """
                SELECT DISTINCT source
                FROM site_outcome_metrics
                WHERE outcome_run_id = ? AND metric_key = ?
                ORDER BY source
                """,
                (outcome_run_id, row["metric_key"]),
            ).fetchall()
        ]
        row["sources"] = ", ".join(sources)
        result.append(row)
    for metric in sorted(SUPPORTED_METRICS - {row["metric_key"] for row in result}):
        result.append({"metric_key": metric, "sites": 0, "avg_confidence": 0, "sources": ""})
    return result


def confidence_by_source(conn: sqlite3.Connection, outcome_run_id: str) -> list[dict[str, Any]]:
    return rows(
        conn.execute(
            """
            SELECT source, COUNT(*) AS metrics,
                   ROUND(AVG(confidence), 3) AS avg_confidence
            FROM site_outcome_metrics
            WHERE outcome_run_id = ?
            GROUP BY source
            ORDER BY metrics DESC
            """,
            (outcome_run_id,),
        ).fetchall()
    )


def tier_summary(conn: sqlite3.Connection, outcome_run_id: str) -> list[dict[str, Any]]:
    return rows(
        conn.execute(
            """
            SELECT industry, tier, peer_group_status, COUNT(*) AS sites
            FROM site_performance_tiers
            WHERE outcome_run_id = ?
            GROUP BY industry, tier, peer_group_status
            ORDER BY industry,
                     CASE tier
                       WHEN 'top 1%' THEN 0
                       WHEN 'top 10%' THEN 1
                       WHEN 'above average' THEN 2
                       WHEN 'median' THEN 3
                       ELSE 4
                     END
            """,
            (outcome_run_id,),
        ).fetchall()
    )


def previously_overvalued_patterns(
    conn: sqlite3.Connection,
    outcome_run_id: str,
) -> list[dict[str, str]]:
    rows_for_report = []
    for row in rows(
        conn.execute(
            """
            SELECT missing_pattern, category, frequency, avg_generic_risk, reason
            FROM recommendation_analytics
            WHERE batch_id = (
                SELECT batch_id
                FROM observatory_validation_batches
                ORDER BY started_at DESC
                LIMIT 1
            )
              AND classification = 'remove'
            ORDER BY frequency DESC, avg_generic_risk DESC
            LIMIT 20
            """
        ).fetchall()
    ):
        rows_for_report.append(
            {
                "pattern": row["missing_pattern"],
                "reason": f"Red-team removal candidate: {row['reason']}",
            }
        )
    supported = {
        row["feature_key"]
        for row in conn.execute(
            """
            SELECT DISTINCT feature_key
            FROM outcome_peer_patterns
            WHERE outcome_run_id = ? AND peer_group_status = 'outcome_supported'
            """,
            (outcome_run_id,),
        ).fetchall()
    }
    for row in rows(
        conn.execute(
            """
            SELECT feature_key, delta, confidence
            FROM top_performer_patterns
            ORDER BY delta DESC
            LIMIT 20
            """
        ).fetchall()
    ):
        if row["feature_key"] not in supported:
            rows_for_report.append(
                {
                    "pattern": row["feature_key"],
                    "reason": "Previously research-rich peer pattern; no outcome-supported confirmation in this run.",
                }
            )
    return rows_for_report[:40] or [{"pattern": "none", "reason": "No overvalued patterns detected."}]


def peer_group_status_summary(conn: sqlite3.Connection, outcome_run_id: str) -> dict[str, int]:
    return {
        row["peer_group_status"]: row["count"]
        for row in conn.execute(
            """
            SELECT peer_group_status, COUNT(*) AS count
            FROM site_outcome_profiles
            WHERE outcome_run_id = ?
            GROUP BY peer_group_status
            """,
            (outcome_run_id,),
        ).fetchall()
    }


def markdown_table(rows_for_table: list[dict[str, Any]], headers: list[str]) -> str:
    if not rows_for_table:
        return "- None."
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows_for_table:
        values = [str(row.get(header, "")).replace("\n", " ") for header in headers]
        lines.append("| " + " | ".join(values) + " |")
    return "\n".join(lines)


def clamp_float(value: Any, default: float) -> float:
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return default


def rows(items: list[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(item) for item in items]
