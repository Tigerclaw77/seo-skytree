from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


DEFAULT_DB_PATH = Path("data/skytree.sqlite3")


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def connect(db_path: str | Path = DEFAULT_DB_PATH) -> sqlite3.Connection:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS sites (
            site_id INTEGER PRIMARY KEY AUTOINCREMENT,
            domain TEXT NOT NULL UNIQUE,
            root_url TEXT NOT NULL,
            industry TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS site_dataset_memberships (
            site_id INTEGER PRIMARY KEY REFERENCES sites(site_id),
            dataset TEXT NOT NULL DEFAULT 'unverified',
            status TEXT NOT NULL DEFAULT 'unverified',
            inclusion_reason TEXT NOT NULL DEFAULT '',
            inclusion_source TEXT NOT NULL DEFAULT '',
            evidence_json TEXT NOT NULL DEFAULT '{}',
            manual_approved INTEGER NOT NULL DEFAULT 0,
            verified_winner INTEGER NOT NULL DEFAULT 0,
            outcome_supported INTEGER NOT NULL DEFAULT 0,
            eligible_for_mining INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS audit_targets (
            audit_target_id TEXT PRIMARY KEY,
            site_id INTEGER REFERENCES sites(site_id),
            canonical_domain TEXT NOT NULL UNIQUE,
            industry TEXT NOT NULL,
            client_name TEXT NOT NULL DEFAULT '',
            first_analysis_id TEXT,
            latest_analysis_id TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS candidate_sources (
            source_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            source_type TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            source_url TEXT NOT NULL DEFAULT '',
            trust_level TEXT NOT NULL DEFAULT 'unverified',
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(name, source_type)
        );

        CREATE TABLE IF NOT EXISTS observatory_candidates (
            candidate_id TEXT PRIMARY KEY,
            site_id INTEGER NOT NULL UNIQUE REFERENCES sites(site_id),
            domain TEXT NOT NULL,
            industry TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'candidate',
            discovery_source_id TEXT REFERENCES candidate_sources(source_id),
            discovery_source TEXT NOT NULL,
            discovery_method TEXT NOT NULL,
            discovery_reason TEXT NOT NULL,
            geography TEXT NOT NULL DEFAULT '',
            business_size TEXT NOT NULL DEFAULT '',
            website_type TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            metadata_json TEXT NOT NULL DEFAULT '{}',
            discovered_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS candidate_evidence (
            evidence_record_id TEXT PRIMARY KEY,
            site_id INTEGER NOT NULL REFERENCES sites(site_id),
            candidate_id TEXT REFERENCES observatory_candidates(candidate_id),
            domain TEXT NOT NULL,
            industry TEXT NOT NULL,
            evidence_type TEXT NOT NULL,
            metric_key TEXT NOT NULL DEFAULT '',
            metric_value REAL,
            metric_text TEXT,
            source TEXT NOT NULL,
            source_url TEXT NOT NULL DEFAULT '',
            collection_method TEXT NOT NULL,
            confidence REAL NOT NULL,
            observed_at TEXT NOT NULL,
            evidence_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS observatory_admissions (
            admission_id TEXT PRIMARY KEY,
            candidate_id TEXT NOT NULL REFERENCES observatory_candidates(candidate_id),
            site_id INTEGER NOT NULL REFERENCES sites(site_id),
            domain TEXT NOT NULL,
            industry TEXT NOT NULL,
            evidence_summary_json TEXT NOT NULL DEFAULT '{}',
            confidence REAL NOT NULL DEFAULT 0,
            admission_recommendation TEXT NOT NULL,
            human_review_status TEXT NOT NULL DEFAULT 'pending',
            decision TEXT NOT NULL DEFAULT 'pending',
            admission_reason TEXT NOT NULL DEFAULT '',
            reviewer TEXT NOT NULL DEFAULT '',
            admission_rule_version TEXT NOT NULL DEFAULT '2026-06-30',
            eligible_for_mining INTEGER NOT NULL DEFAULT 0,
            reviewed_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS observatory_health_snapshots (
            snapshot_id TEXT PRIMARY KEY,
            computed_at TEXT NOT NULL,
            verified_members INTEGER NOT NULL,
            candidates INTEGER NOT NULL,
            proxy_only INTEGER NOT NULL,
            pending_review INTEGER NOT NULL,
            direct_outcome_evidence_sites INTEGER NOT NULL,
            imported_evidence_sites INTEGER NOT NULL,
            manual_evidence_sites INTEGER NOT NULL,
            fresh_evidence_sites INTEGER NOT NULL,
            industries_represented INTEGER NOT NULL,
            quality_pass INTEGER NOT NULL,
            metrics_json TEXT NOT NULL DEFAULT '{}'
        );

        CREATE TABLE IF NOT EXISTS extraction_runs (
            run_id TEXT PRIMARY KEY,
            site_id INTEGER NOT NULL REFERENCES sites(site_id),
            started_at TEXT NOT NULL,
            completed_at TEXT,
            status TEXT NOT NULL,
            dataset_role TEXT NOT NULL DEFAULT 'unverified',
            max_pages INTEGER NOT NULL,
            pages_crawled INTEGER NOT NULL DEFAULT 0,
            error_count INTEGER NOT NULL DEFAULT 0,
            errors_json TEXT NOT NULL DEFAULT '[]',
            crawler_version TEXT NOT NULL,
            primary_failure_reason TEXT,
            failure_category_counts_json TEXT NOT NULL DEFAULT '{}',
            rendered_pages INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS pages (
            page_id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL REFERENCES extraction_runs(run_id),
            site_id INTEGER NOT NULL REFERENCES sites(site_id),
            url TEXT NOT NULL,
            final_url TEXT,
            status_code INTEGER,
            content_type TEXT,
            page_type TEXT,
            title TEXT,
            canonical_url TEXT,
            raw_html_path TEXT,
            fetched_at TEXT NOT NULL,
            html_hash TEXT,
            text_hash TEXT,
            word_count INTEGER,
            fetch_method TEXT NOT NULL DEFAULT 'http',
            failure_reason TEXT,
            cloudflare_challenge INTEGER NOT NULL DEFAULT 0,
            soft_block INTEGER NOT NULL DEFAULT 0,
            rendered INTEGER NOT NULL DEFAULT 0,
            UNIQUE(run_id, url)
        );

        CREATE TABLE IF NOT EXISTS evidence (
            evidence_id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL REFERENCES extraction_runs(run_id),
            site_id INTEGER NOT NULL REFERENCES sites(site_id),
            page_id INTEGER REFERENCES pages(page_id),
            feature_key TEXT NOT NULL,
            source_url TEXT NOT NULL,
            extraction_method TEXT NOT NULL,
            evidence_text TEXT NOT NULL,
            raw_value TEXT NOT NULL,
            observed_at TEXT NOT NULL,
            confidence REAL NOT NULL,
            completeness_score REAL NOT NULL DEFAULT 1.0,
            evidence_quality REAL NOT NULL DEFAULT 1.0
        );

        CREATE TABLE IF NOT EXISTS observations (
            observation_id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL REFERENCES extraction_runs(run_id),
            site_id INTEGER NOT NULL REFERENCES sites(site_id),
            page_id INTEGER REFERENCES pages(page_id),
            feature_key TEXT NOT NULL,
            feature_value TEXT NOT NULL,
            value_type TEXT NOT NULL,
            source_url TEXT NOT NULL,
            extraction_method TEXT NOT NULL,
            observed_at TEXT NOT NULL,
            confidence REAL NOT NULL,
            completeness_score REAL NOT NULL DEFAULT 1.0,
            evidence_quality REAL NOT NULL DEFAULT 1.0,
            evidence_id INTEGER NOT NULL REFERENCES evidence(evidence_id)
        );

        CREATE TABLE IF NOT EXISTS crawl_queue (
            queue_id INTEGER PRIMARY KEY AUTOINCREMENT,
            domain TEXT NOT NULL,
            industry TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'queued',
            priority INTEGER NOT NULL DEFAULT 100,
            attempts INTEGER NOT NULL DEFAULT 0,
            last_run_id TEXT,
            last_error TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(domain, industry)
        );

        CREATE TABLE IF NOT EXISTS crawl_failures (
            failure_id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL REFERENCES extraction_runs(run_id),
            site_id INTEGER NOT NULL REFERENCES sites(site_id),
            page_id INTEGER REFERENCES pages(page_id),
            url TEXT NOT NULL,
            stage TEXT NOT NULL,
            failure_reason TEXT NOT NULL,
            status_code INTEGER,
            detail TEXT NOT NULL,
            observed_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS crawl_batches (
            batch_id TEXT PRIMARY KEY,
            command TEXT NOT NULL,
            seed_path TEXT NOT NULL,
            offset INTEGER NOT NULL,
            limit_count INTEGER NOT NULL,
            workers INTEGER NOT NULL,
            max_pages INTEGER NOT NULL,
            timeout INTEGER NOT NULL,
            site_timeout INTEGER NOT NULL,
            batch_timeout INTEGER NOT NULL,
            total_sites INTEGER NOT NULL,
            started_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            completed_at TEXT,
            status TEXT NOT NULL,
            active_workers INTEGER NOT NULL DEFAULT 0,
            queue_remaining INTEGER NOT NULL DEFAULT 0,
            completed_sites INTEGER NOT NULL DEFAULT 0,
            failed_sites INTEGER NOT NULL DEFAULT 0,
            retry_count INTEGER NOT NULL DEFAULT 0,
            throughput_sites_per_minute REAL NOT NULL DEFAULT 0,
            avg_crawl_seconds REAL NOT NULL DEFAULT 0,
            success_rate REAL NOT NULL DEFAULT 0,
            failure_rate_json TEXT NOT NULL DEFAULT '{}',
            eta_seconds REAL,
            next_offset INTEGER NOT NULL,
            stopped_reason TEXT
        );

        CREATE TABLE IF NOT EXISTS crawl_batch_sites (
            batch_site_id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id TEXT NOT NULL REFERENCES crawl_batches(batch_id),
            seed_offset INTEGER NOT NULL,
            domain TEXT NOT NULL,
            industry TEXT NOT NULL,
            status TEXT NOT NULL,
            worker_id INTEGER,
            attempts INTEGER NOT NULL DEFAULT 0,
            retry_count INTEGER NOT NULL DEFAULT 0,
            run_id TEXT,
            pages_crawled INTEGER NOT NULL DEFAULT 0,
            rendered_pages INTEGER NOT NULL DEFAULT 0,
            failure_reason TEXT,
            elapsed_seconds REAL NOT NULL DEFAULT 0,
            result_json TEXT NOT NULL DEFAULT '{}',
            started_at TEXT,
            completed_at TEXT,
            updated_at TEXT NOT NULL,
            UNIQUE(batch_id, seed_offset)
        );

        CREATE TABLE IF NOT EXISTS patterns (
            pattern_id INTEGER PRIMARY KEY AUTOINCREMENT,
            feature_key TEXT NOT NULL,
            industry TEXT NOT NULL,
            prevalence REAL NOT NULL,
            frequency INTEGER NOT NULL,
            sample_size INTEGER NOT NULL,
            confidence REAL NOT NULL,
            ci_low REAL NOT NULL,
            ci_high REAL NOT NULL,
            trend TEXT NOT NULL,
            first_seen_at TEXT,
            last_seen_at TEXT,
            source_dataset TEXT NOT NULL DEFAULT 'mixed_legacy',
            updated_at TEXT NOT NULL,
            UNIQUE(feature_key, industry)
        );

        CREATE TABLE IF NOT EXISTS pattern_snapshots (
            snapshot_id INTEGER PRIMARY KEY AUTOINCREMENT,
            computed_at TEXT NOT NULL,
            feature_key TEXT NOT NULL,
            industry TEXT NOT NULL,
            prevalence REAL NOT NULL,
            frequency INTEGER NOT NULL,
            sample_size INTEGER NOT NULL,
            confidence REAL NOT NULL,
            ci_low REAL NOT NULL,
            ci_high REAL NOT NULL,
            source_dataset TEXT NOT NULL DEFAULT 'mixed_legacy'
        );

        CREATE TABLE IF NOT EXISTS pattern_signal_observations (
            signal_key TEXT NOT NULL,
            observation_id INTEGER NOT NULL REFERENCES observations(observation_id),
            site_id INTEGER NOT NULL REFERENCES sites(site_id),
            run_id TEXT NOT NULL REFERENCES extraction_runs(run_id),
            source_url TEXT NOT NULL,
            observed_at TEXT NOT NULL,
            source_dataset TEXT NOT NULL DEFAULT 'mixed_legacy',
            PRIMARY KEY (signal_key, observation_id)
        );

        CREATE TABLE IF NOT EXISTS pattern_cooccurrences (
            cooccurrence_id INTEGER PRIMARY KEY AUTOINCREMENT,
            feature_a TEXT NOT NULL,
            feature_b TEXT NOT NULL,
            industry TEXT NOT NULL,
            support INTEGER NOT NULL,
            sample_size INTEGER NOT NULL,
            support_prevalence REAL NOT NULL,
            confidence_a_to_b REAL NOT NULL,
            confidence_b_to_a REAL NOT NULL,
            lift REAL NOT NULL,
            phi REAL NOT NULL,
            chi_square REAL NOT NULL,
            p_value REAL NOT NULL,
            confidence REAL NOT NULL,
            first_observed_at TEXT,
            last_observed_at TEXT,
            supporting_sites_json TEXT NOT NULL DEFAULT '[]',
            example_observations_json TEXT NOT NULL DEFAULT '[]',
            source_dataset TEXT NOT NULL DEFAULT 'mixed_legacy',
            updated_at TEXT NOT NULL,
            UNIQUE(feature_a, feature_b, industry)
        );

        CREATE TABLE IF NOT EXISTS industry_baselines (
            baseline_id INTEGER PRIMARY KEY AUTOINCREMENT,
            feature_key TEXT NOT NULL,
            industry TEXT NOT NULL,
            prevalence REAL NOT NULL,
            overall_prevalence REAL NOT NULL,
            deviation REAL NOT NULL,
            z_score REAL NOT NULL,
            p_value REAL NOT NULL,
            significance TEXT NOT NULL,
            sample_size INTEGER NOT NULL,
            overall_sample_size INTEGER NOT NULL,
            supporting_observations INTEGER NOT NULL,
            confidence REAL NOT NULL,
            first_observed_at TEXT,
            last_observed_at TEXT,
            source_dataset TEXT NOT NULL DEFAULT 'mixed_legacy',
            updated_at TEXT NOT NULL,
            UNIQUE(feature_key, industry)
        );

        CREATE TABLE IF NOT EXISTS signal_trends (
            trend_id INTEGER PRIMARY KEY AUTOINCREMENT,
            feature_key TEXT NOT NULL,
            industry TEXT NOT NULL,
            points_json TEXT NOT NULL,
            first_prevalence REAL NOT NULL,
            latest_prevalence REAL NOT NULL,
            delta REAL NOT NULL,
            slope REAL NOT NULL,
            direction TEXT NOT NULL,
            confidence REAL NOT NULL,
            first_observed_at TEXT,
            last_observed_at TEXT,
            source_dataset TEXT NOT NULL DEFAULT 'mixed_legacy',
            updated_at TEXT NOT NULL,
            UNIQUE(feature_key, industry)
        );

        CREATE TABLE IF NOT EXISTS site_clusters (
            cluster_row_id INTEGER PRIMARY KEY AUTOINCREMENT,
            cluster_run_id TEXT NOT NULL,
            site_id INTEGER NOT NULL REFERENCES sites(site_id),
            domain TEXT NOT NULL,
            industry TEXT NOT NULL,
            cluster_label INTEGER NOT NULL,
            similarity REAL NOT NULL,
            signal_count INTEGER NOT NULL,
            distinguishing_features_json TEXT NOT NULL DEFAULT '[]',
            source_dataset TEXT NOT NULL DEFAULT 'mixed_legacy',
            updated_at TEXT NOT NULL,
            UNIQUE(cluster_run_id, site_id)
        );

        CREATE TABLE IF NOT EXISTS site_cluster_profiles (
            profile_id INTEGER PRIMARY KEY AUTOINCREMENT,
            cluster_run_id TEXT NOT NULL,
            cluster_label INTEGER NOT NULL,
            site_count INTEGER NOT NULL,
            industries_json TEXT NOT NULL DEFAULT '{}',
            top_features_json TEXT NOT NULL DEFAULT '[]',
            distinguishing_features_json TEXT NOT NULL DEFAULT '[]',
            source_dataset TEXT NOT NULL DEFAULT 'mixed_legacy',
            updated_at TEXT NOT NULL,
            UNIQUE(cluster_run_id, cluster_label)
        );

        CREATE TABLE IF NOT EXISTS top_performer_patterns (
            feature_key TEXT PRIMARY KEY,
            top_prevalence REAL NOT NULL,
            rest_prevalence REAL NOT NULL,
            delta REAL NOT NULL,
            z_score REAL NOT NULL,
            p_value REAL NOT NULL,
            top_support INTEGER NOT NULL,
            top_sample_size INTEGER NOT NULL,
            confidence REAL NOT NULL,
            evidence_sample_json TEXT NOT NULL DEFAULT '[]',
            source_dataset TEXT NOT NULL DEFAULT 'mixed_legacy',
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS pattern_validation_runs (
            validation_run_id TEXT PRIMARY KEY,
            started_at TEXT NOT NULL,
            completed_at TEXT,
            status TEXT NOT NULL,
            source_dataset TEXT NOT NULL,
            hypothesis_only INTEGER NOT NULL DEFAULT 0,
            quality_gate_json TEXT NOT NULL DEFAULT '{}',
            input_patterns INTEGER NOT NULL DEFAULT 0,
            catalog_patterns INTEGER NOT NULL DEFAULT 0,
            relationships INTEGER NOT NULL DEFAULT 0,
            experiments INTEGER NOT NULL DEFAULT 0,
            report_path TEXT,
            message TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS pattern_catalog (
            pattern_uid TEXT PRIMARY KEY,
            validation_run_id TEXT NOT NULL REFERENCES pattern_validation_runs(validation_run_id),
            feature_key TEXT NOT NULL,
            name TEXT NOT NULL,
            description TEXT NOT NULL,
            category TEXT NOT NULL,
            observable_definition TEXT NOT NULL DEFAULT '',
            observable_evidence TEXT NOT NULL,
            detection_algorithm TEXT NOT NULL DEFAULT '',
            validation_status TEXT NOT NULL,
            lifecycle_state TEXT NOT NULL DEFAULT 'Observed',
            lifecycle_evidence_json TEXT NOT NULL DEFAULT '[]',
            observed_validation TEXT NOT NULL DEFAULT 'not_observed',
            correlation_validation TEXT NOT NULL DEFAULT 'not_assessed',
            experimental_validation TEXT NOT NULL DEFAULT 'not_tested',
            google_documentation_validation TEXT NOT NULL DEFAULT 'not_assessed',
            frequency_class TEXT NOT NULL,
            stability TEXT NOT NULL,
            trend TEXT NOT NULL DEFAULT 'insufficient_history',
            prevalence REAL NOT NULL,
            frequency INTEGER NOT NULL,
            sample_size INTEGER NOT NULL,
            confidence REAL NOT NULL,
            emergence_score REAL NOT NULL DEFAULT 0,
            supporting_observations INTEGER NOT NULL DEFAULT 0,
            supporting_evidence_json TEXT NOT NULL DEFAULT '[]',
            supporting_websites_json TEXT NOT NULL DEFAULT '[]',
            industries_json TEXT NOT NULL DEFAULT '[]',
            industry_stats_json TEXT NOT NULL DEFAULT '[]',
            relationships_json TEXT NOT NULL DEFAULT '[]',
            cooccurrences_json TEXT NOT NULL DEFAULT '[]',
            dependencies_json TEXT NOT NULL DEFAULT '[]',
            conflicts_json TEXT NOT NULL DEFAULT '[]',
            supporting_examples_json TEXT NOT NULL DEFAULT '[]',
            first_observed_at TEXT,
            last_observed_at TEXT,
            source_dataset TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(feature_key, source_dataset)
        );

        CREATE TABLE IF NOT EXISTS pattern_relationships (
            relationship_uid TEXT PRIMARY KEY,
            validation_run_id TEXT NOT NULL REFERENCES pattern_validation_runs(validation_run_id),
            source_pattern_uid TEXT NOT NULL,
            target_pattern_uid TEXT NOT NULL,
            source_feature_key TEXT NOT NULL,
            target_feature_key TEXT NOT NULL,
            relationship_type TEXT NOT NULL,
            industry TEXT NOT NULL,
            support INTEGER NOT NULL DEFAULT 0,
            sample_size INTEGER NOT NULL DEFAULT 0,
            prevalence REAL NOT NULL DEFAULT 0,
            lift REAL NOT NULL DEFAULT 0,
            phi REAL NOT NULL DEFAULT 0,
            p_value REAL NOT NULL DEFAULT 1,
            confidence REAL NOT NULL DEFAULT 0,
            evidence_json TEXT NOT NULL DEFAULT '[]',
            interpretation TEXT NOT NULL DEFAULT '',
            source_dataset TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(source_feature_key, target_feature_key, relationship_type, industry, source_dataset)
        );

        CREATE TABLE IF NOT EXISTS pattern_experiments (
            experiment_uid TEXT PRIMARY KEY,
            validation_run_id TEXT NOT NULL REFERENCES pattern_validation_runs(validation_run_id),
            pattern_uid TEXT NOT NULL REFERENCES pattern_catalog(pattern_uid),
            feature_key TEXT NOT NULL,
            hypothesis_question TEXT NOT NULL,
            test_design TEXT NOT NULL,
            required_data_json TEXT NOT NULL DEFAULT '[]',
            primary_metrics_json TEXT NOT NULL DEFAULT '[]',
            segmentation_json TEXT NOT NULL DEFAULT '[]',
            risks_json TEXT NOT NULL DEFAULT '[]',
            minimum_sample TEXT NOT NULL,
            causation_warning TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'proposed',
            evidence_result_json TEXT NOT NULL DEFAULT '{}',
            pattern_effect TEXT NOT NULL DEFAULT 'unknown',
            completed_at TEXT,
            source_dataset TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(feature_key, source_dataset)
        );

        CREATE TABLE IF NOT EXISTS site_analyses (
            analysis_id TEXT PRIMARY KEY,
            domain TEXT NOT NULL,
            canonical_domain TEXT NOT NULL,
            industry TEXT NOT NULL,
            site_id INTEGER REFERENCES sites(site_id),
            run_id TEXT REFERENCES extraction_runs(run_id),
            status TEXT NOT NULL,
            stage TEXT NOT NULL,
            progress REAL NOT NULL DEFAULT 0,
            started_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            completed_at TEXT,
            max_pages INTEGER NOT NULL DEFAULT 4,
            timeout_seconds INTEGER NOT NULL DEFAULT 8,
            use_playwright INTEGER NOT NULL DEFAULT 1,
            crawled INTEGER NOT NULL DEFAULT 1,
            crawl_result_json TEXT NOT NULL DEFAULT '{}',
            scores_json TEXT NOT NULL DEFAULT '{}',
            summary_json TEXT NOT NULL DEFAULT '{}',
            industry_comparison_json TEXT NOT NULL DEFAULT '{}',
            pattern_coverage_json TEXT NOT NULL DEFAULT '{}',
            overall_score REAL NOT NULL DEFAULT 0,
            report_path TEXT,
            error_text TEXT
        );

        CREATE TABLE IF NOT EXISTS site_analysis_recommendations (
            recommendation_id INTEGER PRIMARY KEY AUTOINCREMENT,
            analysis_id TEXT NOT NULL REFERENCES site_analyses(analysis_id),
            rank INTEGER NOT NULL,
            category TEXT NOT NULL,
            priority TEXT NOT NULL,
            missing_pattern TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            supporting_evidence_json TEXT NOT NULL DEFAULT '{}',
            statistical_prevalence REAL NOT NULL,
            confidence REAL NOT NULL,
            estimated_impact TEXT NOT NULL,
            implementation_effort TEXT NOT NULL,
            evidence_examples_json TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS site_analysis_events (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            analysis_id TEXT NOT NULL REFERENCES site_analyses(analysis_id),
            created_at TEXT NOT NULL,
            stage TEXT NOT NULL,
            message TEXT NOT NULL,
            progress REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS observatory_validation_batches (
            batch_id TEXT PRIMARY KEY,
            started_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            completed_at TEXT,
            status TEXT NOT NULL,
            requested_sites INTEGER NOT NULL,
            analyzed_sites INTEGER NOT NULL DEFAULT 0,
            report_path TEXT,
            metrics_json TEXT NOT NULL DEFAULT '{}',
            notes TEXT
        );

        CREATE TABLE IF NOT EXISTS observatory_validation_sites (
            validation_site_id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id TEXT NOT NULL REFERENCES observatory_validation_batches(batch_id),
            analysis_id TEXT NOT NULL REFERENCES site_analyses(analysis_id),
            domain TEXT NOT NULL,
            industry TEXT NOT NULL,
            cohort TEXT NOT NULL,
            status TEXT NOT NULL,
            valuable_json TEXT NOT NULL DEFAULT '[]',
            surprising_json TEXT NOT NULL DEFAULT '[]',
            noisy_json TEXT NOT NULL DEFAULT '[]',
            usefulness_score REAL NOT NULL DEFAULT 0,
            uniqueness_score REAL NOT NULL DEFAULT 0,
            noise_score REAL NOT NULL DEFAULT 0,
            reviewed_at TEXT NOT NULL,
            UNIQUE(batch_id, analysis_id)
        );

        CREATE TABLE IF NOT EXISTS recommendation_analytics (
            analytics_id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id TEXT NOT NULL REFERENCES observatory_validation_batches(batch_id),
            missing_pattern TEXT NOT NULL,
            category TEXT NOT NULL,
            frequency INTEGER NOT NULL,
            analysis_count INTEGER NOT NULL,
            frequency_rate REAL NOT NULL,
            industries_json TEXT NOT NULL DEFAULT '{}',
            avg_confidence REAL NOT NULL,
            avg_prevalence REAL NOT NULL,
            avg_value_score REAL NOT NULL,
            avg_usefulness_score REAL NOT NULL,
            avg_uniqueness_score REAL NOT NULL,
            avg_generic_risk REAL NOT NULL,
            avg_evidence_strength REAL NOT NULL,
            avg_industry_relevance REAL NOT NULL,
            overlap_score REAL NOT NULL,
            repetition_score REAL NOT NULL,
            supporting_evidence_json TEXT NOT NULL DEFAULT '[]',
            classification TEXT NOT NULL,
            reason TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(batch_id, missing_pattern)
        );

        CREATE TABLE IF NOT EXISTS outcome_ingestion_runs (
            outcome_run_id TEXT PRIMARY KEY,
            started_at TEXT NOT NULL,
            completed_at TEXT,
            status TEXT NOT NULL,
            sources_json TEXT NOT NULL DEFAULT '[]',
            sites_seen INTEGER NOT NULL DEFAULT 0,
            metrics_written INTEGER NOT NULL DEFAULT 0,
            error_json TEXT NOT NULL DEFAULT '[]'
        );

        CREATE TABLE IF NOT EXISTS site_outcome_metrics (
            outcome_metric_id INTEGER PRIMARY KEY AUTOINCREMENT,
            outcome_run_id TEXT NOT NULL REFERENCES outcome_ingestion_runs(outcome_run_id),
            site_id INTEGER NOT NULL REFERENCES sites(site_id),
            domain TEXT NOT NULL,
            metric_key TEXT NOT NULL,
            metric_value REAL,
            metric_text TEXT,
            source TEXT NOT NULL,
            source_detail TEXT NOT NULL,
            observed_at TEXT NOT NULL,
            confidence REAL NOT NULL,
            UNIQUE(outcome_run_id, site_id, metric_key, source)
        );

        CREATE TABLE IF NOT EXISTS site_outcome_profiles (
            profile_id INTEGER PRIMARY KEY AUTOINCREMENT,
            outcome_run_id TEXT NOT NULL REFERENCES outcome_ingestion_runs(outcome_run_id),
            site_id INTEGER NOT NULL REFERENCES sites(site_id),
            domain TEXT NOT NULL,
            industry TEXT NOT NULL,
            metrics_json TEXT NOT NULL DEFAULT '{}',
            source_coverage_json TEXT NOT NULL DEFAULT '{}',
            composite_score REAL NOT NULL DEFAULT 0,
            composite_confidence REAL NOT NULL DEFAULT 0,
            has_direct_outcome_metric INTEGER NOT NULL DEFAULT 0,
            peer_group_status TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(outcome_run_id, site_id)
        );

        CREATE TABLE IF NOT EXISTS site_performance_tiers (
            tier_id INTEGER PRIMARY KEY AUTOINCREMENT,
            outcome_run_id TEXT NOT NULL REFERENCES outcome_ingestion_runs(outcome_run_id),
            site_id INTEGER NOT NULL REFERENCES sites(site_id),
            domain TEXT NOT NULL,
            industry TEXT NOT NULL,
            tier TEXT NOT NULL,
            industry_percentile REAL NOT NULL,
            composite_score REAL NOT NULL,
            composite_confidence REAL NOT NULL,
            peer_group_status TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(outcome_run_id, site_id)
        );

        CREATE TABLE IF NOT EXISTS outcome_matched_controls (
            control_id INTEGER PRIMARY KEY AUTOINCREMENT,
            outcome_run_id TEXT NOT NULL REFERENCES outcome_ingestion_runs(outcome_run_id),
            industry TEXT NOT NULL,
            high_outcome_sites INTEGER NOT NULL,
            median_sites INTEGER NOT NULL,
            weak_unknown_sites INTEGER NOT NULL,
            peer_group_status TEXT NOT NULL,
            notes TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(outcome_run_id, industry)
        );

        CREATE TABLE IF NOT EXISTS outcome_peer_patterns (
            outcome_pattern_id INTEGER PRIMARY KEY AUTOINCREMENT,
            outcome_run_id TEXT NOT NULL REFERENCES outcome_ingestion_runs(outcome_run_id),
            feature_key TEXT NOT NULL,
            industry TEXT NOT NULL,
            peer_group_status TEXT NOT NULL,
            winner_tier TEXT NOT NULL,
            control_tier TEXT NOT NULL,
            winner_support INTEGER NOT NULL,
            winner_sample_size INTEGER NOT NULL,
            control_support INTEGER NOT NULL,
            control_sample_size INTEGER NOT NULL,
            winner_prevalence REAL NOT NULL,
            control_prevalence REAL NOT NULL,
            delta REAL NOT NULL,
            z_score REAL NOT NULL,
            p_value REAL NOT NULL,
            confidence REAL NOT NULL,
            evidence_sample_json TEXT NOT NULL DEFAULT '[]',
            updated_at TEXT NOT NULL,
            UNIQUE(outcome_run_id, feature_key, industry, winner_tier, control_tier)
        );

        CREATE TABLE IF NOT EXISTS firstvault_sync_runs (
            sync_id TEXT PRIMARY KEY,
            trigger_type TEXT NOT NULL,
            trigger_id TEXT NOT NULL,
            firstvault_base_url TEXT NOT NULL,
            started_at TEXT NOT NULL,
            completed_at TEXT,
            status TEXT NOT NULL,
            pending_count INTEGER NOT NULL DEFAULT 0,
            exported_count INTEGER NOT NULL DEFAULT 0,
            skipped_count INTEGER NOT NULL DEFAULT 0,
            failed_count INTEGER NOT NULL DEFAULT 0,
            duration_seconds REAL NOT NULL DEFAULT 0,
            last_error TEXT
        );

        CREATE TABLE IF NOT EXISTS firstvault_sync_items (
            item_key TEXT PRIMARY KEY,
            sync_id TEXT NOT NULL REFERENCES firstvault_sync_runs(sync_id),
            source_type TEXT NOT NULL,
            source_id TEXT NOT NULL,
            firstvault_type TEXT NOT NULL,
            firstvault_id TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            status TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0,
            last_error TEXT,
            last_exported_at TEXT,
            updated_at TEXT NOT NULL,
            duration_seconds REAL NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS validation_samples (
            sample_id INTEGER PRIMARY KEY AUTOINCREMENT,
            sampled_at TEXT NOT NULL,
            observation_id INTEGER NOT NULL REFERENCES observations(observation_id),
            feature_key TEXT NOT NULL,
            source_url TEXT NOT NULL,
            expected_value TEXT NOT NULL,
            evidence_text TEXT NOT NULL,
            verification_status TEXT NOT NULL,
            verification_method TEXT NOT NULL,
            notes TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_sites_industry ON sites(industry);
        CREATE INDEX IF NOT EXISTS idx_site_dataset_memberships_dataset ON site_dataset_memberships(dataset, eligible_for_mining, status);
        CREATE INDEX IF NOT EXISTS idx_audit_targets_domain ON audit_targets(canonical_domain, updated_at);
        CREATE INDEX IF NOT EXISTS idx_candidate_sources_type ON candidate_sources(source_type, name);
        CREATE INDEX IF NOT EXISTS idx_observatory_candidates_status ON observatory_candidates(status, industry, updated_at);
        CREATE INDEX IF NOT EXISTS idx_candidate_evidence_site ON candidate_evidence(site_id, metric_key, source);
        CREATE INDEX IF NOT EXISTS idx_candidate_evidence_type ON candidate_evidence(evidence_type, metric_key, observed_at);
        CREATE INDEX IF NOT EXISTS idx_observatory_admissions_decision ON observatory_admissions(decision, human_review_status, updated_at);
        CREATE INDEX IF NOT EXISTS idx_observatory_health_computed ON observatory_health_snapshots(computed_at);
        CREATE INDEX IF NOT EXISTS idx_runs_site ON extraction_runs(site_id);
        CREATE INDEX IF NOT EXISTS idx_pages_run ON pages(run_id);
        CREATE INDEX IF NOT EXISTS idx_observations_feature ON observations(feature_key);
        CREATE INDEX IF NOT EXISTS idx_observations_site_run ON observations(site_id, run_id);
        CREATE INDEX IF NOT EXISTS idx_evidence_feature ON evidence(feature_key);
        CREATE INDEX IF NOT EXISTS idx_patterns_feature ON patterns(feature_key);
        CREATE INDEX IF NOT EXISTS idx_pattern_snapshots_feature ON pattern_snapshots(feature_key, industry);
        CREATE INDEX IF NOT EXISTS idx_signal_observations_signal ON pattern_signal_observations(signal_key, site_id);
        CREATE INDEX IF NOT EXISTS idx_cooccurrences_industry ON pattern_cooccurrences(industry, lift);
        CREATE INDEX IF NOT EXISTS idx_industry_baselines_feature ON industry_baselines(feature_key, industry);
        CREATE INDEX IF NOT EXISTS idx_signal_trends_direction ON signal_trends(direction, delta);
        CREATE INDEX IF NOT EXISTS idx_site_clusters_run ON site_clusters(cluster_run_id, cluster_label);
        CREATE INDEX IF NOT EXISTS idx_top_performer_patterns_delta ON top_performer_patterns(delta, confidence);
        CREATE INDEX IF NOT EXISTS idx_pattern_catalog_filters ON pattern_catalog(source_dataset, validation_status, category, confidence);
        CREATE INDEX IF NOT EXISTS idx_pattern_catalog_stability ON pattern_catalog(stability, frequency_class, emergence_score);
        CREATE INDEX IF NOT EXISTS idx_pattern_relationships_graph ON pattern_relationships(source_feature_key, relationship_type, target_feature_key);
        CREATE INDEX IF NOT EXISTS idx_pattern_relationships_target ON pattern_relationships(target_feature_key, relationship_type);
        CREATE INDEX IF NOT EXISTS idx_pattern_experiments_pattern ON pattern_experiments(pattern_uid, status);
        CREATE INDEX IF NOT EXISTS idx_pattern_validation_runs_status ON pattern_validation_runs(status, started_at);
        CREATE INDEX IF NOT EXISTS idx_site_analyses_domain ON site_analyses(canonical_domain, started_at);
        CREATE INDEX IF NOT EXISTS idx_site_analyses_status ON site_analyses(status, started_at);
        CREATE INDEX IF NOT EXISTS idx_site_analysis_recs_analysis ON site_analysis_recommendations(analysis_id, priority, rank);
        CREATE INDEX IF NOT EXISTS idx_site_analysis_events_analysis ON site_analysis_events(analysis_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_validation_batches_status ON observatory_validation_batches(status, started_at);
        CREATE INDEX IF NOT EXISTS idx_validation_sites_batch ON observatory_validation_sites(batch_id, industry);
        CREATE INDEX IF NOT EXISTS idx_recommendation_analytics_batch ON recommendation_analytics(batch_id, classification, avg_value_score);
        CREATE INDEX IF NOT EXISTS idx_outcome_metrics_site ON site_outcome_metrics(site_id, metric_key);
        CREATE INDEX IF NOT EXISTS idx_outcome_profiles_run ON site_outcome_profiles(outcome_run_id, industry, composite_score);
        CREATE INDEX IF NOT EXISTS idx_performance_tiers_run ON site_performance_tiers(outcome_run_id, industry, tier);
        CREATE INDEX IF NOT EXISTS idx_outcome_peer_patterns_run ON outcome_peer_patterns(outcome_run_id, industry, delta);
        CREATE INDEX IF NOT EXISTS idx_queue_status ON crawl_queue(status, priority);
        CREATE INDEX IF NOT EXISTS idx_failures_reason ON crawl_failures(failure_reason);
        CREATE INDEX IF NOT EXISTS idx_crawl_batches_status ON crawl_batches(status, started_at);
        CREATE INDEX IF NOT EXISTS idx_crawl_batch_sites_batch ON crawl_batch_sites(batch_id, status);
        CREATE INDEX IF NOT EXISTS idx_firstvault_sync_runs_status ON firstvault_sync_runs(status, started_at);
        CREATE INDEX IF NOT EXISTS idx_firstvault_sync_items_status ON firstvault_sync_items(status, updated_at);
        """
    )
    _ensure_columns(
        conn,
        "extraction_runs",
        {
            "dataset_role": "TEXT NOT NULL DEFAULT 'unverified'",
            "primary_failure_reason": "TEXT",
            "failure_category_counts_json": "TEXT NOT NULL DEFAULT '{}'",
            "rendered_pages": "INTEGER NOT NULL DEFAULT 0",
        },
    )
    _ensure_columns(
        conn,
        "pages",
        {
            "fetch_method": "TEXT NOT NULL DEFAULT 'http'",
            "failure_reason": "TEXT",
            "cloudflare_challenge": "INTEGER NOT NULL DEFAULT 0",
            "soft_block": "INTEGER NOT NULL DEFAULT 0",
            "rendered": "INTEGER NOT NULL DEFAULT 0",
        },
    )
    _ensure_columns(
        conn,
        "patterns",
        {
            "source_dataset": "TEXT NOT NULL DEFAULT 'mixed_legacy'",
        },
    )
    _ensure_columns(
        conn,
        "pattern_snapshots",
        {
            "source_dataset": "TEXT NOT NULL DEFAULT 'mixed_legacy'",
        },
    )
    _ensure_columns(
        conn,
        "pattern_signal_observations",
        {
            "source_dataset": "TEXT NOT NULL DEFAULT 'mixed_legacy'",
        },
    )
    _ensure_columns(
        conn,
        "pattern_cooccurrences",
        {
            "source_dataset": "TEXT NOT NULL DEFAULT 'mixed_legacy'",
        },
    )
    _ensure_columns(
        conn,
        "industry_baselines",
        {
            "source_dataset": "TEXT NOT NULL DEFAULT 'mixed_legacy'",
        },
    )
    _ensure_columns(
        conn,
        "signal_trends",
        {
            "source_dataset": "TEXT NOT NULL DEFAULT 'mixed_legacy'",
        },
    )
    _ensure_columns(
        conn,
        "site_clusters",
        {
            "source_dataset": "TEXT NOT NULL DEFAULT 'mixed_legacy'",
        },
    )
    _ensure_columns(
        conn,
        "site_cluster_profiles",
        {
            "source_dataset": "TEXT NOT NULL DEFAULT 'mixed_legacy'",
        },
    )
    _ensure_columns(
        conn,
        "top_performer_patterns",
        {
            "source_dataset": "TEXT NOT NULL DEFAULT 'mixed_legacy'",
        },
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_runs_dataset_role ON extraction_runs(dataset_role, status, site_id)"
    )
    backfill_unverified_site_memberships(conn)
    _ensure_columns(
        conn,
        "evidence",
        {
            "completeness_score": "REAL NOT NULL DEFAULT 1.0",
            "evidence_quality": "REAL NOT NULL DEFAULT 1.0",
        },
    )
    _ensure_columns(
        conn,
        "observations",
        {
            "completeness_score": "REAL NOT NULL DEFAULT 1.0",
            "evidence_quality": "REAL NOT NULL DEFAULT 1.0",
        },
    )
    _ensure_columns(
        conn,
        "patterns",
        {
            "supporting_observations": "INTEGER NOT NULL DEFAULT 0",
            "industries_json": "TEXT NOT NULL DEFAULT '[]'",
            "evidence_sample_json": "TEXT NOT NULL DEFAULT '[]'",
        },
    )
    _ensure_columns(
        conn,
        "pattern_catalog",
        {
            "observable_definition": "TEXT NOT NULL DEFAULT ''",
            "detection_algorithm": "TEXT NOT NULL DEFAULT ''",
            "lifecycle_state": "TEXT NOT NULL DEFAULT 'Observed'",
            "lifecycle_evidence_json": "TEXT NOT NULL DEFAULT '[]'",
            "observed_validation": "TEXT NOT NULL DEFAULT 'not_observed'",
            "correlation_validation": "TEXT NOT NULL DEFAULT 'not_assessed'",
            "experimental_validation": "TEXT NOT NULL DEFAULT 'not_tested'",
            "google_documentation_validation": "TEXT NOT NULL DEFAULT 'not_assessed'",
            "trend": "TEXT NOT NULL DEFAULT 'insufficient_history'",
            "supporting_observations": "INTEGER NOT NULL DEFAULT 0",
            "supporting_evidence_json": "TEXT NOT NULL DEFAULT '[]'",
            "supporting_websites_json": "TEXT NOT NULL DEFAULT '[]'",
            "relationships_json": "TEXT NOT NULL DEFAULT '[]'",
        },
    )
    _ensure_columns(
        conn,
        "pattern_experiments",
        {
            "evidence_result_json": "TEXT NOT NULL DEFAULT '{}'",
            "pattern_effect": "TEXT NOT NULL DEFAULT 'unknown'",
            "completed_at": "TEXT",
        },
    )
    _ensure_columns(
        conn,
        "site_analysis_recommendations",
        {
            "value_score": "REAL NOT NULL DEFAULT 0",
            "usefulness_score": "REAL NOT NULL DEFAULT 0",
            "uniqueness_score": "REAL NOT NULL DEFAULT 0",
            "generic_risk": "REAL NOT NULL DEFAULT 0",
            "evidence_strength": "REAL NOT NULL DEFAULT 0",
            "industry_relevance": "REAL NOT NULL DEFAULT 0",
        },
    )
    conn.commit()


def _ensure_columns(conn: sqlite3.Connection, table: str, columns: dict[str, str]) -> None:
    existing = {
        row["name"]
        for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
    }
    for column, ddl in columns.items():
        if column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def backfill_unverified_site_memberships(conn: sqlite3.Connection) -> None:
    now = utc_now()
    conn.execute(
        """
        INSERT OR IGNORE INTO site_dataset_memberships
        (site_id, dataset, status, inclusion_reason, inclusion_source,
         evidence_json, created_at, updated_at)
        SELECT site_id, 'unverified', 'unverified',
               'Legacy site requires Observatory qualification.',
               'migration_default', '{}', ?, ?
        FROM sites
        """,
        (now, now),
    )


def mark_outcome_supported_observatory_sites(conn: sqlite3.Connection) -> int:
    now = utc_now()
    objective_metrics = (
        "estimated_organic_traffic",
        "estimated_ranking_keyword_count",
        "referring_domains",
        "domain_authority",
        "authority_score",
    )
    placeholders = ",".join(["?"] * len(objective_metrics))
    rows = conn.execute(
        f"""
        SELECT site_id, COUNT(*) AS metric_count,
               GROUP_CONCAT(DISTINCT metric_key) AS metric_keys
        FROM site_outcome_metrics
        WHERE metric_key IN ({placeholders})
        GROUP BY site_id
        """,
        objective_metrics,
    ).fetchall()
    for row in rows:
        evidence = {
            "metric_count": row["metric_count"],
            "metric_keys": str(row["metric_keys"] or "").split(","),
        }
        conn.execute(
            """
            INSERT INTO site_dataset_memberships
            (site_id, dataset, status, inclusion_reason, inclusion_source,
             evidence_json, outcome_supported, eligible_for_mining,
             created_at, updated_at)
            VALUES (?, 'candidate', 'outcome_evidence_pending_review',
                    'Objective outcome metrics exist; awaiting Observatory admission review.',
                    'site_outcome_metrics', ?, 0, 0, ?, ?)
            ON CONFLICT(site_id)
            DO UPDATE SET dataset = CASE
                                WHEN site_dataset_memberships.dataset = 'observatory'
                                  AND site_dataset_memberships.eligible_for_mining = 1
                                THEN site_dataset_memberships.dataset
                                ELSE 'candidate'
                              END,
                          status = CASE
                                WHEN site_dataset_memberships.dataset = 'observatory'
                                  AND site_dataset_memberships.eligible_for_mining = 1
                                THEN site_dataset_memberships.status
                                ELSE 'outcome_evidence_pending_review'
                              END,
                          inclusion_reason = excluded.inclusion_reason,
                          inclusion_source = excluded.inclusion_source,
                          evidence_json = excluded.evidence_json,
                          outcome_supported = CASE
                                WHEN site_dataset_memberships.dataset = 'observatory'
                                  AND site_dataset_memberships.eligible_for_mining = 1
                                THEN site_dataset_memberships.outcome_supported
                                ELSE 0
                              END,
                          eligible_for_mining = CASE
                                WHEN site_dataset_memberships.dataset = 'observatory'
                                  AND site_dataset_memberships.eligible_for_mining = 1
                                THEN site_dataset_memberships.eligible_for_mining
                                ELSE 0
                              END,
                          updated_at = excluded.updated_at
            """,
            (row["site_id"], json.dumps(evidence, sort_keys=True), now, now),
        )
    conn.commit()
    return len(rows)


def register_audit_target(
    conn: sqlite3.Connection,
    canonical_domain: str,
    industry: str,
    analysis_id: str,
    site_id: int | None = None,
) -> None:
    now = utc_now()
    audit_target_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"skytree-audit:{canonical_domain}"))
    conn.execute(
        """
        INSERT INTO audit_targets
        (audit_target_id, site_id, canonical_domain, industry,
         first_analysis_id, latest_analysis_id, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(canonical_domain)
        DO UPDATE SET site_id = COALESCE(excluded.site_id, audit_targets.site_id),
                      industry = excluded.industry,
                      latest_analysis_id = excluded.latest_analysis_id,
                      updated_at = excluded.updated_at
        """,
        (audit_target_id, site_id, canonical_domain, industry, analysis_id, analysis_id, now, now),
    )
    if site_id is not None:
        conn.execute(
            """
            INSERT INTO site_dataset_memberships
            (site_id, dataset, status, inclusion_reason, inclusion_source,
             evidence_json, created_at, updated_at)
            VALUES (?, 'audit_target', 'client_target',
                    'Client audit target. Not eligible for Observatory mining.',
                    'site_analysis', '{}', ?, ?)
            ON CONFLICT(site_id)
            DO UPDATE SET dataset = CASE
                                WHEN site_dataset_memberships.dataset = 'observatory'
                                THEN site_dataset_memberships.dataset
                                ELSE 'audit_target'
                              END,
                          status = CASE
                                WHEN site_dataset_memberships.dataset = 'observatory'
                                THEN site_dataset_memberships.status
                                ELSE 'client_target'
                              END,
                          updated_at = excluded.updated_at
            """,
            (site_id, now, now),
        )
    conn.commit()


def mark_observatory_candidate(
    conn: sqlite3.Connection,
    site_id: int,
    reason: str = "Candidate site awaiting winner verification.",
    source: str = "crawler_candidate",
) -> None:
    now = utc_now()
    conn.execute(
        """
        INSERT INTO site_dataset_memberships
        (site_id, dataset, status, inclusion_reason, inclusion_source,
         evidence_json, eligible_for_mining, created_at, updated_at)
        VALUES (?, 'candidate', 'candidate', ?, ?, '{}', 0, ?, ?)
        ON CONFLICT(site_id)
        DO UPDATE SET dataset = CASE
                            WHEN site_dataset_memberships.dataset = 'observatory'
                              AND site_dataset_memberships.eligible_for_mining = 1
                            THEN site_dataset_memberships.dataset
                            ELSE 'candidate'
                          END,
                      status = CASE
                            WHEN site_dataset_memberships.eligible_for_mining = 1
                            THEN site_dataset_memberships.status
                            ELSE 'candidate'
                          END,
                      inclusion_reason = CASE
                            WHEN site_dataset_memberships.eligible_for_mining = 1
                            THEN site_dataset_memberships.inclusion_reason
                            ELSE excluded.inclusion_reason
                          END,
                      inclusion_source = CASE
                            WHEN site_dataset_memberships.eligible_for_mining = 1
                            THEN site_dataset_memberships.inclusion_source
                            ELSE excluded.inclusion_source
                          END,
                      updated_at = excluded.updated_at
        """,
        (site_id, reason, source, now, now),
    )
    conn.commit()


def serialize_value(value: Any) -> tuple[str, str]:
    if value is None:
        return "null", "null"
    if isinstance(value, bool):
        return json.dumps(value), "boolean"
    if isinstance(value, int) and not isinstance(value, bool):
        return json.dumps(value), "integer"
    if isinstance(value, float):
        return json.dumps(value), "number"
    if isinstance(value, (list, dict)):
        return json.dumps(value, sort_keys=True), "json"
    return json.dumps(str(value)), "string"


def deserialize_value(serialized: str) -> Any:
    try:
        return json.loads(serialized)
    except json.JSONDecodeError:
        return serialized


def get_or_create_site(
    conn: sqlite3.Connection, domain: str, root_url: str, industry: str
) -> int:
    now = utc_now()
    row = conn.execute(
        "SELECT site_id FROM sites WHERE domain = ?", (domain,)
    ).fetchone()
    if row:
        conn.execute(
            """
            UPDATE sites
            SET root_url = ?, industry = ?, updated_at = ?
            WHERE site_id = ?
            """,
            (root_url, industry, now, row["site_id"]),
        )
        conn.commit()
        return int(row["site_id"])

    cur = conn.execute(
        """
        INSERT INTO sites (domain, root_url, industry, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (domain, root_url, industry, now, now),
    )
    conn.execute(
        """
        INSERT INTO site_dataset_memberships
        (site_id, dataset, status, inclusion_reason, inclusion_source,
         evidence_json, created_at, updated_at)
        VALUES (?, 'unverified', 'unverified',
                'New site requires Observatory qualification.',
                'crawler_default', '{}', ?, ?)
        """,
        (cur.lastrowid, now, now),
    )
    conn.commit()
    return int(cur.lastrowid)


def start_run(
    conn: sqlite3.Connection,
    site_id: int,
    max_pages: int,
    crawler_version: str,
    dataset_role: str = "unverified",
) -> str:
    run_id = str(uuid.uuid4())
    conn.execute(
        """
        INSERT INTO extraction_runs
        (run_id, site_id, started_at, status, dataset_role, max_pages, crawler_version)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (run_id, site_id, utc_now(), "running", dataset_role, max_pages, crawler_version),
    )
    conn.commit()
    return run_id


def finish_run(
    conn: sqlite3.Connection,
    run_id: str,
    status: str,
    pages_crawled: int,
    errors: list[str],
    primary_failure_reason: str | None = None,
    failure_category_counts: dict[str, int] | None = None,
    rendered_pages: int = 0,
) -> None:
    conn.execute(
        """
        UPDATE extraction_runs
        SET completed_at = ?, status = ?, pages_crawled = ?, error_count = ?,
            errors_json = ?, primary_failure_reason = ?,
            failure_category_counts_json = ?, rendered_pages = ?
        WHERE run_id = ?
        """,
        (
            utc_now(),
            status,
            pages_crawled,
            len(errors),
            json.dumps(errors),
            primary_failure_reason,
            json.dumps(failure_category_counts or {}, sort_keys=True),
            rendered_pages,
            run_id,
        ),
    )
    conn.commit()


def insert_page(
    conn: sqlite3.Connection,
    run_id: str,
    site_id: int,
    url: str,
    final_url: str | None,
    status_code: int | None,
    content_type: str | None,
    page_type: str | None,
    title: str | None,
    canonical_url: str | None,
    raw_html_path: str | None,
    html_hash: str | None,
    text_hash: str | None,
    word_count: int | None,
    fetch_method: str = "http",
    failure_reason: str | None = None,
    cloudflare_challenge: bool = False,
    soft_block: bool = False,
    rendered: bool = False,
) -> int:
    cur = conn.execute(
        """
        INSERT OR REPLACE INTO pages
        (page_id, run_id, site_id, url, final_url, status_code, content_type,
         page_type, title, canonical_url, raw_html_path, fetched_at, html_hash,
         text_hash, word_count, fetch_method, failure_reason, cloudflare_challenge,
         soft_block, rendered)
        VALUES (
          (SELECT page_id FROM pages WHERE run_id = ? AND url = ?),
          ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
        )
        """,
        (
            run_id,
            url,
            run_id,
            site_id,
            url,
            final_url,
            status_code,
            content_type,
            page_type,
            title,
            canonical_url,
            raw_html_path,
            utc_now(),
            html_hash,
            text_hash,
            word_count,
            fetch_method,
            failure_reason,
            int(cloudflare_challenge),
            int(soft_block),
            int(rendered),
        ),
    )
    conn.commit()
    if cur.lastrowid:
        return int(cur.lastrowid)
    row = conn.execute(
        "SELECT page_id FROM pages WHERE run_id = ? AND url = ?", (run_id, url)
    ).fetchone()
    return int(row["page_id"])


def add_observation(
    conn: sqlite3.Connection,
    run_id: str,
    site_id: int,
    page_id: int | None,
    feature_key: str,
    value: Any,
    source_url: str,
    extraction_method: str,
    evidence_text: str,
    confidence: float,
    completeness_score: float = 1.0,
    evidence_quality: float = 1.0,
) -> int:
    observed_at = utc_now()
    raw_value, value_type = serialize_value(value)
    confidence = max(0.0, min(1.0, float(confidence)))
    completeness_score = max(0.0, min(1.0, float(completeness_score)))
    evidence_quality = max(0.0, min(1.0, float(evidence_quality)))

    cur = conn.execute(
        """
        INSERT INTO evidence
        (run_id, site_id, page_id, feature_key, source_url, extraction_method,
         evidence_text, raw_value, observed_at, confidence, completeness_score,
         evidence_quality)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_id,
            site_id,
            page_id,
            feature_key,
            source_url,
            extraction_method,
            evidence_text[:4000],
            raw_value,
            observed_at,
            confidence,
            completeness_score,
            evidence_quality,
        ),
    )
    evidence_id = int(cur.lastrowid)
    cur = conn.execute(
        """
        INSERT INTO observations
        (run_id, site_id, page_id, feature_key, feature_value, value_type,
         source_url, extraction_method, observed_at, confidence, completeness_score,
         evidence_quality, evidence_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_id,
            site_id,
            page_id,
            feature_key,
            raw_value,
            value_type,
            source_url,
            extraction_method,
            observed_at,
            confidence,
            completeness_score,
            evidence_quality,
            evidence_id,
        ),
    )
    conn.commit()
    return int(cur.lastrowid)


def enqueue_site(
    conn: sqlite3.Connection,
    domain: str,
    industry: str,
    priority: int = 100,
) -> None:
    now = utc_now()
    conn.execute(
        """
        INSERT INTO crawl_queue (domain, industry, status, priority, created_at, updated_at)
        VALUES (?, ?, 'queued', ?, ?, ?)
        ON CONFLICT(domain, industry)
        DO UPDATE SET priority = excluded.priority, updated_at = excluded.updated_at
        """,
        (domain, industry, priority, now, now),
    )
    conn.commit()


def update_queue_status(
    conn: sqlite3.Connection,
    domain: str,
    industry: str,
    status: str,
    run_id: str | None = None,
    last_error: str | None = None,
) -> None:
    conn.execute(
        """
        UPDATE crawl_queue
        SET status = ?, attempts = attempts + CASE WHEN ? IS NOT NULL THEN 1 ELSE 0 END,
            last_run_id = COALESCE(?, last_run_id), last_error = ?,
            updated_at = ?
        WHERE domain = ? AND industry = ?
        """,
        (status, run_id, run_id, last_error, utc_now(), domain, industry),
    )
    conn.commit()


def add_failure(
    conn: sqlite3.Connection,
    run_id: str,
    site_id: int,
    page_id: int | None,
    url: str,
    stage: str,
    failure_reason: str,
    status_code: int | None,
    detail: str,
) -> None:
    conn.execute(
        """
        INSERT INTO crawl_failures
        (run_id, site_id, page_id, url, stage, failure_reason, status_code,
         detail, observed_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_id,
            site_id,
            page_id,
            url,
            stage,
            failure_reason,
            status_code,
            detail[:4000],
            utc_now(),
        ),
    )
    conn.commit()


def start_crawl_batch(
    conn: sqlite3.Connection,
    batch_id: str,
    command: str,
    seed_path: str,
    offset: int,
    limit_count: int,
    workers: int,
    max_pages: int,
    timeout: int,
    site_timeout: int,
    batch_timeout: int,
    total_sites: int,
) -> None:
    now = utc_now()
    conn.execute(
        """
        INSERT INTO crawl_batches
        (batch_id, command, seed_path, offset, limit_count, workers, max_pages,
         timeout, site_timeout, batch_timeout, total_sites, started_at, updated_at,
         status, queue_remaining, next_offset)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'running', ?, ?)
        """,
        (
            batch_id,
            command,
            seed_path,
            offset,
            limit_count,
            workers,
            max_pages,
            timeout,
            site_timeout,
            batch_timeout,
            total_sites,
            now,
            now,
            total_sites,
            offset,
        ),
    )
    conn.commit()


def upsert_crawl_batch_site(
    conn: sqlite3.Connection,
    batch_id: str,
    seed_offset: int,
    domain: str,
    industry: str,
    status: str,
    worker_id: int | None = None,
    attempts: int = 0,
    retry_count: int = 0,
    run_id: str | None = None,
    pages_crawled: int = 0,
    rendered_pages: int = 0,
    failure_reason: str | None = None,
    elapsed_seconds: float = 0.0,
    result: dict[str, Any] | None = None,
    mark_started: bool = False,
    mark_completed: bool = False,
) -> None:
    now = utc_now()
    conn.execute(
        """
        INSERT INTO crawl_batch_sites
        (batch_id, seed_offset, domain, industry, status, worker_id, attempts,
         retry_count, run_id, pages_crawled, rendered_pages, failure_reason,
         elapsed_seconds, result_json, started_at, completed_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(batch_id, seed_offset)
        DO UPDATE SET
            status = excluded.status,
            worker_id = excluded.worker_id,
            attempts = excluded.attempts,
            retry_count = excluded.retry_count,
            run_id = excluded.run_id,
            pages_crawled = excluded.pages_crawled,
            rendered_pages = excluded.rendered_pages,
            failure_reason = excluded.failure_reason,
            elapsed_seconds = excluded.elapsed_seconds,
            result_json = excluded.result_json,
            started_at = COALESCE(crawl_batch_sites.started_at, excluded.started_at),
            completed_at = COALESCE(excluded.completed_at, crawl_batch_sites.completed_at),
            updated_at = excluded.updated_at
        """,
        (
            batch_id,
            seed_offset,
            domain,
            industry,
            status,
            worker_id,
            attempts,
            retry_count,
            run_id,
            pages_crawled,
            rendered_pages,
            failure_reason,
            elapsed_seconds,
            json.dumps(result or {}, sort_keys=True),
            now if mark_started else None,
            now if mark_completed else None,
            now,
        ),
    )
    conn.commit()


def update_crawl_batch_metrics(
    conn: sqlite3.Connection,
    batch_id: str,
    *,
    active_workers: int,
    queue_remaining: int,
    completed_sites: int,
    failed_sites: int,
    retry_count: int,
    throughput_sites_per_minute: float,
    avg_crawl_seconds: float,
    success_rate: float,
    failure_rate: dict[str, int],
    eta_seconds: float | None,
    next_offset: int,
    status: str = "running",
    stopped_reason: str | None = None,
) -> None:
    conn.execute(
        """
        UPDATE crawl_batches
        SET updated_at = ?, status = ?, active_workers = ?, queue_remaining = ?,
            completed_sites = ?, failed_sites = ?, retry_count = ?,
            throughput_sites_per_minute = ?, avg_crawl_seconds = ?,
            success_rate = ?, failure_rate_json = ?, eta_seconds = ?,
            next_offset = ?, stopped_reason = COALESCE(?, stopped_reason)
        WHERE batch_id = ?
        """,
        (
            utc_now(),
            status,
            active_workers,
            queue_remaining,
            completed_sites,
            failed_sites,
            retry_count,
            throughput_sites_per_minute,
            avg_crawl_seconds,
            success_rate,
            json.dumps(failure_rate, sort_keys=True),
            eta_seconds,
            next_offset,
            stopped_reason,
            batch_id,
        ),
    )
    conn.commit()


def finish_crawl_batch(
    conn: sqlite3.Connection,
    batch_id: str,
    status: str,
    stopped_reason: str | None,
) -> None:
    conn.execute(
        """
        UPDATE crawl_batches
        SET status = ?, stopped_reason = ?, completed_at = ?, updated_at = ?,
            active_workers = 0
        WHERE batch_id = ?
        """,
        (status, stopped_reason, utc_now(), utc_now(), batch_id),
    )
    conn.commit()


def insert_validation_sample(
    conn: sqlite3.Connection,
    observation_id: int,
    feature_key: str,
    source_url: str,
    expected_value: str,
    evidence_text: str,
    verification_status: str,
    verification_method: str,
    notes: str,
) -> None:
    conn.execute(
        """
        INSERT INTO validation_samples
        (sampled_at, observation_id, feature_key, source_url, expected_value,
         evidence_text, verification_status, verification_method, notes)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            utc_now(),
            observation_id,
            feature_key,
            source_url,
            expected_value,
            evidence_text[:4000],
            verification_status,
            verification_method,
            notes,
        ),
    )
    conn.commit()
