from __future__ import annotations

import csv
import hashlib
import json
import math
import sqlite3
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import db
from .crawler import canonical_host, normalize_root_url


DIRECT_OUTCOME_METRICS = {
    "estimated_organic_traffic",
    "estimated_ranking_keyword_count",
    "referring_domains",
    "domain_authority",
    "authority_score",
}
PROXY_METRICS = {
    "indexed_page_count_estimate",
    "business_size_proxy",
    "brand_search_demand_proxy",
    "public_search_result_count",
    "domain_age_years",
}
SUPPORTED_OUTCOME_METRICS = DIRECT_OUTCOME_METRICS | PROXY_METRICS
IMPORTED_SOURCE_HINTS = {
    "ahrefs",
    "semrush",
    "search_console",
    "gsc",
    "traffic_dataset",
    "ranking_dataset",
    "manual_csv",
    "csv",
    "import",
}
MINING_REFUSAL_MESSAGE = (
    "Insufficient Observatory quality to generate statistically trustworthy conclusions."
)
MINING_QUALITY_THRESHOLDS = {
    "min_verified_members": 30,
    "min_direct_outcome_members": 20,
    "min_industries_with_verified": 3,
    "min_verified_per_industry": 3,
}
DEFAULT_HEALTH_REPORT = Path("reports/observatory_health.md")


def stable_id(kind: str, *parts: object) -> str:
    raw = ":".join(str(part).strip().lower() for part in parts)
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"skytree:{kind}:{raw}"))


def short_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:24]


def clamp_confidence(value: object, default: float = 0.5) -> float:
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return default


def parse_metric_value(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def parse_observed_at(value: object | None = None) -> str:
    text = str(value or "").strip()
    if not text:
        return db.utc_now()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc).replace(microsecond=0).isoformat()
    except ValueError:
        return db.utc_now()


def ensure_candidate_source(
    conn: sqlite3.Connection,
    name: str,
    source_type: str,
    description: str = "",
    source_url: str = "",
    trust_level: str = "unverified",
    metadata: dict[str, Any] | None = None,
) -> str:
    now = db.utc_now()
    clean_name = name.strip() or "manual"
    clean_type = source_type.strip() or "manual"
    source_id = stable_id("candidate-source", clean_type, clean_name)
    conn.execute(
        """
        INSERT INTO candidate_sources
        (source_id, name, source_type, description, source_url, trust_level,
         metadata_json, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(name, source_type)
        DO UPDATE SET description = COALESCE(NULLIF(excluded.description, ''), candidate_sources.description),
                      source_url = COALESCE(NULLIF(excluded.source_url, ''), candidate_sources.source_url),
                      trust_level = excluded.trust_level,
                      metadata_json = excluded.metadata_json,
                      updated_at = excluded.updated_at
        """,
        (
            source_id,
            clean_name,
            clean_type,
            description,
            source_url,
            trust_level,
            json.dumps(metadata or {}, sort_keys=True),
            now,
            now,
        ),
    )
    row = conn.execute(
        "SELECT source_id FROM candidate_sources WHERE name = ? AND source_type = ?",
        (clean_name, clean_type),
    ).fetchone()
    conn.commit()
    return str(row["source_id"] if row else source_id)


def upsert_candidate(
    conn: sqlite3.Connection,
    domain: str,
    industry: str,
    source_name: str,
    source_type: str,
    discovery_method: str = "manual_import",
    discovery_reason: str = "Candidate awaiting Observatory evidence review.",
    source_url: str = "",
    geography: str = "",
    business_size: str = "",
    website_type: str = "",
    notes: str = "",
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    canonical = canonical_host(normalize_root_url(domain))
    root_url = normalize_root_url(canonical)
    clean_industry = industry.strip() or "unknown"
    site_id = db.get_or_create_site(conn, canonical, root_url, clean_industry)
    source_id = ensure_candidate_source(
        conn,
        source_name,
        source_type,
        source_url=source_url,
        metadata={"discovery_method": discovery_method},
    )
    candidate_id = stable_id("candidate", canonical)
    now = db.utc_now()
    conn.execute(
        """
        INSERT INTO observatory_candidates
        (candidate_id, site_id, domain, industry, status, discovery_source_id,
         discovery_source, discovery_method, discovery_reason, geography,
         business_size, website_type, notes, metadata_json, discovered_at, updated_at)
        VALUES (?, ?, ?, ?, 'candidate', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(site_id)
        DO UPDATE SET industry = excluded.industry,
                      discovery_source_id = excluded.discovery_source_id,
                      discovery_source = excluded.discovery_source,
                      discovery_method = excluded.discovery_method,
                      discovery_reason = excluded.discovery_reason,
                      geography = COALESCE(NULLIF(excluded.geography, ''), observatory_candidates.geography),
                      business_size = COALESCE(NULLIF(excluded.business_size, ''), observatory_candidates.business_size),
                      website_type = COALESCE(NULLIF(excluded.website_type, ''), observatory_candidates.website_type),
                      notes = COALESCE(NULLIF(excluded.notes, ''), observatory_candidates.notes),
                      metadata_json = excluded.metadata_json,
                      updated_at = excluded.updated_at
        """,
        (
            candidate_id,
            site_id,
            canonical,
            clean_industry,
            source_id,
            source_name,
            discovery_method,
            discovery_reason,
            geography,
            business_size,
            website_type,
            notes,
            json.dumps(metadata or {}, sort_keys=True),
            now,
            now,
        ),
    )
    db.mark_observatory_candidate(
        conn,
        site_id,
        reason=discovery_reason,
        source=source_name,
    )
    conn.execute(
        """
        UPDATE extraction_runs
        SET dataset_role = 'candidate'
        WHERE site_id = ?
          AND dataset_role = 'observatory'
          AND site_id NOT IN (
              SELECT site_id
              FROM site_dataset_memberships
              WHERE dataset = 'observatory' AND eligible_for_mining = 1
          )
        """,
        (site_id,),
    )
    conn.commit()
    return {
        "candidate_id": candidate_id,
        "site_id": site_id,
        "domain": canonical,
        "industry": clean_industry,
        "status": "candidate",
    }


def import_candidate_csv(
    db_path: str | Path,
    csv_path: str | Path,
    source_name: str = "user_curated_csv",
    source_type: str = "csv_import",
    default_industry: str = "unknown",
    dry_run: bool = False,
) -> dict[str, Any]:
    path = Path(csv_path)
    rows_seen = 0
    imported = 0
    planned: list[dict[str, Any]] = []
    conn = db.connect(db_path)
    db.init_db(conn)
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            rows_seen += 1
            domain = (row.get("domain") or row.get("site") or row.get("url") or "").strip()
            if not domain:
                continue
            industry = (row.get("industry") or default_industry).strip() or "unknown"
            row_source_name = (row.get("source_name") or row.get("source") or source_name).strip()
            row_source_type = (row.get("source_type") or source_type).strip()
            payload = {
                "domain": canonical_host(normalize_root_url(domain)),
                "industry": industry,
                "source_name": row_source_name,
                "source_type": row_source_type,
                "discovery_method": row.get("discovery_method") or "csv_import",
                "discovery_reason": row.get("reason") or row.get("discovery_reason") or "Imported candidate awaiting evidence review.",
                "source_url": row.get("source_url") or "",
                "geography": row.get("geography") or "",
                "business_size": row.get("business_size") or "",
                "website_type": row.get("website_type") or "",
                "notes": row.get("notes") or "",
            }
            if dry_run:
                planned.append(payload)
                continue
            upsert_candidate(conn, **payload)
            imported += 1
    conn.close()
    return {
        "csv_path": str(path),
        "rows_seen": rows_seen,
        "imported_candidates": imported,
        "dry_run": dry_run,
        "planned": planned[:100],
    }


def add_candidate(
    db_path: str | Path,
    domain: str,
    industry: str,
    source_name: str,
    source_type: str,
    reason: str,
    geography: str = "",
    business_size: str = "",
    website_type: str = "",
    notes: str = "",
) -> dict[str, Any]:
    conn = db.connect(db_path)
    db.init_db(conn)
    result = upsert_candidate(
        conn,
        domain,
        industry,
        source_name,
        source_type,
        discovery_method="manual_add",
        discovery_reason=reason,
        geography=geography,
        business_size=business_size,
        website_type=website_type,
        notes=notes,
    )
    conn.close()
    return result


def evidence_record_id(
    domain: str,
    metric_key: str,
    source: str,
    source_url: str,
    collection_method: str,
    observed_at: str,
    metric_value: float | None,
    metric_text: str | None,
) -> str:
    payload = json.dumps(
        {
            "domain": domain,
            "metric_key": metric_key,
            "source": source,
            "source_url": source_url,
            "collection_method": collection_method,
            "observed_at": observed_at,
            "metric_value": metric_value,
            "metric_text": metric_text,
        },
        sort_keys=True,
    )
    return stable_id("candidate-evidence", short_hash(payload))


def insert_candidate_evidence(
    conn: sqlite3.Connection,
    site_id: int,
    domain: str,
    industry: str,
    evidence_type: str,
    metric_key: str,
    metric_value: float | None,
    metric_text: str | None,
    source: str,
    source_url: str,
    collection_method: str,
    confidence: float,
    observed_at: str,
    evidence: dict[str, Any] | None = None,
) -> str:
    candidate_row = conn.execute(
        "SELECT candidate_id FROM observatory_candidates WHERE site_id = ?",
        (site_id,),
    ).fetchone()
    candidate_id = str(candidate_row["candidate_id"]) if candidate_row else stable_id("candidate", domain)
    record_id = evidence_record_id(
        domain,
        metric_key,
        source,
        source_url,
        collection_method,
        observed_at,
        metric_value,
        metric_text,
    )
    now = db.utc_now()
    conn.execute(
        """
        INSERT INTO candidate_evidence
        (evidence_record_id, site_id, candidate_id, domain, industry, evidence_type,
         metric_key, metric_value, metric_text, source, source_url, collection_method,
         confidence, observed_at, evidence_json, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(evidence_record_id)
        DO UPDATE SET metric_value = excluded.metric_value,
                      metric_text = excluded.metric_text,
                      confidence = excluded.confidence,
                      evidence_json = excluded.evidence_json,
                      updated_at = excluded.updated_at
        """,
        (
            record_id,
            site_id,
            candidate_id,
            domain,
            industry,
            evidence_type,
            metric_key,
            metric_value,
            metric_text,
            source,
            source_url,
            collection_method,
            confidence,
            observed_at,
            json.dumps(evidence or {}, sort_keys=True),
            now,
            now,
        ),
    )
    return record_id


def import_evidence_csv(
    db_path: str | Path,
    csv_path: str | Path,
    default_source: str = "manual_csv",
    dry_run: bool = False,
) -> dict[str, Any]:
    path = Path(csv_path)
    rows_seen = 0
    evidence_written = 0
    metrics_written = 0
    planned: list[dict[str, Any]] = []
    conn = db.connect(db_path)
    db.init_db(conn)
    outcome_run_id = str(uuid.uuid4())
    if not dry_run:
        conn.execute(
            """
            INSERT INTO outcome_ingestion_runs
            (outcome_run_id, started_at, status, sources_json)
            VALUES (?, ?, 'running', ?)
            """,
            (outcome_run_id, db.utc_now(), json.dumps([default_source, str(path)])),
        )
        conn.commit()
    try:
        with path.open(newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            for row in reader:
                rows_seen += 1
                domain_value = (row.get("domain") or row.get("site") or "").strip()
                if not domain_value:
                    continue
                domain = canonical_host(normalize_root_url(domain_value))
                industry = (row.get("industry") or "unknown").strip() or "unknown"
                site_row = conn.execute(
                    "SELECT site_id, industry FROM sites WHERE domain = ?",
                    (domain,),
                ).fetchone()
                if site_row:
                    site_id = int(site_row["site_id"])
                    if not industry or industry == "unknown":
                        industry = str(site_row["industry"])
                else:
                    candidate = upsert_candidate(
                        conn,
                        domain,
                        industry,
                        source_name=default_source,
                        source_type="evidence_import",
                        discovery_method="evidence_csv_import",
                        discovery_reason="Candidate created from imported evidence.",
                    )
                    site_id = int(candidate["site_id"])
                source = (row.get("source") or default_source).strip()
                source_url = (row.get("source_url") or "").strip()
                collection_method = (row.get("collection_method") or "csv_import").strip()
                confidence = clamp_confidence(row.get("confidence"), 0.75)
                observed_at = parse_observed_at(row.get("observed_at") or row.get("timestamp"))
                metric_keys = evidence_metric_keys(row)
                for metric_key in metric_keys:
                    metric_value = parse_metric_value(row.get(metric_key) or row.get("metric_value"))
                    metric_text = None if metric_value is not None else (row.get(metric_key) or row.get("metric_text") or "")
                    evidence_type = (
                        "direct_outcome_metric"
                        if metric_key in DIRECT_OUTCOME_METRICS
                        else "proxy_metric"
                        if metric_key in PROXY_METRICS
                        else (row.get("evidence_type") or "manual_evidence")
                    )
                    payload = {
                        "domain": domain,
                        "industry": industry,
                        "metric_key": metric_key,
                        "source": source,
                        "confidence": confidence,
                        "collection_method": collection_method,
                    }
                    if dry_run:
                        planned.append(payload)
                        continue
                    insert_candidate_evidence(
                        conn,
                        site_id,
                        domain,
                        industry,
                        evidence_type,
                        metric_key,
                        metric_value,
                        metric_text,
                        source,
                        source_url,
                        collection_method,
                        confidence,
                        observed_at,
                        {"csv_path": str(path), "raw_row": row},
                    )
                    evidence_written += 1
                    if metric_key in SUPPORTED_OUTCOME_METRICS:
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
                                f"observatory evidence CSV import: {path}",
                                observed_at,
                                confidence,
                            ),
                        )
                        metrics_written += 1
        if not dry_run:
            conn.execute(
                """
                UPDATE outcome_ingestion_runs
                SET completed_at = ?, status = 'completed', sites_seen = ?,
                    metrics_written = ?, error_json = '[]'
                WHERE outcome_run_id = ?
                """,
                (db.utc_now(), rows_seen, metrics_written, outcome_run_id),
            )
            conn.commit()
    except Exception as exc:
        if not dry_run:
            conn.execute(
                """
                UPDATE outcome_ingestion_runs
                SET completed_at = ?, status = 'failed', error_json = ?
                WHERE outcome_run_id = ?
                """,
                (db.utc_now(), json.dumps([f"{type(exc).__name__}: {exc}"]), outcome_run_id),
            )
            conn.commit()
        raise
    finally:
        conn.close()
    return {
        "csv_path": str(path),
        "rows_seen": rows_seen,
        "evidence_written": evidence_written,
        "outcome_metrics_written": metrics_written,
        "outcome_run_id": None if dry_run else outcome_run_id,
        "dry_run": dry_run,
        "planned": planned[:100],
    }


def evidence_metric_keys(row: dict[str, str]) -> list[str]:
    explicit = (row.get("metric_key") or "").strip()
    if explicit:
        return [explicit]
    keys = [key for key in SUPPORTED_OUTCOME_METRICS if row.get(key) not in {"", None}]
    if keys:
        return sorted(keys)
    evidence_type = (row.get("evidence_type") or "").strip()
    return [evidence_type] if evidence_type else ["manual_note"]


def collect_existing_candidate_evidence(
    db_path: str | Path,
    limit: int = 0,
) -> dict[str, Any]:
    conn = db.connect(db_path)
    db.init_db(conn)
    candidates = conn.execute(
        """
        SELECT c.candidate_id, c.site_id, c.domain, c.industry
        FROM observatory_candidates c
        JOIN site_dataset_memberships m ON m.site_id = c.site_id
        WHERE m.dataset = 'candidate'
        ORDER BY c.updated_at DESC
        """
    ).fetchall()
    if limit:
        candidates = candidates[:limit]
    written = 0
    for candidate in candidates:
        written += collect_site_outcome_metrics(conn, candidate)
        written += collect_site_observation_metrics(conn, candidate)
        status = candidate_status_from_evidence(conn, int(candidate["site_id"]))
        conn.execute(
            "UPDATE observatory_candidates SET status = ?, updated_at = ? WHERE site_id = ?",
            (status, db.utc_now(), candidate["site_id"]),
        )
        conn.execute(
            """
            UPDATE site_dataset_memberships
            SET status = ?, updated_at = ?
            WHERE site_id = ? AND dataset = 'candidate' AND eligible_for_mining = 0
            """,
            (status, db.utc_now(), candidate["site_id"]),
        )
    conn.commit()
    conn.close()
    return {
        "candidates_seen": len(candidates),
        "evidence_written": written,
    }


def collect_site_outcome_metrics(conn: sqlite3.Connection, candidate: sqlite3.Row) -> int:
    written = 0
    for row in conn.execute(
        """
        SELECT *
        FROM site_outcome_metrics
        WHERE site_id = ?
        ORDER BY observed_at DESC
        """,
        (candidate["site_id"],),
    ).fetchall():
        metric_key = row["metric_key"]
        evidence_type = (
            "direct_outcome_metric"
            if metric_key in DIRECT_OUTCOME_METRICS
            else "proxy_metric"
            if metric_key in PROXY_METRICS
            else "outcome_metric"
        )
        insert_candidate_evidence(
            conn,
            int(candidate["site_id"]),
            str(candidate["domain"]),
            str(candidate["industry"]),
            evidence_type,
            metric_key,
            row["metric_value"],
            row["metric_text"],
            row["source"],
            "",
            "site_outcome_metrics_backfill",
            float(row["confidence"]),
            row["observed_at"],
            {"source_detail": row["source_detail"], "outcome_run_id": row["outcome_run_id"]},
        )
        written += 1
    return written


def collect_site_observation_metrics(conn: sqlite3.Connection, candidate: sqlite3.Row) -> int:
    written = 0
    observation_keys = {
        "site_sitemap_url_count_estimate": "indexed_page_count_estimate",
        "site_page_count_estimate": "indexed_page_count_estimate",
    }
    for row in conn.execute(
        f"""
        SELECT feature_key, feature_value, value_type, source_url, extraction_method,
               confidence, observed_at
        FROM observations
        WHERE site_id = ?
          AND feature_key IN ({','.join('?' for _ in observation_keys)})
        ORDER BY observed_at DESC
        """,
        [candidate["site_id"]] + list(observation_keys),
    ).fetchall():
        value = db.deserialize_value(row["feature_value"])
        metric_value = parse_metric_value(value)
        if metric_value is None:
            continue
        insert_candidate_evidence(
            conn,
            int(candidate["site_id"]),
            str(candidate["domain"]),
            str(candidate["industry"]),
            "proxy_metric",
            observation_keys[row["feature_key"]],
            metric_value,
            None,
            "skytree_observation",
            row["source_url"],
            row["extraction_method"],
            min(0.65, float(row["confidence"]) * 0.7),
            row["observed_at"],
            {"feature_key": row["feature_key"], "value_type": row["value_type"]},
        )
        written += 1
    return written


def candidate_status_from_evidence(conn: sqlite3.Connection, site_id: int) -> str:
    summary = evidence_summary(conn, site_id)
    if summary["direct_outcome_metric_count"]:
        return "outcome_evidence_pending_review"
    if summary["manual_evidence_count"]:
        return "manual_evidence_pending_review"
    if summary["proxy_metric_count"]:
        return "proxy_only"
    return "candidate"


def evidence_summary(conn: sqlite3.Connection, site_id: int) -> dict[str, Any]:
    rows = conn.execute(
        """
        SELECT evidence_type, metric_key, source, confidence, observed_at
        FROM candidate_evidence
        WHERE site_id = ?
        """,
        (site_id,),
    ).fetchall()
    direct = [row for row in rows if row["metric_key"] in DIRECT_OUTCOME_METRICS]
    proxy = [row for row in rows if row["metric_key"] in PROXY_METRICS or row["evidence_type"] == "proxy_metric"]
    manual = [
        row
        for row in rows
        if "manual" in str(row["evidence_type"]).lower()
        or "manual" in str(row["source"]).lower()
    ]
    imported = [
        row
        for row in rows
        if any(hint in str(row["source"]).lower() for hint in IMPORTED_SOURCE_HINTS)
    ]
    confidences = [float(row["confidence"]) for row in rows]
    direct_confidences = [float(row["confidence"]) for row in direct]
    latest = max((str(row["observed_at"]) for row in rows), default="")
    return {
        "evidence_count": len(rows),
        "direct_outcome_metric_count": len(direct),
        "proxy_metric_count": len(proxy),
        "manual_evidence_count": len(manual),
        "imported_evidence_count": len(imported),
        "metric_keys": sorted({str(row["metric_key"]) for row in rows if row["metric_key"]}),
        "sources": sorted({str(row["source"]) for row in rows if row["source"]}),
        "avg_confidence": round(sum(confidences) / len(confidences), 3) if confidences else 0.0,
        "direct_avg_confidence": (
            round(sum(direct_confidences) / len(direct_confidences), 3)
            if direct_confidences
            else 0.0
        ),
        "latest_evidence_at": latest,
    }


def evaluate_admissions(
    db_path: str | Path,
    limit: int = 0,
) -> dict[str, Any]:
    conn = db.connect(db_path)
    db.init_db(conn)
    candidates = conn.execute(
        """
        SELECT c.*
        FROM observatory_candidates c
        JOIN site_dataset_memberships m ON m.site_id = c.site_id
        WHERE m.dataset = 'candidate'
        ORDER BY c.updated_at DESC, c.domain
        """
    ).fetchall()
    if limit:
        candidates = candidates[:limit]
    inserted = 0
    recommendations = Counter()
    for candidate in candidates:
        summary = evidence_summary(conn, int(candidate["site_id"]))
        recommendation, confidence = admission_recommendation(summary)
        recommendations[recommendation] += 1
        admission_id = str(uuid.uuid4())
        now = db.utc_now()
        conn.execute(
            """
            INSERT INTO observatory_admissions
            (admission_id, candidate_id, site_id, domain, industry,
             evidence_summary_json, confidence, admission_recommendation,
             human_review_status, decision, admission_reason, reviewer,
             eligible_for_mining, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', 'pending', '', '', 0, ?, ?)
            """,
            (
                admission_id,
                candidate["candidate_id"],
                candidate["site_id"],
                candidate["domain"],
                candidate["industry"],
                json.dumps(summary, sort_keys=True),
                confidence,
                recommendation,
                now,
                now,
            ),
        )
        if recommendation.startswith("recommend_admit"):
            status = "pending_review"
        elif recommendation == "needs_direct_outcome_evidence":
            status = "proxy_only"
        else:
            status = "candidate"
        conn.execute(
            "UPDATE observatory_candidates SET status = ?, updated_at = ? WHERE candidate_id = ?",
            (status, now, candidate["candidate_id"]),
        )
        conn.execute(
            """
            UPDATE site_dataset_memberships
            SET status = ?, updated_at = ?
            WHERE site_id = ? AND dataset = 'candidate'
            """,
            (status, now, candidate["site_id"]),
        )
        inserted += 1
    conn.commit()
    conn.close()
    return {
        "candidates_evaluated": len(candidates),
        "admission_reviews_created": inserted,
        "recommendations": dict(sorted(recommendations.items())),
    }


def admission_recommendation(summary: dict[str, Any]) -> tuple[str, float]:
    if summary["direct_outcome_metric_count"] and summary["direct_avg_confidence"] >= 0.6:
        return "recommend_admit_outcome_supported_pending_human_review", summary["direct_avg_confidence"]
    if summary["direct_outcome_metric_count"]:
        return "direct_outcome_evidence_needs_verification", min(0.59, summary["direct_avg_confidence"])
    if summary["manual_evidence_count"] and summary["avg_confidence"] >= 0.8:
        return "recommend_admit_manual_selection_pending_human_review", min(0.85, summary["avg_confidence"])
    if summary["proxy_metric_count"]:
        return "needs_direct_outcome_evidence", min(0.35, summary["avg_confidence"])
    return "needs_evidence", 0.0


def decide_admission(
    db_path: str | Path,
    domain: str,
    decision: str,
    reviewer: str,
    reason: str,
    manual_approved: bool = False,
) -> dict[str, Any]:
    if decision not in {"admit", "reject", "defer"}:
        raise ValueError("decision must be admit, reject, or defer")
    canonical = canonical_host(normalize_root_url(domain))
    conn = db.connect(db_path)
    db.init_db(conn)
    candidate = conn.execute(
        """
        SELECT c.*, m.status AS membership_status
        FROM observatory_candidates c
        JOIN site_dataset_memberships m ON m.site_id = c.site_id
        WHERE c.domain = ?
        """,
        (canonical,),
    ).fetchone()
    if not candidate:
        conn.close()
        raise ValueError(f"candidate not found: {canonical}")
    summary = evidence_summary(conn, int(candidate["site_id"]))
    has_direct = bool(summary["direct_outcome_metric_count"] and summary["direct_avg_confidence"] >= 0.6)
    if decision == "admit" and not has_direct and not manual_approved:
        conn.close()
        raise ValueError(
            "admission requires direct outcome evidence or explicit manual expert approval"
        )
    latest = conn.execute(
        """
        SELECT admission_id
        FROM observatory_admissions
        WHERE candidate_id = ?
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (candidate["candidate_id"],),
    ).fetchone()
    if latest:
        admission_id = latest["admission_id"]
    else:
        admission_id = str(uuid.uuid4())
        conn.execute(
            """
            INSERT INTO observatory_admissions
            (admission_id, candidate_id, site_id, domain, industry,
             evidence_summary_json, confidence, admission_recommendation,
             human_review_status, decision, admission_reason, reviewer,
             eligible_for_mining, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'manual_review', 'pending',
                    'pending', '', '', 0, ?, ?)
            """,
            (
                admission_id,
                candidate["candidate_id"],
                candidate["site_id"],
                candidate["domain"],
                candidate["industry"],
                json.dumps(summary, sort_keys=True),
                summary["direct_avg_confidence"] or summary["avg_confidence"],
                db.utc_now(),
                db.utc_now(),
            ),
        )
    now = db.utc_now()
    eligible = 1 if decision == "admit" else 0
    conn.execute(
        """
        UPDATE observatory_admissions
        SET evidence_summary_json = ?, confidence = ?,
            human_review_status = 'reviewed', decision = ?,
            admission_reason = ?, reviewer = ?, eligible_for_mining = ?,
            reviewed_at = ?, updated_at = ?
        WHERE admission_id = ?
        """,
        (
            json.dumps(summary, sort_keys=True),
            summary["direct_avg_confidence"] or summary["avg_confidence"],
            decision,
            reason,
            reviewer,
            eligible,
            now,
            now,
            admission_id,
        ),
    )
    if decision == "admit":
        membership_status = "outcome_supported" if has_direct else "manually_selected"
        evidence_payload = {
            "admission_id": admission_id,
            "admitted_at": now,
            "reviewer": reviewer,
            "reason": reason,
            "evidence_summary": summary,
        }
        conn.execute(
            """
            UPDATE site_dataset_memberships
            SET dataset = 'observatory', status = ?, inclusion_reason = ?,
                inclusion_source = ?, evidence_json = ?, manual_approved = ?,
                verified_winner = 1, outcome_supported = ?, eligible_for_mining = 1,
                updated_at = ?
            WHERE site_id = ?
            """,
            (
                membership_status,
                reason,
                f"admissions_review:{reviewer}",
                json.dumps(evidence_payload, sort_keys=True),
                1 if manual_approved else 0,
                1 if has_direct else 0,
                now,
                candidate["site_id"],
            ),
        )
        conn.execute(
            "UPDATE observatory_candidates SET status = 'admitted', updated_at = ? WHERE candidate_id = ?",
            (now, candidate["candidate_id"]),
        )
        conn.execute(
            """
            UPDATE extraction_runs
            SET dataset_role = 'observatory'
            WHERE site_id = ? AND status = 'completed'
            """,
            (candidate["site_id"],),
        )
    elif decision == "reject":
        conn.execute(
            """
            UPDATE site_dataset_memberships
            SET dataset = 'candidate', status = 'rejected', outcome_supported = 0,
                eligible_for_mining = 0, inclusion_reason = ?, inclusion_source = ?,
                updated_at = ?
            WHERE site_id = ?
            """,
            (reason, f"admissions_review:{reviewer}", now, candidate["site_id"]),
        )
        conn.execute(
            "UPDATE observatory_candidates SET status = 'rejected', updated_at = ? WHERE candidate_id = ?",
            (now, candidate["candidate_id"]),
        )
    else:
        conn.execute(
            """
            UPDATE site_dataset_memberships
            SET dataset = 'candidate', status = 'pending_review',
                outcome_supported = 0, eligible_for_mining = 0,
                inclusion_reason = ?, inclusion_source = ?, updated_at = ?
            WHERE site_id = ?
            """,
            (reason, f"admissions_review:{reviewer}", now, candidate["site_id"]),
        )
        conn.execute(
            "UPDATE observatory_candidates SET status = 'pending_review', updated_at = ? WHERE candidate_id = ?",
            (now, candidate["candidate_id"]),
        )
    conn.commit()
    conn.close()
    return {
        "domain": canonical,
        "decision": decision,
        "admission_id": admission_id,
        "eligible_for_mining": bool(eligible),
        "has_direct_outcome_evidence": has_direct,
        "manual_approved": manual_approved,
    }


def observatory_health(
    db_path: str | Path,
    write_snapshot: bool = False,
    report_path: str | Path | None = None,
) -> dict[str, Any]:
    conn = db.connect(db_path)
    db.init_db(conn)
    metrics = health_metrics(conn)
    quality = check_mining_quality(conn, metrics)
    metrics["quality_gate"] = quality
    if write_snapshot:
        snapshot_id = str(uuid.uuid4())
        conn.execute(
            """
            INSERT INTO observatory_health_snapshots
            (snapshot_id, computed_at, verified_members, candidates, proxy_only,
             pending_review, direct_outcome_evidence_sites, imported_evidence_sites,
             manual_evidence_sites, fresh_evidence_sites, industries_represented,
             quality_pass, metrics_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                snapshot_id,
                db.utc_now(),
                metrics["verified_members"],
                metrics["candidate_sites"],
                metrics["proxy_only_sites"],
                metrics["pending_review_sites"],
                metrics["direct_outcome_evidence_sites"],
                metrics["imported_evidence_sites"],
                metrics["manual_evidence_sites"],
                metrics["fresh_evidence_sites"],
                metrics["industries_represented"],
                1 if quality["passes"] else 0,
                json.dumps(metrics, sort_keys=True),
            ),
        )
        conn.commit()
        metrics["snapshot_id"] = snapshot_id
    conn.close()
    if report_path:
        write_health_report(metrics, Path(report_path))
        metrics["report_path"] = str(report_path)
    return metrics


def health_metrics(conn: sqlite3.Connection) -> dict[str, Any]:
    membership = {
        (row["dataset"], row["status"]): int(row["sites"])
        for row in conn.execute(
            """
            SELECT dataset, status, COUNT(*) AS sites
            FROM site_dataset_memberships
            GROUP BY dataset, status
            """
        ).fetchall()
    }
    verified_members = conn.execute(
        """
        SELECT COUNT(*) AS count
        FROM site_dataset_memberships
        WHERE dataset = 'observatory' AND eligible_for_mining = 1
        """
    ).fetchone()["count"]
    candidate_sites = conn.execute(
        "SELECT COUNT(*) AS count FROM site_dataset_memberships WHERE dataset = 'candidate'"
    ).fetchone()["count"]
    proxy_only_sites = conn.execute(
        """
        SELECT COUNT(DISTINCT site_id) AS count
        FROM candidate_evidence
        WHERE metric_key IN ({})
          AND site_id NOT IN (
              SELECT site_id FROM candidate_evidence
              WHERE metric_key IN ({})
          )
        """.format(
            ",".join("?" for _ in PROXY_METRICS),
            ",".join("?" for _ in DIRECT_OUTCOME_METRICS),
        ),
        list(PROXY_METRICS) + list(DIRECT_OUTCOME_METRICS),
    ).fetchone()["count"]
    pending_review_sites = conn.execute(
        """
        SELECT COUNT(DISTINCT candidate_id) AS count
        FROM observatory_admissions
        WHERE human_review_status = 'pending' AND decision = 'pending'
        """
    ).fetchone()["count"]
    direct_sites = conn.execute(
        f"""
        SELECT COUNT(DISTINCT site_id) AS count
        FROM candidate_evidence
        WHERE metric_key IN ({','.join('?' for _ in DIRECT_OUTCOME_METRICS)})
        """,
        list(DIRECT_OUTCOME_METRICS),
    ).fetchone()["count"]
    imported_sites = conn.execute(
        """
        SELECT COUNT(DISTINCT site_id) AS count
        FROM candidate_evidence
        WHERE lower(source) LIKE '%ahrefs%'
           OR lower(source) LIKE '%semrush%'
           OR lower(source) LIKE '%search_console%'
           OR lower(source) LIKE '%gsc%'
           OR lower(source) LIKE '%csv%'
           OR lower(collection_method) LIKE '%import%'
        """
    ).fetchone()["count"]
    manual_sites = conn.execute(
        """
        SELECT COUNT(DISTINCT site_id) AS count
        FROM candidate_evidence
        WHERE lower(source) LIKE '%manual%'
           OR lower(evidence_type) LIKE '%manual%'
        """
    ).fetchone()["count"]
    fresh_sites = conn.execute(
        """
        SELECT COUNT(DISTINCT site_id) AS count
        FROM candidate_evidence
        WHERE observed_at >= datetime('now', '-180 days')
        """
    ).fetchone()["count"]
    industries = rows_by_key(
        conn.execute(
            """
            SELECT s.industry, COUNT(*) AS sites,
                   SUM(CASE WHEN m.dataset = 'observatory' AND m.eligible_for_mining = 1 THEN 1 ELSE 0 END) AS verified,
                   SUM(CASE WHEN m.dataset = 'candidate' THEN 1 ELSE 0 END) AS candidates
            FROM sites s
            JOIN site_dataset_memberships m ON m.site_id = s.site_id
            GROUP BY s.industry
            ORDER BY s.industry
            """
        ).fetchall()
    )
    geography = rows_by_key(
        conn.execute(
            """
            SELECT COALESCE(NULLIF(geography, ''), 'unknown') AS geography,
                   COUNT(*) AS candidates
            FROM observatory_candidates
            GROUP BY COALESCE(NULLIF(geography, ''), 'unknown')
            ORDER BY candidates DESC, geography
            """
        ).fetchall()
    )
    business_size = rows_by_key(
        conn.execute(
            """
            SELECT COALESCE(NULLIF(business_size, ''), 'unknown') AS business_size,
                   COUNT(*) AS candidates
            FROM observatory_candidates
            GROUP BY COALESCE(NULLIF(business_size, ''), 'unknown')
            ORDER BY candidates DESC, business_size
            """
        ).fetchall()
    )
    website_type = rows_by_key(
        conn.execute(
            """
            SELECT COALESCE(NULLIF(website_type, ''), 'unknown') AS website_type,
                   COUNT(*) AS candidates
            FROM observatory_candidates
            GROUP BY COALESCE(NULLIF(website_type, ''), 'unknown')
            ORDER BY candidates DESC, website_type
            """
        ).fetchall()
    )
    evidence_by_metric = rows_by_key(
        conn.execute(
            """
            SELECT metric_key, COUNT(DISTINCT site_id) AS sites,
                   COUNT(*) AS evidence_records,
                   ROUND(AVG(confidence), 3) AS avg_confidence
            FROM candidate_evidence
            GROUP BY metric_key
            ORDER BY sites DESC, metric_key
            """
        ).fetchall()
    )
    latest_evidence = conn.execute(
        "SELECT MAX(observed_at) AS latest FROM candidate_evidence"
    ).fetchone()["latest"]
    return {
        "verified_members": int(verified_members),
        "candidate_sites": int(candidate_sites),
        "proxy_only_sites": int(proxy_only_sites),
        "pending_review_sites": int(pending_review_sites),
        "direct_outcome_evidence_sites": int(direct_sites),
        "imported_evidence_sites": int(imported_sites),
        "manual_evidence_sites": int(manual_sites),
        "fresh_evidence_sites": int(fresh_sites),
        "industries_represented": len(industries),
        "latest_evidence_at": latest_evidence or "",
        "membership": {f"{dataset}:{status}": count for (dataset, status), count in membership.items()},
        "coverage_by_industry": industries,
        "coverage_by_geography": geography,
        "coverage_by_business_size": business_size,
        "coverage_by_website_type": website_type,
        "evidence_by_metric": evidence_by_metric,
    }


def rows_by_key(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(row) for row in rows]


def check_mining_quality(
    conn: sqlite3.Connection,
    metrics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    metrics = metrics or health_metrics(conn)
    thresholds = dict(MINING_QUALITY_THRESHOLDS)
    verified_by_industry = {
        row["industry"]: int(row["verified"])
        for row in conn.execute(
            """
            SELECT s.industry, COUNT(*) AS verified
            FROM sites s
            JOIN site_dataset_memberships m ON m.site_id = s.site_id
            WHERE m.dataset = 'observatory' AND m.eligible_for_mining = 1
            GROUP BY s.industry
            """
        ).fetchall()
    }
    industries_with_min = sum(
        1
        for count in verified_by_industry.values()
        if count >= thresholds["min_verified_per_industry"]
    )
    failures = []
    if metrics["verified_members"] < thresholds["min_verified_members"]:
        failures.append(
            f"verified members {metrics['verified_members']} < {thresholds['min_verified_members']}"
        )
    if metrics["direct_outcome_evidence_sites"] < thresholds["min_direct_outcome_members"]:
        failures.append(
            "direct outcome evidence sites "
            f"{metrics['direct_outcome_evidence_sites']} < {thresholds['min_direct_outcome_members']}"
        )
    if industries_with_min < thresholds["min_industries_with_verified"]:
        failures.append(
            "industries with at least "
            f"{thresholds['min_verified_per_industry']} verified members "
            f"{industries_with_min} < {thresholds['min_industries_with_verified']}"
        )
    return {
        "passes": not failures,
        "message": "Observatory quality is sufficient for pattern mining."
        if not failures
        else MINING_REFUSAL_MESSAGE,
        "failures": failures,
        "thresholds": thresholds,
        "verified_by_industry": verified_by_industry,
        "industries_with_min_verified": industries_with_min,
    }


def write_health_report(metrics: dict[str, Any], report_path: Path) -> Path:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    gate = metrics["quality_gate"]
    lines = [
        "# SEO Skytree Observatory Health",
        "",
        f"Generated: {db.utc_now()}",
        "",
        "## Mining Gate",
        "",
        f"- Status: {'PASS' if gate['passes'] else 'REFUSED'}",
        f"- Message: {gate['message']}",
    ]
    for failure in gate.get("failures", []):
        lines.append(f"- Failure: {failure}")
    lines.extend(
        [
            "",
            "## Core Counts",
            "",
            f"- Verified members: {metrics['verified_members']}",
            f"- Candidate sites: {metrics['candidate_sites']}",
            f"- Proxy-only sites: {metrics['proxy_only_sites']}",
            f"- Pending review sites: {metrics['pending_review_sites']}",
            f"- Direct outcome evidence sites: {metrics['direct_outcome_evidence_sites']}",
            f"- Imported evidence sites: {metrics['imported_evidence_sites']}",
            f"- Manual evidence sites: {metrics['manual_evidence_sites']}",
            f"- Fresh evidence sites: {metrics['fresh_evidence_sites']}",
            f"- Latest evidence: {metrics['latest_evidence_at'] or 'none'}",
            "",
            "## Industry Coverage",
            "",
            "| Industry | Sites | Verified | Candidates |",
            "| --- | ---: | ---: | ---: |",
        ]
    )
    for row in metrics["coverage_by_industry"]:
        lines.append(
            f"| {row['industry']} | {row['sites']} | {row['verified']} | {row['candidates']} |"
        )
    lines.extend(
        [
            "",
            "## Evidence Coverage",
            "",
            "| Metric | Sites | Records | Avg Confidence |",
            "| --- | ---: | ---: | ---: |",
        ]
    )
    for row in metrics["evidence_by_metric"]:
        lines.append(
            f"| {row['metric_key']} | {row['sites']} | {row['evidence_records']} | {row['avg_confidence']} |"
        )
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report_path


def migrate_existing_proxy_sites_to_candidates(db_path: str | Path) -> dict[str, Any]:
    conn = db.connect(db_path)
    db.init_db(conn)
    rows = conn.execute(
        """
        SELECT s.site_id, s.domain, s.industry, m.status, m.inclusion_reason, m.inclusion_source
        FROM sites s
        JOIN site_dataset_memberships m ON m.site_id = s.site_id
        WHERE (m.dataset = 'observatory' AND m.eligible_for_mining = 0)
           OR m.status IN ('proxy_only', 'candidate', 'outcome_evidence_pending_review')
        ORDER BY s.industry, s.domain
        """
    ).fetchall()
    migrated = 0
    for row in rows:
        upsert_candidate(
            conn,
            row["domain"],
            row["industry"],
            source_name=row["inclusion_source"] or "legacy_proxy_migration",
            source_type="legacy_migration",
            discovery_method="integrity_migration",
            discovery_reason=row["inclusion_reason"]
            or "Migrated from unverified Observatory label into Candidate status.",
        )
        summary = evidence_summary(conn, int(row["site_id"]))
        status = (
            "outcome_evidence_pending_review"
            if summary["direct_outcome_metric_count"]
            else "proxy_only"
            if summary["proxy_metric_count"]
            else "candidate"
        )
        conn.execute(
            """
            UPDATE site_dataset_memberships
            SET dataset = 'candidate', status = ?, outcome_supported = 0,
                eligible_for_mining = 0, updated_at = ?
            WHERE site_id = ?
            """,
            (status, db.utc_now(), row["site_id"]),
        )
        conn.execute(
            "UPDATE observatory_candidates SET status = ?, updated_at = ? WHERE site_id = ?",
            (status, db.utc_now(), row["site_id"]),
        )
        conn.execute(
            """
            UPDATE extraction_runs
            SET dataset_role = 'candidate'
            WHERE site_id = ? AND dataset_role = 'observatory'
            """,
            (row["site_id"],),
        )
        migrated += 1
    conn.commit()
    conn.close()
    return {
        "migrated_to_candidate": migrated,
    }
