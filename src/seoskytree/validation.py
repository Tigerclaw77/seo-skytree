from __future__ import annotations

import random
import re
from pathlib import Path
from typing import Any

from . import db


CHECKABLE_FEATURES = {
    "page_title_present": ("html:title", re.compile(r"<title[\s>]", re.I), "boolean"),
    "page_meta_description_present": (
        "html:meta_description",
        re.compile(r"<meta[^>]+(?:name|property)=['\"]?description['\"]?", re.I),
        "boolean",
    ),
    "page_canonical_present": (
        "html:link_rel_canonical",
        re.compile(r"<link[^>]+rel=['\"][^'\"]*canonical", re.I),
        "boolean",
    ),
    "page_hreflang_count": (
        "html:link_rel_alternate_hreflang",
        re.compile(r"hreflang\s*=", re.I),
        "count",
    ),
    "page_schema_present": (
        "html:structured_data_types",
        re.compile(r"application/ld\+json|itemscope|itemtype\s*=", re.I),
        "boolean",
    ),
    "page_breadcrumbs_present": (
        "html:breadcrumb_detection",
        re.compile(r"breadcrumb|BreadcrumbList|aria-label=['\"]breadcrumb", re.I),
        "boolean",
    ),
    "page_h1_count": ("html:h1_count", re.compile(r"<h1[\s>]", re.I), "count"),
    "page_open_graph_present": (
        "html:open_graph_meta",
        re.compile(r"<meta[^>]+(?:property|name)=['\"]og:", re.I),
        "boolean",
    ),
    "page_twitter_card_present": (
        "html:twitter_card_meta",
        re.compile(r"<meta[^>]+(?:property|name)=['\"]twitter:", re.I),
        "boolean",
    ),
}


def validate_sample(
    db_path: str | Path = db.DEFAULT_DB_PATH,
    sample_size: int = 160,
    report_path: str | Path = "reports/accuracy_report.md",
) -> dict[str, Any]:
    conn = db.connect(db_path)
    db.init_db(conn)
    rows = conn.execute(
        """
        SELECT o.observation_id, o.feature_key, o.feature_value, o.source_url,
               o.extraction_method, e.evidence_text, p.raw_html_path
        FROM observations o
        JOIN evidence e ON e.evidence_id = o.evidence_id
        LEFT JOIN pages p ON p.page_id = o.page_id
        WHERE o.feature_key IN ({})
          AND p.raw_html_path IS NOT NULL
        """.format(",".join(["?"] * len(CHECKABLE_FEATURES))),
        list(CHECKABLE_FEATURES.keys()),
    ).fetchall()

    sampled = random.sample(rows, min(sample_size, len(rows))) if rows else []
    results: list[dict[str, Any]] = []
    for row in sampled:
        result = verify_row(row)
        results.append(result | {"feature_key": row["feature_key"]})
        db.insert_validation_sample(
            conn,
            int(row["observation_id"]),
            row["feature_key"],
            row["source_url"],
            row["feature_value"],
            row["evidence_text"],
            result["status"],
            "raw_html_regex_reference",
            result["notes"],
        )

    confusion = build_confusion(results)
    precision, recall = aggregate_precision_recall(confusion)
    failure_modes = summarize_failures(results)
    failure_categories = [
        dict(row)
        for row in conn.execute(
            """
            SELECT failure_reason, COUNT(*) AS count
            FROM crawl_failures
            GROUP BY failure_reason
            ORDER BY count DESC, failure_reason
            """
        ).fetchall()
    ]
    report = build_report(
        len(sampled),
        len([item for item in results if item["status"] in {"correct", "incorrect"}]),
        precision,
        recall,
        confusion,
        failure_modes,
        failure_categories,
    )
    report_path = Path(report_path)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(report, encoding="utf-8")
    conn.close()
    return {
        "sampled": len(sampled),
        "checkable": len([item for item in results if item["status"] in {"correct", "incorrect"}]),
        "precision": round(precision, 3),
        "recall": round(recall, 3),
        "report_path": str(report_path),
        "failure_modes": failure_modes,
        "failure_categories": failure_categories,
        "confusion": confusion,
    }


def verify_row(row: Any) -> dict[str, Any]:
    raw_path = Path(row["raw_html_path"])
    if not raw_path.exists():
        return {
            "status": "uncheckable",
            "observed_positive": False,
            "expected_positive": False,
            "notes": "raw HTML snapshot missing",
        }
    html = raw_path.read_text(encoding="utf-8", errors="ignore")
    observed = db.deserialize_value(row["feature_value"])
    feature_key = row["feature_key"]
    _, pattern, feature_kind = CHECKABLE_FEATURES[feature_key]

    if feature_kind == "count":
        expected_count = len(pattern.findall(html))
        if isinstance(observed, int):
            correct = abs(observed - expected_count) <= 1
            return {
                "status": "correct" if correct else "incorrect",
                "observed_positive": observed > 0,
                "expected_positive": expected_count > 0,
                "notes": f"observed={observed}; regex_count={expected_count}",
            }
        return {
            "status": "uncheckable",
            "observed_positive": False,
            "expected_positive": expected_count > 0,
            "notes": f"non-integer observed value: {observed}",
        }

    expected = bool(pattern.search(html))
    if isinstance(observed, bool):
        return {
            "status": "correct" if observed == expected else "incorrect",
            "observed_positive": observed,
            "expected_positive": expected,
            "notes": f"observed={observed}; regex_detected={expected}",
        }
    return {
        "status": "uncheckable",
        "observed_positive": False,
        "expected_positive": expected,
        "notes": f"unsupported observed value type: {type(observed).__name__}",
    }


def build_confusion(results: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    confusion: dict[str, dict[str, int]] = {}
    for item in results:
        if item["status"] not in {"correct", "incorrect"}:
            continue
        feature = item["feature_key"]
        bucket = confusion.setdefault(feature, {"tp": 0, "fp": 0, "tn": 0, "fn": 0})
        observed = bool(item["observed_positive"])
        expected = bool(item["expected_positive"])
        if observed and expected:
            bucket["tp"] += 1
        elif observed and not expected:
            bucket["fp"] += 1
        elif not observed and not expected:
            bucket["tn"] += 1
        else:
            bucket["fn"] += 1
    return confusion


def aggregate_precision_recall(confusion: dict[str, dict[str, int]]) -> tuple[float, float]:
    tp = sum(item["tp"] for item in confusion.values())
    fp = sum(item["fp"] for item in confusion.values())
    fn = sum(item["fn"] for item in confusion.values())
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    return precision, recall


def summarize_failures(results: list[dict[str, Any]]) -> dict[str, int]:
    summary: dict[str, int] = {}
    for item in results:
        if item["status"] != "incorrect":
            continue
        key = item["feature_key"]
        summary[key] = summary.get(key, 0) + 1
    return summary


def build_report(
    sampled: int,
    checkable: int,
    precision: float,
    recall: float,
    confusion: dict[str, dict[str, int]],
    failure_modes: dict[str, int],
    failure_categories: list[dict[str, Any]],
) -> str:
    lines = [
        "# SEO Skytree Accuracy Report",
        "",
        "Generated from stored raw HTML snapshots and crawl failure records.",
        "",
        f"- Sampled observations: {sampled}",
        f"- Checkable observations: {checkable}",
        f"- Precision: {precision:.3f}",
        f"- Recall where measurable: {recall:.3f}",
        "",
        "## Confusion Summary",
        "",
    ]
    if confusion:
        lines.append("| Feature | TP | FP | TN | FN |")
        lines.append("| --- | ---: | ---: | ---: | ---: |")
        for feature, counts in sorted(confusion.items()):
            lines.append(
                f"| {feature} | {counts['tp']} | {counts['fp']} | {counts['tn']} | {counts['fn']} |"
            )
    else:
        lines.append("- No checkable observations sampled.")
    lines.extend(["", "## Extraction Mismatches", ""])
    if failure_modes:
        for feature_key, count in sorted(failure_modes.items(), key=lambda item: (-item[1], item[0])):
            lines.append(f"- {feature_key}: {count} mismatches")
    else:
        lines.append("- No mismatches found in sampled checkable observations.")
    lines.extend(["", "## Crawl Failure Categories", ""])
    if failure_categories:
        for row in failure_categories:
            lines.append(f"- {row['failure_reason']}: {row['count']}")
    else:
        lines.append("- No crawl failures recorded.")
    lines.extend(
        [
            "",
            "## Notes",
            "",
            "- Recall is measurable only for features with a conservative raw-HTML reference pattern.",
            "- Regex references can miss malformed or JavaScript-generated markup.",
            "- Manual validation should still be layered on top in later sprints.",
            "",
        ]
    )
    return "\n".join(lines)
