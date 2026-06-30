from __future__ import annotations

import json
import math
import sqlite3
import urllib.parse
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import db
from .observatory_acquisition import MINING_REFUSAL_MESSAGE, check_mining_quality


DASHBOARD_BASE_URL = "http://127.0.0.1:8765"
DEFAULT_REPORT_PATH = Path("reports/pattern_discoveries.md")
MIN_PAIR_SUPPORT_ALL = 8
MIN_PAIR_SUPPORT_INDUSTRY = 4
MAX_PAIR_FEATURES = 90
MAX_CLUSTER_FEATURES = 70
MAX_REPORT_EVIDENCE = 3

EXCLUDED_FEATURE_KEYS = {
    "site_failure_category_counts",
    "robots_allows_candidate_url",
    "robots_disallowed",
    "page_cloudflare_challenge_detected",
    "page_soft_block_detected",
}

NUMERIC_THRESHOLDS = {
    "architecture_url_depth": [1, 2, 3],
    "page_forms_count": [1],
    "page_h1_count": [1, 2],
    "page_hreflang_count": [1, 3],
    "page_internal_link_count": [10, 25, 50, 100],
    "page_jsonld_valid_block_count": [1, 3],
    "page_navigation_link_count": [5, 10, 25],
    "page_word_count": [300, 750, 1500],
    "site_breadcrumb_page_coverage": [0.5, 0.9],
    "site_page_count_estimate": [50, 200, 1000],
    "site_rendered_page_count": [1],
    "site_schema_page_coverage": [0.5, 0.9],
    "site_sitemap_url_count_estimate": [10, 100, 1000],
}


@dataclass
class SiteRecord:
    site_id: int
    domain: str
    industry: str
    run_id: str
    completed_at: str | None
    signals: set[str] = field(default_factory=set)
    observation_count: int = 0
    confidence_sum: float = 0.0
    evidence_quality_sum: float = 0.0

    @property
    def avg_confidence(self) -> float:
        return self.confidence_sum / self.observation_count if self.observation_count else 0.0

    @property
    def avg_evidence_quality(self) -> float:
        return self.evidence_quality_sum / self.observation_count if self.observation_count else 0.0

@dataclass
class MiningDataset:
    sites: dict[int, SiteRecord]
    signal_sites: dict[str, set[int]]
    signal_observation_rows: list[tuple[str, int, int, str, str, str]]
    signal_observation_count: Counter[str]
    signal_industry_observation_count: dict[tuple[str, str], int]
    signal_first_seen: dict[tuple[str, str], str | None]
    signal_last_seen: dict[tuple[str, str], str | None]


def compute_patterns(
    db_path: str | Path = db.DEFAULT_DB_PATH,
    report_path: str | Path | None = DEFAULT_REPORT_PATH,
) -> dict[str, Any]:
    conn = db.connect(db_path)
    db.init_db(conn)
    now = db.utc_now()
    quality_gate = check_mining_quality(conn)
    if not quality_gate["passes"]:
        reset_current_mining_tables(conn)
        conn.commit()
        conn.close()
        return {
            "status": "refused",
            "message": MINING_REFUSAL_MESSAGE,
            "quality_gate": quality_gate,
            "patterns": 0,
            "sites": 0,
            "observatory_sites": 0,
            "cooccurrences": 0,
            "industry_baselines": 0,
            "signal_trends": 0,
            "clusters": 0,
            "report_path": str(report_path) if report_path else None,
        }
    latest_runs = load_latest_analyzable_runs(conn)
    if not latest_runs:
        reset_current_mining_tables(conn)
        conn.commit()
        conn.close()
        return {
            "status": "no_observatory_runs",
            "message": "No eligible Observatory crawl runs are available for pattern mining.",
            "quality_gate": quality_gate,
            "patterns": 0,
            "sites": 0,
            "observatory_sites": 0,
            "cooccurrences": 0,
            "industry_baselines": 0,
            "signal_trends": 0,
            "clusters": 0,
            "report_path": str(report_path) if report_path else None,
        }

    dataset = build_mining_dataset(conn, latest_runs)
    reset_current_mining_tables(conn)
    insert_signal_observation_bridge(conn, dataset.signal_observation_rows)

    pattern_count = upsert_signal_patterns(conn, dataset, now)
    baseline_count = compute_industry_baselines(conn, dataset, now)
    cooccurrence_count = compute_cooccurrences(conn, dataset, now)
    cluster_count = compute_site_clusters(conn, dataset, now)
    trend_count = compute_signal_trends(conn, now)
    top_performer_findings = top_performer_distinctions(dataset)
    store_top_performer_patterns(conn, top_performer_findings, now)
    mark_current_mining_tables_observatory(conn, now)

    report_written: str | None = None
    if report_path:
        report_written = write_discovery_report(
            conn,
            Path(report_path),
            dataset,
            top_performer_findings,
            now,
        )

    conn.commit()
    conn.close()
    try:
        from .firstvault_exporter import export_pattern_run

        firstvault_sync = export_pattern_run(db_path, report_written)
    except Exception as exc:
        firstvault_sync = {
            "status": "failed",
            "last_error": f"{type(exc).__name__}: {exc}",
        }
    return {
        "status": "completed",
        "message": "Pattern mining completed using admitted Observatory members only.",
        "quality_gate": quality_gate,
        "patterns": pattern_count,
        "sites": len(dataset.sites),
        "observatory_sites": len(dataset.sites),
        "signals": len(dataset.signal_sites),
        "cooccurrences": cooccurrence_count,
        "industry_baselines": baseline_count,
        "signal_trends": trend_count,
        "clusters": cluster_count,
        "top_performer_findings": len(top_performer_findings),
        "report_path": report_written,
        "firstvault_sync": firstvault_sync,
    }


def load_latest_analyzable_runs(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT r.run_id, r.site_id, s.domain, s.industry, r.completed_at
        FROM extraction_runs r
        JOIN sites s ON s.site_id = r.site_id
        JOIN site_dataset_memberships m ON m.site_id = s.site_id
        WHERE r.status = 'completed'
          AND r.dataset_role = 'observatory'
          AND r.pages_crawled > 0
          AND m.dataset = 'observatory'
          AND m.eligible_for_mining = 1
          AND r.started_at = (
              SELECT MAX(r2.started_at)
              FROM extraction_runs r2
              WHERE r2.site_id = r.site_id
                AND r2.status = 'completed'
                AND r2.pages_crawled > 0
                AND r2.dataset_role = 'observatory'
          )
        ORDER BY s.industry, s.domain
        """
    ).fetchall()


def build_mining_dataset(
    conn: sqlite3.Connection,
    latest_runs: list[sqlite3.Row],
) -> MiningDataset:
    sites = {
        int(row["site_id"]): SiteRecord(
            int(row["site_id"]),
            row["domain"],
            row["industry"],
            row["run_id"],
            row["completed_at"],
        )
        for row in latest_runs
    }
    run_ids = [row["run_id"] for row in latest_runs]
    placeholders = ",".join(["?"] * len(run_ids))
    observations = conn.execute(
        f"""
        SELECT o.observation_id, o.site_id, o.run_id, s.industry,
               o.feature_key, o.feature_value, o.source_url, o.observed_at,
               o.confidence, o.evidence_quality
        FROM observations o
        JOIN sites s ON s.site_id = o.site_id
        WHERE o.run_id IN ({placeholders})
        """,
        run_ids,
    ).fetchall()

    signal_sites: dict[str, set[int]] = defaultdict(set)
    signal_observation_rows: list[tuple[str, int, int, str, str, str]] = []
    signal_observation_count: Counter[str] = Counter()
    signal_industry_observation_count: dict[tuple[str, str], int] = defaultdict(int)
    signal_first_seen: dict[tuple[str, str], str | None] = {}
    signal_last_seen: dict[tuple[str, str], str | None] = {}

    seen_signal_observations: set[tuple[str, int]] = set()
    for row in observations:
        site_id = int(row["site_id"])
        site = sites.get(site_id)
        if site is None:
            continue
        site.observation_count += 1
        site.confidence_sum += float(row["confidence"] or 0)
        site.evidence_quality_sum += float(row["evidence_quality"] or 0)
        value = db.deserialize_value(row["feature_value"])
        signals = signals_from_observation(row["feature_key"], value)
        for signal in signals:
            key = (signal, int(row["observation_id"]))
            if key in seen_signal_observations:
                continue
            seen_signal_observations.add(key)
            site.signals.add(signal)
            signal_sites[signal].add(site_id)
            signal_observation_rows.append(
                (
                    signal,
                    int(row["observation_id"]),
                    site_id,
                    row["run_id"],
                    row["source_url"],
                    row["observed_at"],
                )
            )
            signal_observation_count[signal] += 1
            signal_industry_observation_count[(signal, site.industry)] += 1
            update_seen_window(signal_first_seen, signal_last_seen, signal, "ALL", row["observed_at"])
            update_seen_window(
                signal_first_seen, signal_last_seen, signal, site.industry, row["observed_at"]
            )

    return MiningDataset(
        sites,
        dict(signal_sites),
        signal_observation_rows,
        signal_observation_count,
        dict(signal_industry_observation_count),
        signal_first_seen,
        signal_last_seen,
    )


def update_seen_window(
    first_seen: dict[tuple[str, str], str | None],
    last_seen: dict[tuple[str, str], str | None],
    signal: str,
    industry: str,
    observed_at: str,
) -> None:
    key = (signal, industry)
    if key not in first_seen or (first_seen[key] and observed_at < first_seen[key]):
        first_seen[key] = observed_at
    if key not in last_seen or (last_seen[key] and observed_at > last_seen[key]):
        last_seen[key] = observed_at


def reset_current_mining_tables(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM pattern_signal_observations WHERE source_dataset = 'observatory'")
    conn.execute("DELETE FROM pattern_cooccurrences WHERE source_dataset = 'observatory'")
    conn.execute("DELETE FROM industry_baselines WHERE source_dataset = 'observatory'")
    conn.execute("DELETE FROM signal_trends WHERE source_dataset = 'observatory'")
    conn.execute("DELETE FROM site_clusters WHERE source_dataset = 'observatory'")
    conn.execute("DELETE FROM site_cluster_profiles WHERE source_dataset = 'observatory'")
    conn.execute("DELETE FROM top_performer_patterns WHERE source_dataset = 'observatory'")
    conn.execute("DELETE FROM pattern_snapshots WHERE source_dataset = 'observatory'")
    conn.execute("DELETE FROM patterns WHERE source_dataset = 'observatory'")
    conn.commit()


def insert_signal_observation_bridge(
    conn: sqlite3.Connection,
    rows: list[tuple[str, int, int, str, str, str]],
) -> None:
    conn.executemany(
        """
        INSERT INTO pattern_signal_observations
        (signal_key, observation_id, site_id, run_id, source_url, observed_at, source_dataset)
        VALUES (?, ?, ?, ?, ?, ?, 'observatory')
        ON CONFLICT(signal_key, observation_id)
        DO UPDATE SET site_id = excluded.site_id,
                      run_id = excluded.run_id,
                      source_url = excluded.source_url,
                      observed_at = excluded.observed_at,
                      source_dataset = 'observatory'
        """,
        rows,
    )
    conn.commit()


def mark_current_mining_tables_observatory(conn: sqlite3.Connection, now: str) -> None:
    for table in (
        "patterns",
        "pattern_cooccurrences",
        "industry_baselines",
        "signal_trends",
        "site_clusters",
        "site_cluster_profiles",
        "top_performer_patterns",
    ):
        conn.execute(
            f"UPDATE {table} SET source_dataset = 'observatory' WHERE updated_at = ?",
            (now,),
        )
    conn.execute(
        "UPDATE pattern_snapshots SET source_dataset = 'observatory' WHERE computed_at = ?",
        (now,),
    )
    conn.commit()


def signals_from_observation(feature_key: str, value: Any) -> list[str]:
    if not is_mineable_feature(feature_key):
        return []
    signals: list[str] = []
    if feature_key == "page_type":
        if isinstance(value, str) and value and value != "unknown":
            signals.append(f"page_type:{safe_signal_value(value)}")
        return signals
    if feature_key == "page_schema_types":
        items = list_items(value)
        if items:
            signals.append("page_schema_types")
            signals.extend(f"schema_type:{safe_signal_value(item)}" for item in items)
        return unique_signals(signals)
    if feature_key == "page_meta_robots_directives":
        items = list_items(value)
        if items:
            signals.append("page_meta_robots_directives")
            signals.extend(
                f"robots_directive:{safe_signal_value(str(item).split(':', 1)[0])}"
                for item in items
            )
        return unique_signals(signals)
    if feature_key == "page_open_graph_tags":
        if isinstance(value, dict) and value:
            signals.append("page_open_graph_tags")
            signals.extend(f"open_graph_tag:{safe_signal_value(key)}" for key in value)
        return unique_signals(signals)
    if feature_key == "page_hreflang_values":
        if is_present(value):
            signals.append("page_hreflang_values")
        return signals
    if isinstance(value, bool):
        return [feature_key] if value else []
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if value <= 0:
            return []
        signals.append(feature_key)
        for threshold in NUMERIC_THRESHOLDS.get(feature_key, []):
            if value >= threshold:
                signals.append(f"{feature_key}>={threshold:g}")
        return unique_signals(signals)
    if isinstance(value, (list, dict)):
        return [feature_key] if is_present(value) else []
    if isinstance(value, str):
        if is_present(value) and not looks_like_url_or_unique_text(feature_key, value):
            return [feature_key]
    return []


def is_mineable_feature(feature_key: str) -> bool:
    if feature_key in EXCLUDED_FEATURE_KEYS:
        return False
    if feature_key.endswith("_reason") or feature_key.endswith("_url"):
        return False
    if "fetch_error" in feature_key:
        return False
    if feature_key in {"page_canonical_url", "page_hreflang_values"}:
        return feature_key == "page_hreflang_values"
    return True


def safe_signal_value(value: Any) -> str:
    text = str(value).strip()
    text = text.replace("\n", " ").replace("\r", " ")
    text = " ".join(text.split())
    text = text.replace("/", "_")
    return text[:90]


def list_items(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    result: list[str] = []
    for item in value:
        if isinstance(item, str) and item.strip():
            result.append(item.strip())
    return result


def unique_signals(signals: list[str]) -> list[str]:
    return list(dict.fromkeys(signal for signal in signals if signal))


def looks_like_url_or_unique_text(feature_key: str, value: str) -> bool:
    lower = value.lower()
    return (
        "url" in feature_key
        or lower.startswith(("http://", "https://"))
        or len(value) > 120
    )


def upsert_signal_patterns(
    conn: sqlite3.Connection,
    dataset: MiningDataset,
    now: str,
) -> int:
    site_ids = set(dataset.sites)
    industries = sorted({site.industry for site in dataset.sites.values()})
    site_ids_by_industry = {
        industry: {site.site_id for site in dataset.sites.values() if site.industry == industry}
        for industry in industries
    }
    upserts = 0
    for signal in sorted(dataset.signal_sites):
        upserts += upsert_one_pattern(conn, dataset, signal, "ALL", site_ids, now)
        for industry in industries:
            upserts += upsert_one_pattern(
                conn, dataset, signal, industry, site_ids_by_industry[industry], now
            )
    conn.commit()
    return upserts


def upsert_one_pattern(
    conn: sqlite3.Connection,
    dataset: MiningDataset,
    signal: str,
    industry: str,
    sample_site_ids: set[int],
    now: str,
) -> int:
    sample_size = len(sample_site_ids)
    if sample_size == 0:
        return 0
    positive_sites = dataset.signal_sites.get(signal, set()) & sample_site_ids
    frequency = len(positive_sites)
    prevalence = frequency / sample_size
    ci_low, ci_high = wilson_interval(frequency, sample_size)
    confidence = pattern_confidence(frequency, sample_size, ci_high - ci_low)
    trend = compute_trend(conn, signal, industry, prevalence)
    first_seen_at = dataset.signal_first_seen.get((signal, industry))
    last_seen_at = dataset.signal_last_seen.get((signal, industry))
    if industry == "ALL":
        supporting_observations = dataset.signal_observation_count.get(signal, 0)
    else:
        supporting_observations = dataset.signal_industry_observation_count.get(
            (signal, industry), 0
        )
    industries = sorted(
        {
            dataset.sites[site_id].industry
            for site_id in dataset.signal_sites.get(signal, set())
            if site_id in dataset.sites
        }
    )
    evidence_sample = evidence_samples(conn, signal, industry if industry != "ALL" else None, 5)
    conn.execute(
        """
        INSERT INTO patterns
        (feature_key, industry, prevalence, frequency, sample_size, confidence,
         ci_low, ci_high, trend, first_seen_at, last_seen_at, updated_at,
         supporting_observations, industries_json, evidence_sample_json, source_dataset)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'observatory')
        ON CONFLICT(feature_key, industry)
        DO UPDATE SET
            prevalence = excluded.prevalence,
            frequency = excluded.frequency,
            sample_size = excluded.sample_size,
            confidence = excluded.confidence,
            ci_low = excluded.ci_low,
            ci_high = excluded.ci_high,
            trend = excluded.trend,
            first_seen_at = excluded.first_seen_at,
            last_seen_at = excluded.last_seen_at,
            updated_at = excluded.updated_at,
            supporting_observations = excluded.supporting_observations,
            industries_json = excluded.industries_json,
            evidence_sample_json = excluded.evidence_sample_json,
            source_dataset = 'observatory'
        """,
        (
            signal,
            industry,
            prevalence,
            frequency,
            sample_size,
            confidence,
            ci_low,
            ci_high,
            trend,
            first_seen_at,
            last_seen_at,
            now,
            supporting_observations,
            json.dumps(industries),
            json.dumps(evidence_sample, sort_keys=True),
        ),
    )
    conn.execute(
        """
        INSERT INTO pattern_snapshots
        (computed_at, feature_key, industry, prevalence, frequency, sample_size,
         confidence, ci_low, ci_high, source_dataset)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'observatory')
        """,
        (
            now,
            signal,
            industry,
            prevalence,
            frequency,
            sample_size,
            confidence,
            ci_low,
            ci_high,
        ),
    )
    return 1


def compute_industry_baselines(
    conn: sqlite3.Connection,
    dataset: MiningDataset,
    now: str,
) -> int:
    all_site_ids = set(dataset.sites)
    industries = sorted({site.industry for site in dataset.sites.values()})
    inserts = 0
    for industry in industries:
        industry_site_ids = {
            site.site_id for site in dataset.sites.values() if site.industry == industry
        }
        rest_site_ids = all_site_ids - industry_site_ids
        if len(industry_site_ids) < 3:
            continue
        for signal in sorted(dataset.signal_sites):
            signal_sites = dataset.signal_sites[signal]
            industry_frequency = len(signal_sites & industry_site_ids)
            overall_frequency = len(signal_sites & all_site_ids)
            rest_frequency = len(signal_sites & rest_site_ids)
            prevalence = industry_frequency / len(industry_site_ids)
            overall_prevalence = overall_frequency / len(all_site_ids)
            rest_prevalence = rest_frequency / len(rest_site_ids) if rest_site_ids else 0.0
            z_score, p_value = two_proportion_z_test(
                industry_frequency,
                len(industry_site_ids),
                rest_frequency,
                len(rest_site_ids),
            )
            deviation = prevalence - overall_prevalence
            significance = baseline_significance(prevalence, rest_prevalence, deviation, p_value)
            ci_low, ci_high = wilson_interval(industry_frequency, len(industry_site_ids))
            confidence = confidence_score(len(industry_site_ids), ci_high - ci_low)
            conn.execute(
                """
                INSERT INTO industry_baselines
                (feature_key, industry, prevalence, overall_prevalence, deviation,
                 z_score, p_value, significance, sample_size, overall_sample_size,
                 supporting_observations, confidence, first_observed_at,
                 last_observed_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(feature_key, industry)
                DO UPDATE SET
                    prevalence = excluded.prevalence,
                    overall_prevalence = excluded.overall_prevalence,
                    deviation = excluded.deviation,
                    z_score = excluded.z_score,
                    p_value = excluded.p_value,
                    significance = excluded.significance,
                    sample_size = excluded.sample_size,
                    overall_sample_size = excluded.overall_sample_size,
                    supporting_observations = excluded.supporting_observations,
                    confidence = excluded.confidence,
                    first_observed_at = excluded.first_observed_at,
                    last_observed_at = excluded.last_observed_at,
                    updated_at = excluded.updated_at
                """,
                (
                    signal,
                    industry,
                    prevalence,
                    overall_prevalence,
                    deviation,
                    z_score,
                    p_value,
                    significance,
                    len(industry_site_ids),
                    len(all_site_ids),
                    dataset.signal_industry_observation_count.get((signal, industry), 0),
                    confidence,
                    dataset.signal_first_seen.get((signal, industry)),
                    dataset.signal_last_seen.get((signal, industry)),
                    now,
                ),
            )
            inserts += 1
    conn.commit()
    return inserts


def baseline_significance(
    prevalence: float,
    rest_prevalence: float,
    deviation: float,
    p_value: float,
) -> str:
    if prevalence >= 0.4 and rest_prevalence <= 0.12 and p_value < 0.05:
        return "industry_specific"
    if deviation >= 0.15 and p_value < 0.05:
        return "overrepresented"
    if deviation <= -0.15 and p_value < 0.05:
        return "underrepresented"
    return "typical"


def compute_cooccurrences(
    conn: sqlite3.Connection,
    dataset: MiningDataset,
    now: str,
) -> int:
    all_site_ids = set(dataset.sites)
    selected = selected_pair_features(dataset, all_site_ids)
    candidates: list[dict[str, Any]] = []
    candidates.extend(cooccurrences_for_site_set(dataset, selected, all_site_ids, "ALL", now))
    industries = sorted({site.industry for site in dataset.sites.values()})
    for industry in industries:
        site_ids = {site.site_id for site in dataset.sites.values() if site.industry == industry}
        if len(site_ids) >= 12:
            candidates.extend(cooccurrences_for_site_set(dataset, selected, site_ids, industry, now))

    candidates.sort(
        key=lambda row: (
            row["industry"] != "ALL",
            -row["confidence"],
            -abs(row["phi"]),
            -row["lift"],
            -row["support"],
        )
    )
    inserts = 0
    for row in candidates[:1500]:
        conn.execute(
            """
            INSERT INTO pattern_cooccurrences
            (feature_a, feature_b, industry, support, sample_size,
             support_prevalence, confidence_a_to_b, confidence_b_to_a, lift,
             phi, chi_square, p_value, confidence, first_observed_at,
             last_observed_at, supporting_sites_json, example_observations_json,
             updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(feature_a, feature_b, industry)
            DO UPDATE SET
                support = excluded.support,
                sample_size = excluded.sample_size,
                support_prevalence = excluded.support_prevalence,
                confidence_a_to_b = excluded.confidence_a_to_b,
                confidence_b_to_a = excluded.confidence_b_to_a,
                lift = excluded.lift,
                phi = excluded.phi,
                chi_square = excluded.chi_square,
                p_value = excluded.p_value,
                confidence = excluded.confidence,
                first_observed_at = excluded.first_observed_at,
                last_observed_at = excluded.last_observed_at,
                supporting_sites_json = excluded.supporting_sites_json,
                example_observations_json = excluded.example_observations_json,
                updated_at = excluded.updated_at
            """,
            (
                row["feature_a"],
                row["feature_b"],
                row["industry"],
                row["support"],
                row["sample_size"],
                row["support_prevalence"],
                row["confidence_a_to_b"],
                row["confidence_b_to_a"],
                row["lift"],
                row["phi"],
                row["chi_square"],
                row["p_value"],
                row["confidence"],
                row["first_observed_at"],
                row["last_observed_at"],
                json.dumps(row["supporting_sites"], sort_keys=True),
                json.dumps(row["example_observations"], sort_keys=True),
                now,
            ),
        )
        inserts += 1
    conn.commit()
    return inserts


def selected_pair_features(dataset: MiningDataset, site_ids: set[int]) -> list[str]:
    scored: list[tuple[float, str]] = []
    n = len(site_ids)
    for signal, sites in dataset.signal_sites.items():
        support = len(sites & site_ids)
        if support < MIN_PAIR_SUPPORT_ALL:
            continue
        prevalence = support / n if n else 0
        if not 0.05 <= prevalence <= 0.95:
            continue
        score = min(prevalence, 1 - prevalence) * math.log1p(dataset.signal_observation_count[signal])
        scored.append((score, signal))
    scored.sort(reverse=True)
    return [signal for _, signal in scored[:MAX_PAIR_FEATURES]]


def cooccurrences_for_site_set(
    dataset: MiningDataset,
    selected: list[str],
    site_ids: set[int],
    industry: str,
    now: str,
) -> list[dict[str, Any]]:
    n = len(site_ids)
    min_support = MIN_PAIR_SUPPORT_ALL if industry == "ALL" else MIN_PAIR_SUPPORT_INDUSTRY
    results: list[dict[str, Any]] = []
    for i, feature_a in enumerate(selected):
        a_sites = dataset.signal_sites.get(feature_a, set()) & site_ids
        if len(a_sites) < min_support:
            continue
        for feature_b in selected[i + 1 :]:
            if trivial_pair(feature_a, feature_b):
                continue
            b_sites = dataset.signal_sites.get(feature_b, set()) & site_ids
            if len(b_sites) < min_support:
                continue
            both = a_sites & b_sites
            support = len(both)
            if support < min_support:
                continue
            stats = pair_stats(len(a_sites), len(b_sites), support, n)
            if not is_significant_pair(stats, support, n):
                continue
            supporting_sites = [
                {
                    "site_id": site_id,
                    "domain": dataset.sites[site_id].domain,
                    "industry": dataset.sites[site_id].industry,
                }
                for site_id in sorted(both)[:8]
            ]
            first_values = [
                dataset.signal_first_seen.get((feature_a, industry)),
                dataset.signal_first_seen.get((feature_b, industry)),
            ]
            last_values = [
                dataset.signal_last_seen.get((feature_a, industry)),
                dataset.signal_last_seen.get((feature_b, industry)),
            ]
            results.append(
                {
                    "feature_a": feature_a,
                    "feature_b": feature_b,
                    "industry": industry,
                    "support": support,
                    "sample_size": n,
                    "support_prevalence": support / n,
                    "confidence_a_to_b": stats["confidence_a_to_b"],
                    "confidence_b_to_a": stats["confidence_b_to_a"],
                    "lift": stats["lift"],
                    "phi": stats["phi"],
                    "chi_square": stats["chi_square"],
                    "p_value": stats["p_value"],
                    "confidence": pair_confidence(stats, support, n),
                    "first_observed_at": min([value for value in first_values if value], default=None),
                    "last_observed_at": max([value for value in last_values if value], default=None),
                    "supporting_sites": supporting_sites,
                    "example_observations": supporting_sites,
                    "updated_at": now,
                }
            )
    return results


def pair_stats(a_count: int, b_count: int, both_count: int, n: int) -> dict[str, float]:
    n11 = both_count
    n10 = a_count - both_count
    n01 = b_count - both_count
    n00 = n - n11 - n10 - n01
    denominator = math.sqrt((n11 + n10) * (n01 + n00) * (n11 + n01) * (n10 + n00))
    phi = ((n11 * n00) - (n10 * n01)) / denominator if denominator else 0.0
    chi_square = n * phi * phi
    p_value = chi_square_p_value_df1(chi_square)
    pa = a_count / n if n else 0
    pb = b_count / n if n else 0
    pab = both_count / n if n else 0
    lift = pab / (pa * pb) if pa and pb else 0.0
    return {
        "confidence_a_to_b": n11 / a_count if a_count else 0.0,
        "confidence_b_to_a": n11 / b_count if b_count else 0.0,
        "lift": lift,
        "phi": phi,
        "chi_square": chi_square,
        "p_value": p_value,
    }


def trivial_pair(feature_a: str, feature_b: str) -> bool:
    base_a = signal_base(feature_a)
    base_b = signal_base(feature_b)
    if base_a == base_b:
        return True
    if feature_a.startswith(base_b + ">=") or feature_b.startswith(base_a + ">="):
        return True
    family_a = metric_family(feature_a)
    family_b = metric_family(feature_b)
    if family_a and family_a == family_b:
        return True
    if {feature_a, feature_b} == {"site_llms_txt_present", "site_llms_txt_valid"}:
        return True
    if feature_a.startswith("open_graph_tag:") and feature_b.startswith("open_graph_tag:"):
        return open_graph_family(feature_a) == open_graph_family(feature_b)
    breadcrumb_a = "breadcrumb" in feature_a.lower()
    breadcrumb_b = "breadcrumb" in feature_b.lower()
    if breadcrumb_a and breadcrumb_b and not (
        feature_a.startswith("schema_type:") or feature_b.startswith("schema_type:")
    ):
        return True
    schema_a = feature_a in {"page_schema_present", "site_schema_page_coverage"} or feature_a.startswith(
        "site_schema_page_coverage>="
    )
    schema_b = feature_b in {"page_schema_present", "site_schema_page_coverage"} or feature_b.startswith(
        "site_schema_page_coverage>="
    )
    return schema_a and schema_b


def signal_base(signal: str) -> str:
    if ">=" in signal:
        return signal.split(">=", 1)[0]
    return signal


def open_graph_family(signal: str) -> str:
    suffix = signal.split("open_graph_tag:", 1)[-1]
    parts = suffix.split(":")
    return ":".join(parts[:2]) if len(parts) >= 2 else suffix


def metric_family(signal: str) -> str | None:
    lowered = signal.lower()
    families = {
        "hreflang": ["hreflang"],
        "url_depth": ["url_depth", "site_avg_url_depth", "site_max_url_depth"],
        "word_count": ["word_count"],
        "internal_links": ["internal_link_count"],
        "navigation_links": ["navigation_link_count"],
        "h1": ["h1_count"],
        "page_count": ["site_page_count_estimate", "site_pages_crawled"],
        "sitemap": ["sitemap_url_count", "robots_sitemap_count"],
    }
    for family, markers in families.items():
        if any(marker in lowered for marker in markers):
            return family
    return None


def is_significant_pair(stats: dict[str, float], support: int, n: int) -> bool:
    if n < 12:
        return False
    return (
        stats["p_value"] <= 0.05
        and stats["phi"] > 0
        and (stats["lift"] >= 1.2 or stats["phi"] >= 0.18)
        and support / n >= 0.03
    )


def pair_confidence(stats: dict[str, float], support: int, n: int) -> float:
    support_score = min(1.0, support / max(1, n * 0.15))
    effect_score = min(1.0, max(0.0, stats["phi"]) * 3)
    p_score = max(0.0, min(1.0, -math.log10(max(stats["p_value"], 1e-12)) / 6))
    return round((0.35 * support_score) + (0.4 * effect_score) + (0.25 * p_score), 3)


def compute_site_clusters(
    conn: sqlite3.Connection,
    dataset: MiningDataset,
    now: str,
) -> int:
    site_ids = sorted(dataset.sites)
    if len(site_ids) < 4:
        return 0
    cluster_features = selected_cluster_features(dataset)
    if not cluster_features:
        return 0
    site_vectors = {
        site_id: dataset.sites[site_id].signals & cluster_features for site_id in site_ids
    }
    k = min(6, max(2, round(math.sqrt(len(site_ids) / 12))))
    centroids = initial_centroids(site_ids, site_vectors, k)
    assignments: dict[int, int] = {}
    for _ in range(8):
        assignments = {
            site_id: best_centroid(site_vectors[site_id], centroids) for site_id in site_ids
        }
        new_centroids = recompute_centroids(assignments, site_vectors, k)
        if new_centroids == centroids:
            break
        centroids = new_centroids

    cluster_run_id = str(uuid.uuid4())
    overall_prevalence = signal_prevalence(dataset.signal_sites, set(site_ids))
    clusters: dict[int, list[int]] = defaultdict(list)
    for site_id, label in assignments.items():
        clusters[label].append(site_id)

    for label, members in sorted(clusters.items()):
        member_set = set(members)
        profile = cluster_profile(dataset, member_set, overall_prevalence, cluster_features)
        conn.execute(
            """
            INSERT INTO site_cluster_profiles
            (cluster_run_id, cluster_label, site_count, industries_json,
             top_features_json, distinguishing_features_json, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cluster_run_id,
                label,
                len(members),
                json.dumps(profile["industries"], sort_keys=True),
                json.dumps(profile["top_features"], sort_keys=True),
                json.dumps(profile["distinguishing_features"], sort_keys=True),
                now,
            ),
        )
        distinguishing = json.dumps(profile["distinguishing_features"][:8], sort_keys=True)
        for site_id in members:
            site = dataset.sites[site_id]
            similarity = jaccard_similarity(site_vectors[site_id], centroids[label])
            conn.execute(
                """
                INSERT INTO site_clusters
                (cluster_run_id, site_id, domain, industry, cluster_label,
                 similarity, signal_count, distinguishing_features_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cluster_run_id,
                    site.site_id,
                    site.domain,
                    site.industry,
                    label,
                    similarity,
                    len(site.signals),
                    distinguishing,
                    now,
                ),
            )
    conn.commit()
    return len(clusters)


def selected_cluster_features(dataset: MiningDataset) -> set[str]:
    all_sites = set(dataset.sites)
    scored: list[tuple[float, str]] = []
    n = len(all_sites)
    for signal, sites in dataset.signal_sites.items():
        prevalence = len(sites & all_sites) / n if n else 0
        if 0.05 <= prevalence <= 0.95:
            score = min(prevalence, 1 - prevalence) * math.log1p(dataset.signal_observation_count[signal])
            scored.append((score, signal))
    scored.sort(reverse=True)
    return {signal for _, signal in scored[:MAX_CLUSTER_FEATURES]}


def initial_centroids(
    site_ids: list[int],
    site_vectors: dict[int, set[str]],
    k: int,
) -> list[set[str]]:
    ordered = sorted(site_ids, key=lambda site_id: (-len(site_vectors[site_id]), site_id))
    centroids = [set(site_vectors[ordered[0]])]
    while len(centroids) < k:
        best_site = max(
            ordered,
            key=lambda site_id: min(
                1 - jaccard_similarity(site_vectors[site_id], centroid) for centroid in centroids
            ),
        )
        candidate = set(site_vectors[best_site])
        if candidate in centroids:
            break
        centroids.append(candidate)
    while len(centroids) < k:
        centroids.append(set())
    return centroids


def best_centroid(vector: set[str], centroids: list[set[str]]) -> int:
    return max(
        range(len(centroids)),
        key=lambda index: (jaccard_similarity(vector, centroids[index]), -index),
    )


def recompute_centroids(
    assignments: dict[int, int],
    site_vectors: dict[int, set[str]],
    k: int,
) -> list[set[str]]:
    centroids: list[set[str]] = []
    for label in range(k):
        members = [site_id for site_id, assigned in assignments.items() if assigned == label]
        if not members:
            centroids.append(set())
            continue
        counts: Counter[str] = Counter()
        for site_id in members:
            counts.update(site_vectors[site_id])
        centroid = {
            signal
            for signal, count in counts.items()
            if count / len(members) >= 0.5
        }
        if not centroid:
            centroid = {signal for signal, _ in counts.most_common(8)}
        centroids.append(centroid)
    return centroids


def cluster_profile(
    dataset: MiningDataset,
    member_set: set[int],
    overall_prevalence: dict[str, float],
    cluster_features: set[str],
) -> dict[str, Any]:
    industry_counts = Counter(dataset.sites[site_id].industry for site_id in member_set)
    feature_counts: Counter[str] = Counter()
    for site_id in member_set:
        feature_counts.update(dataset.sites[site_id].signals & cluster_features)
    top_features = [
        {"feature_key": signal, "prevalence": round(count / len(member_set), 3)}
        for signal, count in feature_counts.most_common(12)
    ]
    distinguishing = []
    for signal, count in feature_counts.items():
        cluster_prevalence = count / len(member_set)
        deviation = cluster_prevalence - overall_prevalence.get(signal, 0.0)
        if deviation > 0.1:
            distinguishing.append(
                {
                    "feature_key": signal,
                    "cluster_prevalence": round(cluster_prevalence, 3),
                    "overall_prevalence": round(overall_prevalence.get(signal, 0.0), 3),
                    "deviation": round(deviation, 3),
                }
            )
    distinguishing.sort(key=lambda row: (-row["deviation"], -row["cluster_prevalence"], row["feature_key"]))
    return {
        "industries": dict(industry_counts),
        "top_features": top_features,
        "distinguishing_features": distinguishing[:15],
    }


def signal_prevalence(signal_sites: dict[str, set[int]], site_ids: set[int]) -> dict[str, float]:
    n = len(site_ids)
    return {
        signal: len(sites & site_ids) / n if n else 0.0
        for signal, sites in signal_sites.items()
    }


def jaccard_similarity(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 1.0
    union = a | b
    return len(a & b) / len(union) if union else 0.0


def compute_signal_trends(conn: sqlite3.Connection, now: str) -> int:
    current_patterns = conn.execute(
        """
        SELECT feature_key, industry, first_seen_at, last_seen_at
        FROM patterns
        WHERE source_dataset = 'observatory'
        """
    ).fetchall()
    inserts = 0
    for pattern in current_patterns:
        points = conn.execute(
            """
            SELECT computed_at, prevalence, frequency, sample_size, confidence
            FROM pattern_snapshots
            WHERE feature_key = ? AND industry = ?
              AND source_dataset = 'observatory'
            ORDER BY computed_at ASC, snapshot_id ASC
            """,
            (pattern["feature_key"], pattern["industry"]),
        ).fetchall()
        if not points:
            continue
        compact = compact_trend_points(points)
        first_prevalence = float(compact[0]["prevalence"])
        latest_prevalence = float(compact[-1]["prevalence"])
        delta = latest_prevalence - first_prevalence
        slope = linear_slope([float(row["prevalence"]) for row in compact])
        direction = trend_direction(delta, slope, len(compact))
        confidence = trend_confidence(delta, len(compact))
        conn.execute(
            """
            INSERT INTO signal_trends
            (feature_key, industry, points_json, first_prevalence,
             latest_prevalence, delta, slope, direction, confidence,
             first_observed_at, last_observed_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(feature_key, industry)
            DO UPDATE SET
                points_json = excluded.points_json,
                first_prevalence = excluded.first_prevalence,
                latest_prevalence = excluded.latest_prevalence,
                delta = excluded.delta,
                slope = excluded.slope,
                direction = excluded.direction,
                confidence = excluded.confidence,
                first_observed_at = excluded.first_observed_at,
                last_observed_at = excluded.last_observed_at,
                updated_at = excluded.updated_at
            """,
            (
                pattern["feature_key"],
                pattern["industry"],
                json.dumps(compact[-30:], sort_keys=True),
                first_prevalence,
                latest_prevalence,
                delta,
                slope,
                direction,
                confidence,
                pattern["first_seen_at"],
                pattern["last_seen_at"],
                now,
            ),
        )
        inserts += 1
    conn.commit()
    return inserts


def compact_trend_points(points: list[sqlite3.Row]) -> list[dict[str, Any]]:
    compact: dict[str, dict[str, Any]] = {}
    for row in points:
        compact[row["computed_at"]] = {
            "computed_at": row["computed_at"],
            "prevalence": round(float(row["prevalence"]), 5),
            "frequency": int(row["frequency"]),
            "sample_size": int(row["sample_size"]),
            "confidence": round(float(row["confidence"]), 3),
        }
    return [compact[key] for key in sorted(compact)]


def linear_slope(values: list[float]) -> float:
    n = len(values)
    if n < 2:
        return 0.0
    mean_x = (n - 1) / 2
    mean_y = sum(values) / n
    denominator = sum((index - mean_x) ** 2 for index in range(n))
    if denominator == 0:
        return 0.0
    return sum((index - mean_x) * (value - mean_y) for index, value in enumerate(values)) / denominator


def trend_direction(delta: float, slope: float, point_count: int) -> str:
    if point_count < 2:
        return "insufficient_history"
    if delta >= 0.05 and slope > 0:
        return "increasing"
    if delta <= -0.05 and slope < 0:
        return "decreasing"
    if abs(delta) < 0.025:
        return "stable"
    return "mixed"


def trend_confidence(delta: float, point_count: int) -> float:
    if point_count < 2:
        return 0.2
    return round(min(1.0, 0.3 + (min(point_count, 10) * 0.05) + min(0.45, abs(delta) * 2)), 3)


def top_performer_distinctions(dataset: MiningDataset) -> list[dict[str, Any]]:
    return []


def store_top_performer_patterns(
    conn: sqlite3.Connection,
    findings: list[dict[str, Any]],
    now: str,
) -> None:
    rows_to_insert = []
    for row in findings:
        signal = row["feature_key"]
        rows_to_insert.append(
            (
                signal,
                row["top_prevalence"],
                row["rest_prevalence"],
                row["delta"],
                row["z_score"],
                row["p_value"],
                row["top_support"],
                row["top_sample_size"],
                row["confidence"],
                json.dumps(evidence_samples(conn, signal, None, 5), sort_keys=True),
                now,
            )
        )
    conn.executemany(
        """
        INSERT INTO top_performer_patterns
        (feature_key, top_prevalence, rest_prevalence, delta, z_score, p_value,
         top_support, top_sample_size, confidence, evidence_sample_json, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(feature_key)
        DO UPDATE SET
            top_prevalence = excluded.top_prevalence,
            rest_prevalence = excluded.rest_prevalence,
            delta = excluded.delta,
            z_score = excluded.z_score,
            p_value = excluded.p_value,
            top_support = excluded.top_support,
            top_sample_size = excluded.top_sample_size,
            confidence = excluded.confidence,
            evidence_sample_json = excluded.evidence_sample_json,
            updated_at = excluded.updated_at
        """,
        rows_to_insert,
    )


def write_discovery_report(
    conn: sqlite3.Connection,
    report_path: Path,
    dataset: MiningDataset,
    top_performer_findings: list[dict[str, Any]],
    generated_at: str,
) -> str:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    universal = rows(
        conn.execute(
            """
            SELECT feature_key, prevalence, frequency, sample_size, confidence,
                   supporting_observations, trend
            FROM patterns
            WHERE industry = 'ALL'
              AND source_dataset = 'observatory'
              AND prevalence >= 0.95
            ORDER BY prevalence DESC, supporting_observations DESC, feature_key
            LIMIT 30
            """
        ).fetchall()
    )
    cooccurrences = rows(
        conn.execute(
            """
            SELECT feature_a, feature_b, industry, support, sample_size,
                   support_prevalence, confidence_a_to_b, confidence_b_to_a,
                   lift, phi, p_value, confidence
            FROM pattern_cooccurrences
            WHERE industry = 'ALL'
              AND source_dataset = 'observatory'
            ORDER BY confidence DESC, lift DESC, support DESC
            LIMIT 12
            """
        ).fetchall()
    )
    industry_specific = rows(
        conn.execute(
            """
            SELECT feature_key, industry, prevalence, overall_prevalence,
                   deviation, z_score, p_value, significance, confidence,
                   supporting_observations
            FROM industry_baselines
            WHERE significance IN ('industry_specific', 'overrepresented')
              AND source_dataset = 'observatory'
            ORDER BY CASE significance WHEN 'industry_specific' THEN 0 ELSE 1 END,
                     ABS(z_score) DESC, deviation DESC
            LIMIT 20
            """
        ).fetchall()
    )
    emerging = rows(
        conn.execute(
            """
            SELECT feature_key, industry, first_prevalence, latest_prevalence,
                   delta, slope, direction, confidence
            FROM signal_trends
            WHERE direction = 'increasing'
              AND source_dataset = 'observatory'
            ORDER BY delta DESC, confidence DESC
            LIMIT 15
            """
        ).fetchall()
    )
    clusters = rows(
        conn.execute(
            """
            SELECT cluster_label, site_count, industries_json,
                   top_features_json, distinguishing_features_json
            FROM site_cluster_profiles
            WHERE cluster_run_id = (
                SELECT cluster_run_id
                FROM site_cluster_profiles
                WHERE source_dataset = 'observatory'
                ORDER BY updated_at DESC
                LIMIT 1
            )
              AND source_dataset = 'observatory'
            ORDER BY cluster_label
            """
        ).fetchall()
    )

    lines = [
        "# SEO Skytree Pattern Discoveries",
        "",
        f"Generated: {generated_at}",
        "",
        "This report is generated only from Observatory sites that are explicitly eligible for mining. Audit targets and unverified crawls are excluded.",
        f"Verified Observatory sites: {len(dataset.sites)}",
        f"Signals mined: {len(dataset.signal_sites)}",
        "",
        "Evidence links point to source pages and to the local observatory API. Start the dashboard with `python run_skytree.py serve` to open local evidence API links.",
        "",
        "## Patterns On At Least 95% Of Sites",
    ]
    if universal:
        for row in universal:
            lines.extend(
                [
                    f"- `{row['feature_key']}`: prevalence {row['prevalence']:.3f} "
                    f"({row['frequency']}/{row['sample_size']} sites), confidence {row['confidence']:.3f}, "
                    f"supporting observations {row['supporting_observations']}. "
                    f"{pattern_api_link(row['feature_key'])}",
                    f"  Evidence: {evidence_markdown(conn, row['feature_key'])}",
                ]
            )
    else:
        lines.append("- No signal currently crosses the 95% threshold after value-level signal expansion.")

    lines.extend(["", "## Statistically Significant Co-Occurring Patterns"])
    if cooccurrences:
        for row in cooccurrences:
            lines.extend(
                [
                    f"- `{row['feature_a']}` + `{row['feature_b']}`: support {row['support']}/{row['sample_size']} "
                    f"({row['support_prevalence']:.3f}), lift {row['lift']:.2f}, phi {row['phi']:.3f}, "
                    f"p={row['p_value']:.4g}, confidence {row['confidence']:.3f}. "
                    f"{pattern_api_link(row['feature_a'])} / {pattern_api_link(row['feature_b'])}",
                    f"  Evidence A: {evidence_markdown(conn, row['feature_a'], limit=2)}",
                    f"  Evidence B: {evidence_markdown(conn, row['feature_b'], limit=2)}",
                ]
            )
    else:
        lines.append("- No co-occurring pairs met the current support and significance thresholds.")

    lines.extend(
        [
            "",
            "## Top Performer Distinctions",
            "",
            "Top performer distinctions are disabled unless outcome-supported winner/control tiers exist. Skytree no longer uses signal richness as a success proxy.",
        ]
    )
    if top_performer_findings:
        for row in top_performer_findings[:15]:
            lines.extend(
                [
                    f"- `{row['feature_key']}`: top-quartile prevalence {row['top_prevalence']:.3f}, "
                    f"rest prevalence {row['rest_prevalence']:.3f}, delta {row['delta']:.3f}, "
                    f"p={row['p_value']:.4g}, confidence {row['confidence']:.3f}. "
                    f"{pattern_api_link(row['feature_key'])}",
                    f"  Evidence: {evidence_markdown(conn, row['feature_key'])}",
                ]
            )
    else:
        lines.append("- No outcome-supported top-performer distinctions are available in this pattern run.")

    lines.extend(["", "## Industry-Specific Patterns"])
    if industry_specific:
        for row in industry_specific:
            lines.extend(
                [
                    f"- `{row['feature_key']}` in `{row['industry']}`: prevalence {row['prevalence']:.3f}, "
                    f"overall {row['overall_prevalence']:.3f}, deviation {row['deviation']:.3f}, "
                    f"z={row['z_score']:.2f}, p={row['p_value']:.4g}, label `{row['significance']}`. "
                    f"{pattern_api_link(row['feature_key'], row['industry'])}",
                    f"  Evidence: {evidence_markdown(conn, row['feature_key'], row['industry'])}",
                ]
            )
    else:
        lines.append("- No industry-specific pattern passed the current statistical threshold.")

    lines.extend(["", "## Rapidly Emerging Signals"])
    if emerging:
        for row in emerging:
            lines.extend(
                [
                    f"- `{row['feature_key']}` ({row['industry']}): {row['first_prevalence']:.3f} -> "
                    f"{row['latest_prevalence']:.3f}, delta {row['delta']:.3f}, direction `{row['direction']}`, "
                    f"confidence {row['confidence']:.3f}. {pattern_api_link(row['feature_key'], row['industry'])}",
                    f"  Evidence: {evidence_markdown(conn, row['feature_key'], None if row['industry'] == 'ALL' else row['industry'])}",
                ]
            )
    else:
        lines.append("- Trend history is not yet deep enough to mark a rapidly emerging signal with confidence.")

    lines.extend(["", "## Website Clusters"])
    if clusters:
        for row in clusters:
            top_features = json.loads(row["top_features_json"] or "[]")[:5]
            distinguishing = json.loads(row["distinguishing_features_json"] or "[]")[:5]
            industries = json.loads(row["industries_json"] or "{}")
            lines.append(
                f"- Cluster {row['cluster_label']}: {row['site_count']} sites; industries {industries}; "
                f"top features {top_features}; distinguishing features {distinguishing}."
            )
    else:
        lines.append("- Clusters were not computed for this corpus.")

    lines.extend(
        [
            "",
            "## Example Non-Trivial Discoveries",
            "",
            "These examples come from co-occurrence, industry-baseline, and cluster calculations rather than single-feature frequency counts.",
        ]
    )
    for row in cooccurrences[:3]:
        lines.append(
            f"- Co-occurrence: `{row['feature_a']}` and `{row['feature_b']}` appear together with "
            f"lift {row['lift']:.2f} and p={row['p_value']:.4g}."
        )
    for row in industry_specific[:3]:
        lines.append(
            f"- Industry deviation: `{row['feature_key']}` is `{row['significance']}` in `{row['industry']}` "
            f"with deviation {row['deviation']:.3f} from the corpus baseline."
        )
    if clusters:
        first_cluster = clusters[0]
        lines.append(
            f"- Cluster structure: cluster {first_cluster['cluster_label']} groups {first_cluster['site_count']} sites "
            "by shared signal vectors, not industry labels alone."
        )

    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(report_path)


def evidence_samples(
    conn: sqlite3.Connection | None,
    signal: str,
    industry: str | None = None,
    limit: int = MAX_REPORT_EVIDENCE,
) -> list[dict[str, Any]]:
    if conn is None:
        return []
    clauses = ["pso.signal_key = ?", "pso.source_dataset = 'observatory'"]
    params: list[Any] = [signal]
    if industry:
        clauses.append("s.industry = ?")
        params.append(industry)
    where = " AND ".join(clauses)
    return rows(
        conn.execute(
            f"""
            SELECT o.observation_id, e.evidence_id, s.domain, s.industry,
                   pso.source_url, e.evidence_text, o.confidence,
                   o.evidence_quality
            FROM pattern_signal_observations pso
            JOIN observations o ON o.observation_id = pso.observation_id
            JOIN evidence e ON e.evidence_id = o.evidence_id
            JOIN sites s ON s.site_id = pso.site_id
            WHERE {where}
            ORDER BY o.evidence_quality DESC, o.confidence DESC, s.domain
            LIMIT ?
            """,
            params + [limit],
        ).fetchall()
    )


def evidence_markdown(
    conn: sqlite3.Connection,
    signal: str,
    industry: str | None = None,
    limit: int = MAX_REPORT_EVIDENCE,
) -> str:
    samples = evidence_samples(conn, signal, industry, limit)
    if not samples:
        return "No evidence samples available."
    parts = []
    for sample in samples:
        url = sample["source_url"]
        domain = sample["domain"]
        parts.append(f"[{domain}]({url})")
    return ", ".join(parts)


def pattern_api_link(feature_key: str, industry: str | None = None) -> str:
    query = {"feature": feature_key}
    if industry and industry != "ALL":
        query["industry"] = industry
    url = f"{DASHBOARD_BASE_URL}/api/pattern-evidence?{urllib.parse.urlencode(query)}"
    return f"[evidence API]({url})"


def is_present(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value > 0
    if isinstance(value, (list, dict)):
        return len(value) > 0
    if isinstance(value, str):
        cleaned = value.strip().lower()
        return cleaned not in {"", "false", "none", "null", "0", "[]", "{}"}
    return bool(value)


def wilson_interval(successes: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return 0.0, 0.0
    p = successes / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    margin = z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n) / denom
    return max(0.0, center - margin), min(1.0, center + margin)


def confidence_score(sample_size: int, ci_width: float) -> float:
    size_score = min(1.0, sample_size / 100)
    width_score = max(0.0, 1 - ci_width)
    return round((0.55 * size_score) + (0.45 * width_score), 3)


def pattern_confidence(successes: int, sample_size: int, ci_width: float) -> float:
    if sample_size == 0:
        return 0.0
    size_score = min(1.0, sample_size / 100)
    support_score = min(1.0, successes / 30)
    width_score = max(0.0, 1 - ci_width)
    return round((0.3 * size_score) + (0.3 * support_score) + (0.4 * width_score), 3)


def compute_trend(
    conn: sqlite3.Connection, feature_key: str, industry: str, current_prevalence: float
) -> str:
    previous = conn.execute(
        """
        SELECT prevalence
        FROM pattern_snapshots
        WHERE feature_key = ? AND industry = ?
          AND source_dataset = 'observatory'
        ORDER BY computed_at DESC, snapshot_id DESC
        LIMIT 1
        """,
        (feature_key, industry),
    ).fetchone()
    if not previous:
        return "insufficient_history"
    delta = current_prevalence - float(previous["prevalence"])
    if abs(delta) < 0.025:
        return "stable"
    if delta > 0:
        return "increasing"
    return "decreasing"


def two_proportion_z_test(
    successes_a: int,
    sample_a: int,
    successes_b: int,
    sample_b: int,
) -> tuple[float, float]:
    if sample_a == 0 or sample_b == 0:
        return 0.0, 1.0
    p_a = successes_a / sample_a
    p_b = successes_b / sample_b
    pooled = (successes_a + successes_b) / (sample_a + sample_b)
    variance = pooled * (1 - pooled) * ((1 / sample_a) + (1 / sample_b))
    if variance <= 0:
        return 0.0, 1.0
    z_score = (p_a - p_b) / math.sqrt(variance)
    return z_score, normal_two_tailed_p_value(z_score)


def normal_two_tailed_p_value(z_score: float) -> float:
    return math.erfc(abs(z_score) / math.sqrt(2))


def chi_square_p_value_df1(chi_square: float) -> float:
    return math.erfc(math.sqrt(max(0.0, chi_square) / 2))


def rows(items: list[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(item) for item in items]
