from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from . import db
from .pattern_model import pattern_graph_from_rows, pattern_record_from_row


def list_patterns(
    db_path: str | Path = db.DEFAULT_DB_PATH,
    *,
    source_dataset: str = "observatory",
    category: str = "",
    industry: str = "",
    lifecycle_state: str = "",
    min_confidence: float = 0.0,
    limit: int = 100,
) -> list[dict[str, Any]]:
    conn = db.connect(db_path)
    db.init_db(conn)
    try:
        rows = _pattern_rows(
            conn,
            source_dataset=source_dataset,
            category=category,
            industry=industry,
            lifecycle_state=lifecycle_state,
            min_confidence=min_confidence,
            limit=limit,
        )
        return [pattern_record_from_row(row) for row in rows]
    finally:
        conn.close()


def get_pattern(
    db_path: str | Path = db.DEFAULT_DB_PATH,
    pattern_id: str = "",
    *,
    source_dataset: str = "observatory",
) -> dict[str, Any] | None:
    if not pattern_id:
        return None
    conn = db.connect(db_path)
    db.init_db(conn)
    try:
        row = conn.execute(
            """
            SELECT *
            FROM pattern_catalog
            WHERE pattern_uid = ?
               OR (feature_key = ? AND source_dataset = ?)
            ORDER BY updated_at DESC
            LIMIT 1
            """,
            (pattern_id, pattern_id, source_dataset),
        ).fetchone()
        return pattern_record_from_row(row) if row else None
    finally:
        conn.close()


def pattern_graph(
    db_path: str | Path = db.DEFAULT_DB_PATH,
    *,
    source_dataset: str = "observatory",
    relationship_type: str = "",
    limit: int = 500,
) -> dict[str, Any]:
    conn = db.connect(db_path)
    db.init_db(conn)
    try:
        clauses = ["source_dataset = ?"]
        params: list[Any] = [source_dataset]
        if relationship_type:
            clauses.append("relationship_type = ?")
            params.append(relationship_type)
        rows = conn.execute(
            f"""
            SELECT *
            FROM pattern_relationships
            WHERE {" AND ".join(clauses)}
            ORDER BY confidence DESC, support DESC, relationship_type
            LIMIT ?
            """,
            params + [limit],
        ).fetchall()
        graph = pattern_graph_from_rows(rows)
        if graph["nodes"]:
            hydrate_graph_nodes(conn, graph["nodes"])
        return graph
    finally:
        conn.close()


def pattern_experiments(
    db_path: str | Path = db.DEFAULT_DB_PATH,
    *,
    source_dataset: str = "observatory",
    pattern_id: str = "",
    status: str = "",
    limit: int = 100,
) -> list[dict[str, Any]]:
    conn = db.connect(db_path)
    db.init_db(conn)
    try:
        clauses = ["e.source_dataset = ?"]
        params: list[Any] = [source_dataset]
        if pattern_id:
            clauses.append("(e.pattern_uid = ? OR e.feature_key = ?)")
            params.extend([pattern_id, pattern_id])
        if status:
            clauses.append("e.status = ?")
            params.append(status)
        return [
            experiment_record(dict(row))
            for row in conn.execute(
                f"""
                SELECT e.*, p.name, p.category, p.lifecycle_state
                FROM pattern_experiments e
                JOIN pattern_catalog p ON p.pattern_uid = e.pattern_uid
                WHERE {" AND ".join(clauses)}
                ORDER BY e.status, p.confidence DESC, p.prevalence DESC
                LIMIT ?
                """,
                params + [limit],
            ).fetchall()
        ]
    finally:
        conn.close()


def export_patterns_payload(
    db_path: str | Path = db.DEFAULT_DB_PATH,
    *,
    source_dataset: str = "observatory",
    limit: int = 1000,
) -> dict[str, Any]:
    patterns = list_patterns(db_path, source_dataset=source_dataset, limit=limit)
    graph = pattern_graph(db_path, source_dataset=source_dataset, limit=limit * 2)
    experiments = pattern_experiments(db_path, source_dataset=source_dataset, limit=limit)
    return {
        "producer": "seo_skytree",
        "object": "pattern_service_export",
        "source_dataset": source_dataset,
        "patterns": patterns,
        "graph": graph,
        "experiments": experiments,
    }


def write_patterns_export(
    db_path: str | Path,
    output_path: str | Path,
    *,
    source_dataset: str = "observatory",
    output_format: str = "json",
    limit: int = 1000,
) -> str:
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    payload = export_patterns_payload(db_path, source_dataset=source_dataset, limit=limit)
    if output_format == "jsonl":
        rows = payload["patterns"]
        output.write_text(
            "\n".join(json.dumps(row, sort_keys=True) for row in rows) + "\n",
            encoding="utf-8",
        )
    else:
        output.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    return str(output)


def _pattern_rows(
    conn: sqlite3.Connection,
    *,
    source_dataset: str,
    category: str,
    industry: str,
    lifecycle_state: str,
    min_confidence: float,
    limit: int,
) -> list[sqlite3.Row]:
    clauses = ["source_dataset = ?"]
    params: list[Any] = [source_dataset]
    if category:
        clauses.append("category = ?")
        params.append(category)
    if industry:
        clauses.append("(industries_json LIKE ? OR industry_stats_json LIKE ?)")
        params.extend([f"%{industry}%", f"%\"industry\": \"{industry}\"%"])
    if lifecycle_state:
        clauses.append("lifecycle_state = ?")
        params.append(lifecycle_state)
    if min_confidence:
        clauses.append("confidence >= ?")
        params.append(float(min_confidence))
    return conn.execute(
        f"""
        SELECT *
        FROM pattern_catalog
        WHERE {" AND ".join(clauses)}
        ORDER BY
          CASE lifecycle_state
            WHEN 'Established' THEN 0
            WHEN 'Strong' THEN 1
            WHEN 'Candidate' THEN 2
            WHEN 'Repeated' THEN 3
            WHEN 'Observed' THEN 4
            WHEN 'Deprecated' THEN 5
            WHEN 'Rejected' THEN 6
            ELSE 7
          END,
          confidence DESC,
          prevalence DESC,
          frequency DESC,
          name
        LIMIT ?
        """,
        params + [limit],
    ).fetchall()


def hydrate_graph_nodes(conn: sqlite3.Connection, nodes: list[dict[str, Any]]) -> None:
    by_id = {node["id"]: node for node in nodes}
    placeholders = ",".join("?" for _ in by_id)
    if not placeholders:
        return
    for row in conn.execute(
        f"""
        SELECT pattern_uid, name, category, lifecycle_state, confidence
        FROM pattern_catalog
        WHERE pattern_uid IN ({placeholders})
        """,
        list(by_id),
    ).fetchall():
        by_id[row["pattern_uid"]].update(
            {
                "name": row["name"],
                "category": row["category"],
                "lifecycle_state": row["lifecycle_state"],
                "confidence": row["confidence"],
            }
        )


def experiment_record(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["experiment_uid"],
        "pattern_id": row["pattern_uid"],
        "pattern_name": row.get("name", ""),
        "feature_key": row["feature_key"],
        "category": row.get("category", ""),
        "lifecycle_state": row.get("lifecycle_state", ""),
        "hypothesis_question": row["hypothesis_question"],
        "test_design": row["test_design"],
        "required_data": load_json(row.get("required_data_json"), []),
        "primary_metrics": load_json(row.get("primary_metrics_json"), []),
        "segmentation": load_json(row.get("segmentation_json"), []),
        "risks": load_json(row.get("risks_json"), []),
        "minimum_sample": row["minimum_sample"],
        "causation_warning": row["causation_warning"],
        "status": row["status"],
        "evidence_result": load_json(row.get("evidence_result_json"), {}),
        "pattern_effect": row.get("pattern_effect", "unknown"),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "completed_at": row.get("completed_at"),
    }


def load_json(value: Any, default: Any) -> Any:
    if value in (None, ""):
        return default
    try:
        parsed = json.loads(str(value))
    except json.JSONDecodeError:
        return default
    return parsed
