from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from . import db
from .firstvault_client import FirstVaultClient
from .pattern_model import pattern_record_from_row
from .patterns import signals_from_observation


DEFAULT_FIRSTVAULT_URL = "http://127.0.0.1:8877"
MAX_CRAWL_OBSERVATIONS = 500
MAX_PATTERN_EXPORTS = 5000
MAX_PATTERN_EVIDENCE = 3
MAX_INTELLIGENCE_METRICS = 2000


def firstvault_url() -> str:
    return os.environ.get("FIRSTVAULT_URL", DEFAULT_FIRSTVAULT_URL).rstrip("/")


def export_completed_crawl(
    db_path: str | Path = db.DEFAULT_DB_PATH,
    run_id: str = "",
    base_url: str | None = None,
    *,
    dry_run: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    if not run_id:
        return {"status": "skipped", "reason": "missing run_id"}
    exporter = FirstVaultExporter(db_path, base_url, dry_run=dry_run, force=force)
    return exporter.export_crawl_run(run_id)


def export_pattern_run(
    db_path: str | Path = db.DEFAULT_DB_PATH,
    report_path: str | None = None,
    base_url: str | None = None,
    *,
    dry_run: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    exporter = FirstVaultExporter(db_path, base_url, dry_run=dry_run, force=force)
    return exporter.export_patterns(report_path)


def export_site_analysis(
    db_path: str | Path = db.DEFAULT_DB_PATH,
    analysis_id: str = "",
    base_url: str | None = None,
    *,
    dry_run: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    if not analysis_id:
        return {"status": "skipped", "reason": "missing analysis_id"}
    exporter = FirstVaultExporter(db_path, base_url, dry_run=dry_run, force=force)
    return exporter.export_site_analysis(analysis_id)


def export_intelligence_run(
    db_path: str | Path = db.DEFAULT_DB_PATH,
    outcome_run_id: str = "",
    report_path: str | None = None,
    base_url: str | None = None,
    *,
    dry_run: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    if not outcome_run_id:
        return {"status": "skipped", "reason": "missing outcome_run_id"}
    exporter = FirstVaultExporter(db_path, base_url, dry_run=dry_run, force=force)
    return exporter.export_intelligence(outcome_run_id, report_path)


class FirstVaultExporter:
    def __init__(
        self,
        db_path: str | Path = db.DEFAULT_DB_PATH,
        base_url: str | None = None,
        *,
        dry_run: bool = False,
        force: bool = False,
    ) -> None:
        self.db_path = Path(db_path)
        self.base_url = (base_url or firstvault_url()).rstrip("/")
        self.client = FirstVaultClient(self.base_url)
        self.dry_run = dry_run
        self.force = force
        self.sync_id = ""
        self.started = 0.0
        self.stats = {
            "pending": 0,
            "exported": 0,
            "skipped": 0,
            "failed": 0,
            "objects": {},
            "relationships_created": 0,
            "dry_run": dry_run,
            "force": force,
        }
        self.last_error: str | None = None

    def export_crawl_run(self, run_id: str) -> dict[str, Any]:
        conn = db.connect(self.db_path)
        db.init_db(conn)
        self._start_sync(conn, "crawl", run_id)
        try:
            if not self.dry_run and not self._firstvault_available(conn):
                return self._finish_sync(conn, "failed")
            run = conn.execute(
                """
                SELECT r.*, s.domain, s.industry, s.root_url
                FROM extraction_runs r
                JOIN sites s ON s.site_id = r.site_id
                WHERE r.run_id = ?
                """,
                (run_id,),
            ).fetchone()
            if not run or run["status"] != "completed":
                self.last_error = "crawl run is missing or not completed"
                return self._finish_sync(conn, "skipped")
            site_entity = self._export_site(conn, run)
            pages = conn.execute(
                """
                SELECT *
                FROM pages
                WHERE run_id = ?
                ORDER BY page_id
                """,
                (run_id,),
            ).fetchall()
            for page in pages:
                page_entity = self._export_page(conn, page, run)
                self._relationship(
                    conn,
                    "has_page",
                    site_entity,
                    page_entity,
                    {"source": "skytree", "run_id": run_id},
                )
            observations = conn.execute(
                """
                SELECT o.*, e.evidence_text, e.raw_value, e.evidence_id,
                       e.source_url AS evidence_source_url, e.page_id AS evidence_page_id
                FROM observations o
                JOIN evidence e ON e.evidence_id = o.evidence_id
                WHERE o.run_id = ?
                ORDER BY o.observation_id
                LIMIT ?
                """,
                (run_id, MAX_CRAWL_OBSERVATIONS),
            ).fetchall()
            page_entities = {int(page["page_id"]): fv_page_id(page["page_id"]) for page in pages}
            for observation in observations:
                page_id = observation["page_id"]
                page_entity = page_entities.get(int(page_id)) if page_id else ""
                self._export_observation_bundle(conn, observation, run, site_entity, page_entity)
            doc_entity = self._export_crawl_report(conn, run, len(pages), len(observations))
            self._relationship(conn, "generated_report", site_entity, doc_entity, {"run_id": run_id})
            return self._finish_sync(conn, "completed")
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            return self._finish_sync(conn, "failed")
        finally:
            conn.close()

    def export_patterns(self, report_path: str | None) -> dict[str, Any]:
        conn = db.connect(self.db_path)
        db.init_db(conn)
        trigger_id = report_path or "patterns"
        self._start_sync(conn, "patterns", trigger_id)
        try:
            if not self.dry_run and not self._firstvault_available(conn):
                return self._finish_sync(conn, "failed")
            run_entity = self._export_run_entity(
                conn,
                "patterns",
                trigger_id,
                "SEO Skytree Pattern Run",
                {"report_path": report_path},
            )
            if report_path:
                doc_entity = self._export_report_document(
                    conn,
                    report_path,
                    "pattern_report",
                    "SEO Skytree Pattern Discoveries",
                )
                self._relationship(conn, "generated_report", run_entity, doc_entity, {"report_path": report_path})
            catalog_count = conn.execute(
                """
                SELECT COUNT(*) AS count
                FROM pattern_catalog
                WHERE source_dataset = 'observatory'
                """
            ).fetchone()["count"]
            if catalog_count:
                self._export_pattern_catalog(conn)
            else:
                pattern_rows = conn.execute(
                    """
                    SELECT *
                    FROM patterns
                    WHERE source_dataset = 'observatory'
                    ORDER BY updated_at DESC, confidence DESC, prevalence DESC
                    LIMIT ?
                    """,
                    (MAX_PATTERN_EXPORTS,),
                ).fetchall()
                for pattern in pattern_rows:
                    pattern_entity = self._export_pattern(conn, pattern)
                    samples = self._pattern_evidence_rows(
                        conn,
                        pattern["feature_key"],
                        pattern["industry"],
                        MAX_PATTERN_EVIDENCE,
                    )
                    for sample in samples:
                        site_entity = self._export_site(conn, sample)
                        page_entity = self._export_page_sample(conn, sample) if sample["page_id"] else ""
                        self._export_observation_bundle(
                            conn,
                            sample,
                            sample,
                            site_entity,
                            page_entity,
                            include_patterns=False,
                        )
                        evidence_entity = fv_evidence_entity_id(fv_evidence_id(sample["evidence_id"]))
                        relationship_context = {
                            "feature_key": pattern["feature_key"],
                            "run_id": sample["run_id"],
                        }
                        self._relationship(conn, "supported_by", pattern_entity, evidence_entity, relationship_context)
                        self._relationship(conn, "observed_on", pattern_entity, site_entity, relationship_context)
            return self._finish_sync(conn, "completed")
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            return self._finish_sync(conn, "failed")
        finally:
            conn.close()

    def export_site_analysis(self, analysis_id: str) -> dict[str, Any]:
        conn = db.connect(self.db_path)
        db.init_db(conn)
        self._start_sync(conn, "site_analysis", analysis_id)
        try:
            if not self.dry_run and not self._firstvault_available(conn):
                return self._finish_sync(conn, "failed")
            analysis = conn.execute(
                """
                SELECT *
                FROM site_analyses
                WHERE analysis_id = ?
                """,
                (analysis_id,),
            ).fetchone()
            if not analysis or analysis["status"] != "completed":
                self.last_error = "site analysis is missing or not completed"
                return self._finish_sync(conn, "skipped")
            site = conn.execute(
                "SELECT * FROM sites WHERE domain = ?",
                (analysis["canonical_domain"],),
            ).fetchone()
            if site:
                site_entity = self._export_site(conn, site)
            else:
                site_entity = fv_site_id(analysis["canonical_domain"])
                self._entity(
                    conn,
                    site_entity,
                    "site",
                    analysis["canonical_domain"],
                    "Website analyzed by SEO Skytree.",
                    {"producer": "seo_skytree"},
                    {"domain": analysis["canonical_domain"], "industry": analysis["industry"]},
                    source_type="site",
                    source_id=analysis["canonical_domain"],
                )
            report_path = analysis["report_path"]
            if report_path:
                doc_entity = self._export_report_document(
                    conn,
                    report_path,
                    "site_analysis_report",
                    f"SEO Skytree Site Analysis: {analysis['canonical_domain']}",
                )
                self._relationship(conn, "generated_report", site_entity, doc_entity, {"analysis_id": analysis_id})
            return self._finish_sync(conn, "completed")
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            return self._finish_sync(conn, "failed")
        finally:
            conn.close()

    def export_intelligence(self, outcome_run_id: str, report_path: str | None) -> dict[str, Any]:
        conn = db.connect(self.db_path)
        db.init_db(conn)
        self._start_sync(conn, "intelligence", outcome_run_id)
        try:
            if not self.dry_run and not self._firstvault_available(conn):
                return self._finish_sync(conn, "failed")
            run_entity = self._export_run_entity(
                conn,
                "intelligence",
                outcome_run_id,
                "SEO Skytree Intelligence Run",
                {"outcome_run_id": outcome_run_id, "report_path": report_path},
            )
            if report_path:
                doc_entity = self._export_report_document(
                    conn,
                    report_path,
                    "intelligence_report",
                    "SEO Skytree Intelligence Report",
                )
                self._relationship(conn, "generated_report", run_entity, doc_entity, {"outcome_run_id": outcome_run_id})
            metrics = conn.execute(
                """
                SELECT m.*, s.industry, s.root_url
                FROM site_outcome_metrics m
                JOIN sites s ON s.site_id = m.site_id
                WHERE m.outcome_run_id = ?
                ORDER BY m.site_id, m.metric_key
                LIMIT ?
                """,
                (outcome_run_id, MAX_INTELLIGENCE_METRICS),
            ).fetchall()
            for metric in metrics:
                site_entity = self._export_site(conn, metric)
                obs_id = fv_outcome_observation_id(outcome_run_id, metric["site_id"], metric["metric_key"], metric["source"])
                evd_id = fv_outcome_evidence_id(outcome_run_id, metric["site_id"], metric["metric_key"], metric["source"])
                observation_entity = fv_observation_entity_id(obs_id)
                evidence_entity = fv_evidence_entity_id(evd_id)
                value = metric["metric_value"] if metric["metric_value"] is not None else metric["metric_text"]
                self._observation(
                    conn,
                    obs_id,
                    {
                        "subject_entity_id": site_entity,
                        "observation_type": "skytree_outcome_metric",
                        "observation_key": metric["metric_key"],
                        "value": value,
                        "confidence": metric["confidence"],
                        "observed_at": metric["observed_at"],
                        "metadata": {"producer": "seo_skytree", "outcome_run_id": outcome_run_id},
                        "properties": {
                            "domain": metric["domain"],
                            "metric_key": metric["metric_key"],
                            "source": metric["source"],
                            "source_detail": metric["source_detail"],
                        },
                    },
                    source_type="outcome_metric",
                    source_id=f"{outcome_run_id}:{metric['site_id']}:{metric['metric_key']}:{metric['source']}",
                )
                self._entity(
                    conn,
                    observation_entity,
                    "observation",
                    metric["metric_key"],
                    "Skytree outcome metric observation.",
                    {"producer": "seo_skytree", "firstvault_object_type": "observation", "firstvault_object_id": obs_id},
                    {"value": value, "domain": metric["domain"], "outcome_run_id": outcome_run_id},
                    source_type="observation_entity",
                    source_id=obs_id,
                )
                self._evidence(
                    conn,
                    evd_id,
                    {
                        "observation_id": obs_id,
                        "entity_id": site_entity,
                        "evidence_type": "metric_source",
                        "source_uri": metric["source"],
                        "title": f"{metric['metric_key']} source",
                        "text": metric["source_detail"],
                        "confidence": metric["confidence"],
                        "metadata": {"producer": "seo_skytree", "outcome_run_id": outcome_run_id},
                        "properties": {"metric_key": metric["metric_key"], "domain": metric["domain"]},
                    },
                    source_type="outcome_evidence",
                    source_id=evd_id,
                )
                self._entity(
                    conn,
                    evidence_entity,
                    "evidence",
                    f"{metric['metric_key']} evidence",
                    "Evidence source for a Skytree outcome metric.",
                    {"producer": "seo_skytree", "firstvault_object_type": "evidence", "firstvault_object_id": evd_id},
                    {"source": metric["source"], "source_detail": metric["source_detail"]},
                    source_type="evidence_entity",
                    source_id=evd_id,
                )
                self._relationship(conn, "has_observation", site_entity, observation_entity, {"outcome_run_id": outcome_run_id})
                self._relationship(conn, "supported_by", observation_entity, evidence_entity, {"outcome_run_id": outcome_run_id})
            outcome_patterns = conn.execute(
                """
                SELECT *
                FROM outcome_peer_patterns
                WHERE outcome_run_id = ?
                ORDER BY confidence DESC, delta DESC
                LIMIT ?
                """,
                (outcome_run_id, MAX_PATTERN_EXPORTS),
            ).fetchall()
            for pattern in outcome_patterns:
                self._export_outcome_pattern(conn, pattern)
            return self._finish_sync(conn, "completed")
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            return self._finish_sync(conn, "failed")
        finally:
            conn.close()

    def _firstvault_available(self, conn: sqlite3.Connection) -> bool:
        try:
            self.client.summary()
            return True
        except Exception as exc:
            self.last_error = f"FirstVault unavailable at {self.base_url}: {type(exc).__name__}: {exc}"
            return False

    def _start_sync(self, conn: sqlite3.Connection, trigger_type: str, trigger_id: str) -> None:
        self.sync_id = str(uuid.uuid4())
        self.started = time.monotonic()
        if self.dry_run:
            self.sync_id = f"dry-run-{self.sync_id}"
            return
        conn.execute(
            """
            INSERT INTO firstvault_sync_runs
            (sync_id, trigger_type, trigger_id, firstvault_base_url, started_at, status)
            VALUES (?, ?, ?, ?, ?, 'running')
            """,
            (self.sync_id, trigger_type, trigger_id, self.base_url, db.utc_now()),
        )
        conn.commit()

    def _finish_sync(self, conn: sqlite3.Connection, status: str) -> dict[str, Any]:
        duration = round(time.monotonic() - self.started, 3) if self.started else 0.0
        final_status = "dry_run" if self.dry_run else ("failed" if self.stats["failed"] else status)
        if self.dry_run:
            return {
                "sync_id": self.sync_id,
                "status": final_status,
                "firstvault_base_url": self.base_url,
                "pending": self.stats["pending"],
                "exported": 0,
                "skipped": self.stats["skipped"],
                "failed": self.stats["failed"],
                "objects": self.stats["objects"],
                "relationships_created": 0,
                "duration_seconds": duration,
                "last_error": self.last_error,
                "dry_run": True,
                "force": self.force,
            }
        conn.execute(
            """
            UPDATE firstvault_sync_runs
            SET completed_at = ?, status = ?, pending_count = ?, exported_count = ?,
                skipped_count = ?, failed_count = ?, duration_seconds = ?,
                last_error = ?
            WHERE sync_id = ?
            """,
            (
                db.utc_now(),
                final_status,
                self.stats["pending"],
                self.stats["exported"],
                self.stats["skipped"],
                self.stats["failed"],
                duration,
                self.last_error,
                self.sync_id,
            ),
        )
        conn.commit()
        return {
            "sync_id": self.sync_id,
            "status": final_status,
            "firstvault_base_url": self.base_url,
            "pending": self.stats["pending"],
            "exported": self.stats["exported"],
            "skipped": self.stats["skipped"],
            "failed": self.stats["failed"],
            "objects": self.stats["objects"],
            "relationships_created": self.stats["relationships_created"],
            "duration_seconds": duration,
            "last_error": self.last_error,
            "dry_run": False,
            "force": self.force,
        }

    def _export_site(self, conn: sqlite3.Connection, row: sqlite3.Row) -> str:
        site_id = row["site_id"] if "site_id" in row.keys() else row["domain"]
        domain = row["domain"]
        entity_id = fv_site_id(site_id)
        self._entity(
            conn,
            entity_id,
            "site",
            domain,
            "Website observed by SEO Skytree.",
            {"producer": "seo_skytree"},
            {
                "domain": domain,
                "root_url": row["root_url"] if "root_url" in row.keys() else "",
                "industry": row["industry"] if "industry" in row.keys() else "",
                "skytree_site_id": site_id,
            },
            source_type="site",
            source_id=str(site_id),
        )
        return entity_id

    def _export_page(self, conn: sqlite3.Connection, page: sqlite3.Row, run: sqlite3.Row) -> str:
        entity_id = fv_page_id(page["page_id"])
        self._entity(
            conn,
            entity_id,
            "page",
            page["title"] or page["url"],
            "Web page observed by SEO Skytree.",
            {"producer": "seo_skytree"},
            {
                "url": page["url"],
                "final_url": page["final_url"],
                "status_code": page["status_code"],
                "page_type": page["page_type"],
                "canonical_url": page["canonical_url"],
                "run_id": page["run_id"],
                "site_id": page["site_id"],
                "domain": run["domain"],
            },
            source_type="page",
            source_id=str(page["page_id"]),
        )
        return entity_id

    def _export_page_sample(self, conn: sqlite3.Connection, row: sqlite3.Row) -> str:
        entity_id = fv_page_id(row["page_id"])
        self._entity(
            conn,
            entity_id,
            "page",
            row["page_title"] or row["page_url"] or row["source_url"],
            "Web page observed by SEO Skytree.",
            {"producer": "seo_skytree"},
            {
                "url": row["page_url"] or row["source_url"],
                "final_url": row["page_final_url"] or "",
                "status_code": row["page_status_code"],
                "page_type": row["page_type"] or "",
                "canonical_url": row["page_canonical_url"] or "",
                "run_id": row["run_id"],
                "site_id": row["site_id"],
                "domain": row["domain"],
            },
            source_type="page",
            source_id=str(row["page_id"]),
        )
        return entity_id

    def _export_pattern(self, conn: sqlite3.Connection, pattern: sqlite3.Row) -> str:
        entity_id = fv_pattern_id(pattern["feature_key"], pattern["industry"])
        self._entity(
            conn,
            entity_id,
            "pattern",
            pattern["feature_key"],
            "Pattern mined by SEO Skytree.",
            {"producer": "seo_skytree"},
            {
                "feature_key": pattern["feature_key"],
                "industry": pattern["industry"],
                "prevalence": pattern["prevalence"],
                "frequency": pattern["frequency"],
                "sample_size": pattern["sample_size"],
                "confidence": pattern["confidence"],
                "trend": pattern["trend"],
                "first_seen_at": pattern["first_seen_at"],
                "last_seen_at": pattern["last_seen_at"],
            },
            source_type="pattern",
            source_id=f"{pattern['feature_key']}:{pattern['industry']}",
        )
        return entity_id

    def _export_pattern_catalog(self, conn: sqlite3.Connection) -> None:
        pattern_rows = conn.execute(
            """
            SELECT *
            FROM pattern_catalog
            WHERE source_dataset = 'observatory'
            ORDER BY
              CASE lifecycle_state
                WHEN 'Established' THEN 0
                WHEN 'Strong' THEN 1
                WHEN 'Candidate' THEN 2
                WHEN 'Repeated' THEN 3
                WHEN 'Observed' THEN 4
                ELSE 5
              END,
              confidence DESC,
              prevalence DESC
            LIMIT ?
            """,
            (MAX_PATTERN_EXPORTS,),
        ).fetchall()
        for pattern in pattern_rows:
            self._export_pattern_object(conn, pattern)
        relationships = conn.execute(
            """
            SELECT *
            FROM pattern_relationships
            WHERE source_dataset = 'observatory'
            ORDER BY confidence DESC, support DESC
            LIMIT ?
            """,
            (MAX_PATTERN_EXPORTS,),
        ).fetchall()
        for relationship in relationships:
            self._relationship(
                conn,
                relationship["relationship_type"],
                fv_pattern_catalog_id(relationship["source_pattern_uid"]),
                fv_pattern_catalog_id(relationship["target_pattern_uid"]),
                {
                    "producer": "seo_skytree",
                    "relationship_uid": relationship["relationship_uid"],
                    "industry": relationship["industry"],
                    "support": relationship["support"],
                    "sample_size": relationship["sample_size"],
                    "confidence": relationship["confidence"],
                    "interpretation": relationship["interpretation"],
                    "evidence": db.deserialize_value(relationship["evidence_json"]),
                },
            )
        experiments = conn.execute(
            """
            SELECT *
            FROM pattern_experiments
            WHERE source_dataset = 'observatory'
            ORDER BY status, updated_at DESC
            LIMIT ?
            """,
            (MAX_PATTERN_EXPORTS,),
        ).fetchall()
        for experiment in experiments:
            self._export_pattern_experiment(conn, experiment)

    def _export_pattern_object(self, conn: sqlite3.Connection, pattern: sqlite3.Row) -> str:
        record = pattern_record_from_row(pattern)
        entity_id = fv_pattern_catalog_id(pattern["pattern_uid"])
        self._entity(
            conn,
            entity_id,
            "pattern",
            record["name"],
            record["description"],
            {
                "producer": "seo_skytree",
                "object": "pattern",
                "schema": "schemas/pattern.schema.json",
            },
            record,
            source_type="pattern",
            source_id=pattern["pattern_uid"],
        )
        for website in record["supporting_websites"][:MAX_PATTERN_EVIDENCE]:
            domain = website.get("domain")
            if not domain:
                continue
            site_entity = fv_site_id(domain)
            self._entity(
                conn,
                site_entity,
                "site",
                domain,
                "Website supporting a SEO Skytree pattern observation.",
                {"producer": "seo_skytree"},
                {
                    "domain": domain,
                    "industry": website.get("industry", ""),
                    "source_url": website.get("source_url", ""),
                },
                source_type="site",
                source_id=domain,
            )
            self._relationship(
                conn,
                "observed_on",
                entity_id,
                site_entity,
                {
                    "producer": "seo_skytree",
                    "pattern_uid": pattern["pattern_uid"],
                    "source_url": website.get("source_url", ""),
                    "industry": website.get("industry", ""),
                },
            )
        return entity_id

    def _export_pattern_experiment(self, conn: sqlite3.Connection, experiment: sqlite3.Row) -> str:
        entity_id = fv_pattern_experiment_id(experiment["experiment_uid"])
        payload = {
            "experiment_uid": experiment["experiment_uid"],
            "pattern_uid": experiment["pattern_uid"],
            "feature_key": experiment["feature_key"],
            "hypothesis_question": experiment["hypothesis_question"],
            "test_design": experiment["test_design"],
            "required_data": db.deserialize_value(experiment["required_data_json"]),
            "primary_metrics": db.deserialize_value(experiment["primary_metrics_json"]),
            "segmentation": db.deserialize_value(experiment["segmentation_json"]),
            "risks": db.deserialize_value(experiment["risks_json"]),
            "minimum_sample": experiment["minimum_sample"],
            "causation_warning": experiment["causation_warning"],
            "status": experiment["status"],
            "evidence_result": db.deserialize_value(experiment["evidence_result_json"]),
            "pattern_effect": experiment["pattern_effect"],
            "created_at": experiment["created_at"],
            "updated_at": experiment["updated_at"],
            "completed_at": experiment["completed_at"],
        }
        self._entity(
            conn,
            entity_id,
            "experiment",
            experiment["hypothesis_question"],
            "Pattern experiment proposed by SEO Skytree.",
            {"producer": "seo_skytree", "object": "pattern_experiment"},
            payload,
            source_type="pattern_experiment",
            source_id=experiment["experiment_uid"],
        )
        self._relationship(
            conn,
            "tests_pattern",
            entity_id,
            fv_pattern_catalog_id(experiment["pattern_uid"]),
            {
                "producer": "seo_skytree",
                "experiment_uid": experiment["experiment_uid"],
                "status": experiment["status"],
            },
        )
        return entity_id

    def _export_outcome_pattern(self, conn: sqlite3.Connection, pattern: sqlite3.Row) -> str:
        entity_id = fv_outcome_pattern_id(
            pattern["outcome_run_id"],
            pattern["feature_key"],
            pattern["industry"],
        )
        self._entity(
            conn,
            entity_id,
            "pattern",
            pattern["feature_key"],
            "Outcome-peer pattern candidate from SEO Skytree Intelligence.",
            {"producer": "seo_skytree"},
            {
                "feature_key": pattern["feature_key"],
                "industry": pattern["industry"],
                "peer_group_status": pattern["peer_group_status"],
                "winner_prevalence": pattern["winner_prevalence"],
                "control_prevalence": pattern["control_prevalence"],
                "delta": pattern["delta"],
                "confidence": pattern["confidence"],
                "outcome_run_id": pattern["outcome_run_id"],
            },
            source_type="outcome_pattern",
            source_id=f"{pattern['outcome_run_id']}:{pattern['feature_key']}:{pattern['industry']}",
        )
        return entity_id

    def _export_observation_bundle(
        self,
        conn: sqlite3.Connection,
        observation: sqlite3.Row,
        run: sqlite3.Row,
        site_entity: str,
        page_entity: str,
        include_patterns: bool = True,
    ) -> None:
        observed_value = db.deserialize_value(observation["feature_value"])
        observation_id = fv_observation_id(observation["observation_id"])
        evidence_id = fv_evidence_id(observation["evidence_id"])
        observation_entity = fv_observation_entity_id(observation_id)
        evidence_entity = fv_evidence_entity_id(evidence_id)
        self._observation(
            conn,
            observation_id,
            {
                "subject_entity_id": site_entity,
                "observation_type": "skytree_observation",
                "observation_key": observation["feature_key"],
                "value": observed_value,
                "confidence": observation["confidence"],
                "observed_at": observation["observed_at"],
                "metadata": {"producer": "seo_skytree", "run_id": observation["run_id"]},
                "properties": {
                    "feature_key": observation["feature_key"],
                    "source_url": observation["source_url"],
                    "extraction_method": observation["extraction_method"],
                    "site_id": observation["site_id"],
                    "page_id": observation["page_id"],
                    "completeness_score": observation["completeness_score"],
                    "evidence_quality": observation["evidence_quality"],
                },
            },
            source_type="observation",
            source_id=str(observation["observation_id"]),
        )
        self._entity(
            conn,
            observation_entity,
            "observation",
            observation["feature_key"],
            "Observation exported from SEO Skytree.",
            {"producer": "seo_skytree", "firstvault_object_type": "observation", "firstvault_object_id": observation_id},
            {"feature_key": observation["feature_key"], "value": observed_value, "run_id": observation["run_id"]},
            source_type="observation_entity",
            source_id=observation_id,
        )
        self._evidence(
            conn,
            evidence_id,
            {
                "observation_id": observation_id,
                "entity_id": site_entity,
                "evidence_type": "skytree_extraction",
                "source_uri": observation["evidence_source_url"] or observation["source_url"],
                "title": observation["feature_key"],
                "text": observation["evidence_text"],
                "confidence": observation["confidence"],
                "metadata": {"producer": "seo_skytree", "run_id": observation["run_id"]},
                "properties": {
                    "feature_key": observation["feature_key"],
                    "raw_value": observation["raw_value"],
                    "extraction_method": observation["extraction_method"],
                    "evidence_quality": observation["evidence_quality"],
                },
            },
            source_type="evidence",
            source_id=str(observation["evidence_id"]),
        )
        self._entity(
            conn,
            evidence_entity,
            "evidence",
            observation["feature_key"],
            "Evidence exported from SEO Skytree.",
            {"producer": "seo_skytree", "firstvault_object_type": "evidence", "firstvault_object_id": evidence_id},
            {"source_url": observation["source_url"], "feature_key": observation["feature_key"]},
            source_type="evidence_entity",
            source_id=evidence_id,
        )
        self._relationship(conn, "has_observation", site_entity, observation_entity, {"run_id": observation["run_id"]})
        if page_entity:
            self._relationship(conn, "derived_from", evidence_entity, page_entity, {"run_id": observation["run_id"]})
        if not include_patterns:
            return
        for signal in signals_from_observation(observation["feature_key"], observed_value):
            pattern_entity = fv_pattern_id(signal, run["industry"])
            self._entity(
                conn,
                pattern_entity,
                "pattern",
                signal,
                "Observed pattern signal from SEO Skytree.",
                {"producer": "seo_skytree"},
                {"feature_key": signal, "industry": run["industry"], "run_id": observation["run_id"]},
                source_type="pattern_signal",
                source_id=f"{signal}:{run['industry']}",
                update_existing=False,
            )
            relationship_context = {"feature_key": signal, "run_id": observation["run_id"]}
            self._relationship(conn, "exhibits_pattern", site_entity, pattern_entity, relationship_context)
            self._relationship(conn, "observed_on", pattern_entity, site_entity, relationship_context)
            self._relationship(conn, "supported_by", pattern_entity, evidence_entity, relationship_context)

    def _export_evidence_row(self, conn: sqlite3.Connection, evidence_row: sqlite3.Row, context: sqlite3.Row) -> str:
        evidence_id = fv_evidence_id(evidence_row["evidence_id"])
        evidence_entity = fv_evidence_entity_id(evidence_id)
        site_entity = fv_site_id(evidence_row["site_id"] if "site_id" in evidence_row.keys() else context["site_id"])
        observation_id = fv_observation_id(evidence_row["observation_id"])
        self._evidence(
            conn,
            evidence_id,
            {
                "observation_id": observation_id,
                "entity_id": site_entity,
                "evidence_type": "skytree_extraction",
                "source_uri": evidence_row["source_url"],
                "title": evidence_row["feature_key"] if "feature_key" in evidence_row.keys() else "Pattern evidence",
                "text": evidence_row["evidence_text"],
                "confidence": evidence_row["confidence"],
                "metadata": {"producer": "seo_skytree"},
                "properties": {"evidence_quality": evidence_row["evidence_quality"]},
            },
            source_type="evidence",
            source_id=str(evidence_row["evidence_id"]),
        )
        self._entity(
            conn,
            evidence_entity,
            "evidence",
            evidence_row["feature_key"] if "feature_key" in evidence_row.keys() else "Pattern evidence",
            "Evidence exported from SEO Skytree.",
            {"producer": "seo_skytree", "firstvault_object_type": "evidence", "firstvault_object_id": evidence_id},
            {"source_url": evidence_row["source_url"]},
            source_type="evidence_entity",
            source_id=evidence_id,
        )
        return evidence_entity

    def _pattern_evidence_rows(
        self,
        conn: sqlite3.Connection,
        feature_key: str,
        industry: str,
        limit: int,
    ) -> list[sqlite3.Row]:
        clauses = ["pso.signal_key = ?"]
        params: list[Any] = [feature_key]
        if industry != "ALL":
            clauses.append("s.industry = ?")
            params.append(industry)
        return conn.execute(
            f"""
            SELECT o.observation_id, o.site_id, o.run_id, o.page_id, o.feature_key,
                   o.feature_value, o.source_url, o.extraction_method,
                   o.observed_at, o.confidence, o.completeness_score,
                   o.evidence_quality,
                   e.evidence_id, e.evidence_text, e.raw_value,
                   e.source_url AS evidence_source_url,
                   e.page_id AS evidence_page_id,
                   p.url AS page_url, p.final_url AS page_final_url,
                   p.status_code AS page_status_code,
                   p.page_type AS page_type, p.canonical_url AS page_canonical_url,
                   p.title AS page_title,
                   s.domain, s.industry, s.root_url
            FROM pattern_signal_observations pso
            JOIN observations o ON o.observation_id = pso.observation_id
            JOIN evidence e ON e.evidence_id = o.evidence_id
            LEFT JOIN pages p ON p.page_id = o.page_id
            JOIN sites s ON s.site_id = pso.site_id
            WHERE {" AND ".join(clauses)}
              AND pso.source_dataset = 'observatory'
            ORDER BY o.evidence_quality DESC, o.confidence DESC, s.domain
            LIMIT ?
            """,
            params + [limit],
        ).fetchall()

    def _export_run_entity(
        self,
        conn: sqlite3.Connection,
        run_type: str,
        run_id: str,
        name: str,
        properties: dict[str, Any],
    ) -> str:
        entity_id = fv_run_id(run_type, run_id)
        self._entity(
            conn,
            entity_id,
            "skytree_run",
            name,
            "SEO Skytree producer run.",
            {"producer": "seo_skytree"},
            {"run_type": run_type, "run_id": run_id, **properties},
            source_type="run",
            source_id=f"{run_type}:{run_id}",
        )
        return entity_id

    def _export_report_document(
        self,
        conn: sqlite3.Connection,
        report_path: str,
        report_type: str,
        title: str,
    ) -> str:
        path = Path(report_path)
        body = ""
        if path.exists():
            body = path.read_text(encoding="utf-8", errors="replace")
        document_id = fv_document_id(report_type, report_path)
        document_entity = fv_document_entity_id(document_id)
        self._document(
            conn,
            document_id,
            {
                "title": title,
                "body": body,
                "uri": str(path),
                "mime_type": "text/markdown",
                "metadata": {"producer": "seo_skytree", "report_type": report_type},
                "properties": {"report_path": str(path), "report_type": report_type},
            },
            source_type="document",
            source_id=f"{report_type}:{report_path}",
        )
        self._entity(
            conn,
            document_entity,
            "document",
            title,
            "Report document exported from SEO Skytree.",
            {"producer": "seo_skytree", "firstvault_object_type": "document", "firstvault_object_id": document_id},
            {"report_path": str(path), "report_type": report_type},
            source_type="document_entity",
            source_id=document_id,
        )
        return document_entity

    def _export_crawl_report(
        self,
        conn: sqlite3.Connection,
        run: sqlite3.Row,
        page_count: int,
        exported_observation_count: int,
    ) -> str:
        total_observations = conn.execute(
            "SELECT COUNT(*) AS count FROM observations WHERE run_id = ?",
            (run["run_id"],),
        ).fetchone()["count"]
        total_evidence = conn.execute(
            """
            SELECT COUNT(*) AS count
            FROM evidence e
            JOIN observations o ON o.evidence_id = e.evidence_id
            WHERE o.run_id = ?
            """,
            (run["run_id"],),
        ).fetchone()["count"]
        document_id = fv_document_id("crawl_report", run["run_id"])
        document_entity = fv_document_entity_id(document_id)
        body = "\n".join(
            [
                f"# SEO Skytree Crawl Report: {run['domain']}",
                "",
                f"- Run ID: {run['run_id']}",
                f"- Site ID: {run['site_id']}",
                f"- Industry: {run['industry']}",
                f"- Status: {run['status']}",
                f"- Pages crawled: {run['pages_crawled']}",
                f"- Page entities exported: {page_count}",
                f"- Observations: {total_observations}",
                f"- Observation objects considered for export: {exported_observation_count}",
                f"- Evidence records: {total_evidence}",
                f"- Started: {run['started_at']}",
                f"- Completed: {run['completed_at']}",
            ]
        )
        self._document(
            conn,
            document_id,
            {
                "title": f"SEO Skytree Crawl Report: {run['domain']}",
                "body": body,
                "uri": f"skytree://crawl-runs/{run['run_id']}",
                "mime_type": "text/markdown",
                "metadata": {"producer": "seo_skytree", "report_type": "crawl_report"},
                "properties": {
                    "run_id": run["run_id"],
                    "site_id": run["site_id"],
                    "domain": run["domain"],
                    "industry": run["industry"],
                    "report_type": "crawl_report",
                },
            },
            source_type="document",
            source_id=f"crawl_report:{run['run_id']}",
        )
        self._entity(
            conn,
            document_entity,
            "document",
            f"SEO Skytree Crawl Report: {run['domain']}",
            "Crawl report document exported from SEO Skytree.",
            {"producer": "seo_skytree", "firstvault_object_type": "document", "firstvault_object_id": document_id},
            {"run_id": run["run_id"], "report_type": "crawl_report", "domain": run["domain"]},
            source_type="document_entity",
            source_id=document_id,
        )
        return document_entity

    def _entity(
        self,
        conn: sqlite3.Connection,
        entity_id: str,
        entity_type: str,
        name: str,
        description: str,
        metadata: dict[str, Any],
        properties: dict[str, Any],
        *,
        source_type: str,
        source_id: str,
        update_existing: bool = True,
    ) -> None:
        payload = {
            "entity_type": entity_type,
            "name": name,
            "description": description,
            "metadata": metadata,
            "properties": properties,
        }
        self._export_object(
            conn,
            f"entity:{entity_id}",
            source_type,
            source_id,
            "entity",
            entity_id,
            payload,
            lambda: self.client.upsert_entity(entity_id, payload),
            update_existing=update_existing,
        )

    def _relationship(
        self,
        conn: sqlite3.Connection,
        relationship_type: str,
        source_entity_id: str,
        target_entity_id: str,
        properties: dict[str, Any],
    ) -> None:
        relationship_id = fv_relationship_id(relationship_type, source_entity_id, target_entity_id)
        payload = {
            "source_entity_id": source_entity_id,
            "target_entity_id": target_entity_id,
            "relationship_type": relationship_type,
            "label": relationship_type,
            "directed": True,
            "confidence": 1.0,
            "metadata": {"producer": "seo_skytree"},
            "properties": properties,
        }
        before = self.stats["exported"]
        self._export_object(
            conn,
            f"relationship:{relationship_id}",
            "relationship",
            relationship_id,
            "relationship",
            relationship_id,
            payload,
            lambda: self.client.upsert_relationship(relationship_id, payload),
        )
        if self.stats["exported"] > before:
            self.stats["relationships_created"] += 1

    def _observation(
        self,
        conn: sqlite3.Connection,
        observation_id: str,
        payload: dict[str, Any],
        *,
        source_type: str,
        source_id: str,
    ) -> None:
        self._export_object(
            conn,
            f"observation:{observation_id}",
            source_type,
            source_id,
            "observation",
            observation_id,
            payload,
            lambda: self.client.upsert_observation(observation_id, payload),
        )

    def _evidence(
        self,
        conn: sqlite3.Connection,
        evidence_id: str,
        payload: dict[str, Any],
        *,
        source_type: str,
        source_id: str,
    ) -> None:
        self._export_object(
            conn,
            f"evidence:{evidence_id}",
            source_type,
            source_id,
            "evidence",
            evidence_id,
            payload,
            lambda: self.client.upsert_evidence(evidence_id, payload),
        )

    def _document(
        self,
        conn: sqlite3.Connection,
        document_id: str,
        payload: dict[str, Any],
        *,
        source_type: str,
        source_id: str,
    ) -> None:
        self._export_object(
            conn,
            f"document:{document_id}",
            source_type,
            source_id,
            "document",
            document_id,
            payload,
            lambda: self.client.upsert_document(document_id, payload),
        )

    def _export_object(
        self,
        conn: sqlite3.Connection,
        item_key: str,
        source_type: str,
        source_id: str,
        firstvault_type: str,
        firstvault_id: str,
        payload: dict[str, Any],
        sender: Callable[[], Any],
        update_existing: bool = True,
    ) -> None:
        payload_hash = content_hash(payload)
        existing = conn.execute(
            """
            SELECT content_hash, status
            FROM firstvault_sync_items
            WHERE item_key = ?
            """,
            (item_key,),
        ).fetchone()
        increment_object_count(self.stats["objects"], firstvault_type, "seen")
        if (
            existing
            and not self.force
            and existing["content_hash"] == payload_hash
            and existing["status"] == "exported"
        ):
            self.stats["skipped"] += 1
            increment_object_count(self.stats["objects"], firstvault_type, "skipped")
            return
        if existing and not self.force and existing["status"] == "exported" and not update_existing:
            self.stats["skipped"] += 1
            increment_object_count(self.stats["objects"], firstvault_type, "skipped")
            return

        self.stats["pending"] += 1
        if self.dry_run:
            increment_object_count(self.stats["objects"], firstvault_type, "pending")
            return
        now = db.utc_now()
        conn.execute(
            """
            INSERT INTO firstvault_sync_items
            (item_key, sync_id, source_type, source_id, firstvault_type,
             firstvault_id, content_hash, status, attempts, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', 0, ?)
            ON CONFLICT(item_key)
            DO UPDATE SET sync_id = excluded.sync_id,
                          source_type = excluded.source_type,
                          source_id = excluded.source_id,
                          firstvault_type = excluded.firstvault_type,
                          firstvault_id = excluded.firstvault_id,
                          content_hash = excluded.content_hash,
                          status = 'pending',
                          updated_at = excluded.updated_at
            """,
            (item_key, self.sync_id, source_type, source_id, firstvault_type, firstvault_id, payload_hash, now),
        )
        conn.commit()
        started = time.monotonic()
        try:
            result = sender()
            if isinstance(result, dict) and result.get("error") and result.get("error") != "not found":
                raise RuntimeError(str(result["error"]))
            duration = round(time.monotonic() - started, 3)
            conn.execute(
                """
                UPDATE firstvault_sync_items
                SET status = 'exported', attempts = attempts + 1, last_error = NULL,
                    last_exported_at = ?, updated_at = ?, duration_seconds = ?
                WHERE item_key = ?
                """,
                (db.utc_now(), db.utc_now(), duration, item_key),
            )
            self.stats["exported"] += 1
            increment_object_count(self.stats["objects"], firstvault_type, "exported")
        except Exception as exc:
            duration = round(time.monotonic() - started, 3)
            error = f"{type(exc).__name__}: {exc}"
            self.last_error = error
            conn.execute(
                """
                UPDATE firstvault_sync_items
                SET status = 'failed', attempts = attempts + 1, last_error = ?,
                    updated_at = ?, duration_seconds = ?
                WHERE item_key = ?
                """,
                (error, db.utc_now(), duration, item_key),
            )
            self.stats["failed"] += 1
            increment_object_count(self.stats["objects"], firstvault_type, "failed")
        finally:
            conn.commit()


def increment_object_count(target: dict[str, Any], firstvault_type: str, bucket: str) -> None:
    target.setdefault(firstvault_type, {}).setdefault(bucket, 0)
    target[firstvault_type][bucket] += 1


def content_hash(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def slug(value: Any, max_len: int = 80) -> str:
    text = str(value)
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").lower()
    if not cleaned:
        cleaned = hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]
    if len(cleaned) > max_len:
        cleaned = f"{cleaned[:max_len]}_{hashlib.sha1(text.encode('utf-8')).hexdigest()[:10]}"
    return cleaned


def short_hash(value: Any) -> str:
    return hashlib.sha1(str(value).encode("utf-8")).hexdigest()[:16]


def fv_site_id(site_id_or_domain: Any) -> str:
    return f"skytree_site_{slug(site_id_or_domain)}"


def fv_page_id(page_id: Any) -> str:
    return f"skytree_page_{slug(page_id)}"


def fv_pattern_id(feature_key: str, industry: str) -> str:
    return f"skytree_pattern_{short_hash(feature_key + '::' + industry)}"


def fv_pattern_catalog_id(pattern_uid: str) -> str:
    return f"skytree_pattern_{slug(pattern_uid)}"


def fv_pattern_experiment_id(experiment_uid: str) -> str:
    return f"skytree_pattern_experiment_{slug(experiment_uid)}"


def fv_outcome_pattern_id(outcome_run_id: str, feature_key: str, industry: str) -> str:
    return f"skytree_outcome_pattern_{short_hash(outcome_run_id + '::' + feature_key + '::' + industry)}"


def fv_observation_id(observation_id: Any) -> str:
    return f"skytree_observation_{slug(observation_id)}"


def fv_observation_entity_id(observation_id: Any) -> str:
    return f"skytree_observation_entity_{slug(observation_id)}"


def fv_outcome_observation_id(outcome_run_id: str, site_id: Any, metric_key: str, source: str) -> str:
    return f"skytree_outcome_observation_{short_hash(outcome_run_id + ':' + str(site_id) + ':' + metric_key + ':' + source)}"


def fv_evidence_id(evidence_id: Any) -> str:
    return f"skytree_evidence_{slug(evidence_id)}"


def fv_evidence_entity_id(evidence_id: Any) -> str:
    return f"skytree_evidence_entity_{slug(evidence_id)}"


def fv_outcome_evidence_id(outcome_run_id: str, site_id: Any, metric_key: str, source: str) -> str:
    return f"skytree_outcome_evidence_{short_hash(outcome_run_id + ':' + str(site_id) + ':' + metric_key + ':' + source)}"


def fv_document_id(report_type: str, report_path: str) -> str:
    return f"skytree_document_{slug(report_type)}_{short_hash(report_path)}"


def fv_document_entity_id(document_id: str) -> str:
    return f"skytree_document_entity_{slug(document_id)}"


def fv_run_id(run_type: str, run_id: str) -> str:
    return f"skytree_run_{slug(run_type)}_{short_hash(run_id)}"


def fv_relationship_id(relationship_type: str, source_entity_id: str, target_entity_id: str) -> str:
    return f"skytree_rel_{short_hash(relationship_type + ':' + source_entity_id + ':' + target_entity_id)}"


def run_firstvault_sync(
    db_path: str | Path = db.DEFAULT_DB_PATH,
    sync_type: str = "all",
    since: str | None = None,
    dry_run: bool = False,
    force: bool = False,
    base_url: str | None = None,
) -> dict[str, Any]:
    sync_type = sync_type.strip().lower()
    allowed = {"crawl", "patterns", "analysis", "intelligence", "all"}
    if sync_type not in allowed:
        raise ValueError(f"sync type must be one of {sorted(allowed)}")
    targets = firstvault_sync_targets(db_path, sync_type, since)
    result: dict[str, Any] = {
        "status": "dry_run" if dry_run else "completed",
        "sync_type": sync_type,
        "since": since,
        "dry_run": dry_run,
        "force": force,
        "selected": len(targets),
        "targets": targets,
        "runs": [],
        "totals": empty_sync_totals(),
    }
    for target in targets:
        if target["type"] == "crawl":
            sync = export_completed_crawl(
                db_path,
                target["id"],
                base_url,
                dry_run=dry_run,
                force=force,
            )
        elif target["type"] == "patterns":
            sync = export_pattern_run(
                db_path,
                target.get("report_path"),
                base_url,
                dry_run=dry_run,
                force=force,
            )
        elif target["type"] == "analysis":
            sync = export_site_analysis(
                db_path,
                target["id"],
                base_url,
                dry_run=dry_run,
                force=force,
            )
        elif target["type"] == "intelligence":
            sync = export_intelligence_run(
                db_path,
                target["id"],
                target.get("report_path"),
                base_url,
                dry_run=dry_run,
                force=force,
            )
        else:
            continue
        result["runs"].append({"target": target, "sync": sync})
        merge_sync_totals(result["totals"], sync)
        if sync.get("status") == "failed":
            result["status"] = "failed"
    return result


def firstvault_sync_targets(
    db_path: str | Path = db.DEFAULT_DB_PATH,
    sync_type: str = "all",
    since: str | None = None,
) -> list[dict[str, Any]]:
    conn = db.connect(db_path)
    db.init_db(conn)
    try:
        targets: list[dict[str, Any]] = []
        if sync_type in {"crawl", "all"}:
            targets.extend(crawl_sync_targets(conn, since))
        if sync_type in {"patterns", "all"}:
            targets.extend(pattern_sync_targets(conn, since))
        if sync_type in {"analysis", "all"}:
            targets.extend(analysis_sync_targets(conn, since))
        if sync_type in {"intelligence", "all"}:
            targets.extend(intelligence_sync_targets(conn, since))
        return targets
    finally:
        conn.close()


def crawl_sync_targets(conn: sqlite3.Connection, since: str | None) -> list[dict[str, Any]]:
    params: list[Any] = []
    since_clause = ""
    if since:
        since_clause = "AND COALESCE(r.completed_at, r.started_at) >= ?"
        params.append(since)
    return [
        {
            "type": "crawl",
            "id": row["run_id"],
            "timestamp": row["timestamp"],
            "label": row["domain"],
        }
        for row in conn.execute(
            f"""
            SELECT r.run_id, COALESCE(r.completed_at, r.started_at) AS timestamp,
                   s.domain
            FROM extraction_runs r
            JOIN sites s ON s.site_id = r.site_id
            WHERE r.status = 'completed'
              AND r.pages_crawled > 0
              {since_clause}
            ORDER BY COALESCE(r.completed_at, r.started_at), s.domain
            """,
            params,
        ).fetchall()
    ]


def pattern_sync_targets(conn: sqlite3.Connection, since: str | None) -> list[dict[str, Any]]:
    row = conn.execute(
        """
        SELECT COUNT(*) AS count, MAX(updated_at) AS timestamp
        FROM patterns
        """
    ).fetchone()
    if not row or not row["count"]:
        return []
    timestamp = row["timestamp"] or ""
    if since and timestamp < since:
        return []
    report_path = latest_pattern_report_path(conn)
    return [
        {
            "type": "patterns",
            "id": report_path or "patterns",
            "timestamp": timestamp,
            "label": "current pattern library",
            "report_path": report_path,
        }
    ]


def analysis_sync_targets(conn: sqlite3.Connection, since: str | None) -> list[dict[str, Any]]:
    params: list[Any] = []
    since_clause = ""
    if since:
        since_clause = "AND COALESCE(completed_at, updated_at, started_at) >= ?"
        params.append(since)
    return [
        {
            "type": "analysis",
            "id": row["analysis_id"],
            "timestamp": row["timestamp"],
            "label": row["canonical_domain"],
            "report_path": row["report_path"],
        }
        for row in conn.execute(
            f"""
            SELECT analysis_id, canonical_domain, report_path,
                   COALESCE(completed_at, updated_at, started_at) AS timestamp
            FROM site_analyses
            WHERE status = 'completed'
              {since_clause}
            ORDER BY COALESCE(completed_at, updated_at, started_at), canonical_domain
            """,
            params,
        ).fetchall()
    ]


def intelligence_sync_targets(conn: sqlite3.Connection, since: str | None) -> list[dict[str, Any]]:
    params: list[Any] = []
    since_clause = ""
    if since:
        since_clause = "AND COALESCE(completed_at, started_at) >= ?"
        params.append(since)
    report_path = latest_report_path_from_sync_items(conn, "intelligence_report") or default_existing_report(
        Path("reports/skytree_intelligence.md")
    )
    return [
        {
            "type": "intelligence",
            "id": row["outcome_run_id"],
            "timestamp": row["timestamp"],
            "label": f"{row['sites_seen']} sites, {row['metrics_written']} metrics",
            "report_path": report_path,
        }
        for row in conn.execute(
            f"""
            SELECT outcome_run_id, sites_seen, metrics_written,
                   COALESCE(completed_at, started_at) AS timestamp
            FROM outcome_ingestion_runs
            WHERE status = 'completed'
              {since_clause}
            ORDER BY COALESCE(completed_at, started_at), outcome_run_id
            """,
            params,
        ).fetchall()
    ]


def latest_pattern_report_path(conn: sqlite3.Connection) -> str | None:
    row = conn.execute(
        """
        SELECT trigger_id
        FROM firstvault_sync_runs
        WHERE trigger_type = 'patterns'
          AND trigger_id <> 'patterns'
        ORDER BY started_at DESC
        LIMIT 1
        """
    ).fetchone()
    if row and row["trigger_id"]:
        return row["trigger_id"]
    return latest_report_path_from_sync_items(conn, "pattern_report") or default_existing_report(
        Path("reports/pattern_discoveries.md")
    )


def latest_report_path_from_sync_items(conn: sqlite3.Connection, report_type: str) -> str | None:
    row = conn.execute(
        """
        SELECT source_id
        FROM firstvault_sync_items
        WHERE source_type = 'document'
          AND source_id LIKE ?
        ORDER BY updated_at DESC
        LIMIT 1
        """,
        (f"{report_type}:%",),
    ).fetchone()
    if not row or not row["source_id"]:
        return None
    return str(row["source_id"]).split(":", 1)[1]


def default_existing_report(path: Path) -> str | None:
    return str(path) if path.exists() else None


def empty_sync_totals() -> dict[str, Any]:
    return {
        "pending": 0,
        "exported": 0,
        "skipped": 0,
        "failed": 0,
        "relationships_created": 0,
        "objects": {},
    }


def merge_sync_totals(target: dict[str, Any], sync: dict[str, Any]) -> None:
    for key in ("pending", "exported", "skipped", "failed", "relationships_created"):
        target[key] += int(sync.get(key) or 0)
    for firstvault_type, buckets in (sync.get("objects") or {}).items():
        for bucket, count in buckets.items():
            target["objects"].setdefault(firstvault_type, {}).setdefault(bucket, 0)
            target["objects"][firstvault_type][bucket] += int(count)


def sync_status(db_path: str | Path = db.DEFAULT_DB_PATH) -> dict[str, Any]:
    conn = db.connect(db_path)
    db.init_db(conn)
    try:
        latest = conn.execute(
            """
            SELECT *
            FROM firstvault_sync_runs
            ORDER BY started_at DESC
            LIMIT 1
            """
        ).fetchone()
        item_status = [
            dict(row)
            for row in conn.execute(
                """
                SELECT status, COUNT(*) AS count
                FROM firstvault_sync_items
                GROUP BY status
                ORDER BY status
                """
            ).fetchall()
        ]
        recent_runs = [
            dict(row)
            for row in conn.execute(
                """
                SELECT sync_id, trigger_type, trigger_id, status,
                       pending_count, exported_count, skipped_count,
                       failed_count, duration_seconds, started_at,
                       completed_at, COALESCE(last_error, '') AS last_error
                FROM firstvault_sync_runs
                ORDER BY started_at DESC
                LIMIT 10
                """
            ).fetchall()
        ]
        type_status = [
            dict(row)
            for row in conn.execute(
                """
                SELECT firstvault_type, status, COUNT(*) AS count
                FROM firstvault_sync_items
                GROUP BY firstvault_type, status
                ORDER BY firstvault_type, status
                """
            ).fetchall()
        ]
        return {
            "latest": dict(latest) if latest else None,
            "item_status": item_status,
            "type_status": type_status,
            "recent_runs": recent_runs,
        }
    finally:
        conn.close()
