from __future__ import annotations

import argparse
import concurrent.futures
import csv
import json
import re
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from collections import Counter, deque
from pathlib import Path
from typing import Any

from . import db
from .crawler import CrawlEngine, canonical_host, normalize_root_url
from .dashboard import serve
from .observatory_acquisition import (
    DEFAULT_HEALTH_REPORT,
    add_candidate,
    collect_existing_candidate_evidence,
    decide_admission,
    evaluate_admissions,
    import_candidate_csv,
    import_evidence_csv,
    migrate_existing_proxy_sites_to_candidates,
    observatory_health,
)
from .observatory_validation import DEFAULT_VALIDATION_REPORT, run_observatory_validation
from .outcome_intelligence import DEFAULT_INTELLIGENCE_REPORT, run_skytree_intelligence
from .pattern_api import export_patterns_payload, write_patterns_export
from .pattern_validation import (
    DEFAULT_PATTERN_VALIDATION_REPORT,
    explore_patterns,
    run_pattern_validation,
)
from .patterns import DEFAULT_REPORT_PATH, compute_patterns
from .site_analysis import analyze_site
from .validation import validate_sample


DEFAULT_SEED_PATH = Path("config/seed_corpus.csv")
DEFAULT_SEED_500_PATH = Path("config/seed_corpus_500.csv")
CHECKPOINT_PATH = Path("data/processed/crawl_checkpoint.json")
SITE_RETRYABLE_FAILURES = {
    "timeout",
    "site_timeout",
    "http_429",
    "http_500",
    "http_502",
    "http_503",
    "http_504",
    "connection",
    "subprocess_output_error",
}
SITE_NEVER_RETRY_FAILURES = {"robots_disallowed", "http_403"}
ACTIVE_PROCESSES: dict[str, subprocess.Popen] = {}
KILLED_PROCESS_REASONS: dict[str, str] = {}
ACTIVE_PROCESSES_LOCK = threading.Lock()


def main() -> None:
    parser = argparse.ArgumentParser(prog="seoskytree")
    parser.add_argument("--db", default=str(db.DEFAULT_DB_PATH), help="SQLite database path")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init-db")

    crawl = sub.add_parser("crawl-domain")
    crawl.add_argument("domain")
    crawl.add_argument("--industry", default="unknown")
    crawl.add_argument("--max-pages", type=int, default=4)
    crawl.add_argument("--timeout", type=int, default=8)
    crawl.add_argument("--no-playwright", action="store_true")
    crawl.add_argument(
        "--dataset-role",
        choices=["unverified", "candidate", "observatory", "audit_target"],
        default="unverified",
    )

    seed = sub.add_parser("crawl-seed")
    seed.add_argument("--seed", default=str(DEFAULT_SEED_PATH))
    seed.add_argument("--offset", type=int, default=0)
    seed.add_argument("--limit", type=int, default=100)
    seed.add_argument("--max-pages", type=int, default=4)
    seed.add_argument("--timeout", type=int, default=8)
    seed.add_argument("--site-timeout", type=int, default=180)
    seed.add_argument("--batch-timeout", type=int, default=0)
    seed.add_argument("--workers", type=int, default=5)
    seed.add_argument("--no-playwright", action="store_true")
    seed.add_argument("--quiet", action="store_true")
    seed.add_argument("--dry-run", action="store_true")

    seed500 = sub.add_parser("crawl-seed-500")
    seed500.add_argument("--seed", default=str(DEFAULT_SEED_500_PATH))
    seed500.add_argument("--offset", type=int, default=0)
    seed500.add_argument("--limit", type=int, default=500)
    seed500.add_argument("--max-pages", type=int, default=3)
    seed500.add_argument("--timeout", type=int, default=8)
    seed500.add_argument("--site-timeout", type=int, default=180)
    seed500.add_argument("--batch-timeout", type=int, default=0)
    seed500.add_argument("--workers", type=int, default=5)
    seed500.add_argument("--no-playwright", action="store_true")
    seed500.add_argument("--quiet", action="store_true")
    seed500.add_argument("--dry-run", action="store_true")

    patterns = sub.add_parser("patterns")
    patterns.add_argument("--report", default=str(DEFAULT_REPORT_PATH))
    patterns.add_argument("--no-report", action="store_true")

    patterns_validate = sub.add_parser("patterns-validate")
    patterns_validate.add_argument("--report", default=str(DEFAULT_PATTERN_VALIDATION_REPORT))
    patterns_validate.add_argument("--no-report", action="store_true")
    patterns_validate.add_argument(
        "--source-dataset",
        default="observatory",
        choices=["observatory", "invalid_proxy_legacy", "mixed_legacy"],
    )
    patterns_validate.add_argument(
        "--hypothesis-only",
        action="store_true",
        help="Allow non-Observatory sources only as hypothesis-generating pattern objects.",
    )

    patterns_explore = sub.add_parser("patterns-explore")
    patterns_explore.add_argument("--source-dataset", default="observatory")
    patterns_explore.add_argument("--industry", default="")
    patterns_explore.add_argument("--website-type", default="")
    patterns_explore.add_argument("--category", default="")
    patterns_explore.add_argument("--min-confidence", type=float, default=0.0)
    patterns_explore.add_argument("--stability", default="")
    patterns_explore.add_argument("--frequency-class", default="")
    patterns_explore.add_argument("--emergence", default="")
    patterns_explore.add_argument("--validation-status", default="")
    patterns_explore.add_argument("--limit", type=int, default=50)

    patterns_export = sub.add_parser("patterns-export")
    patterns_export.add_argument("--source-dataset", default="observatory")
    patterns_export.add_argument("--format", choices=["json", "jsonl"], default="json")
    patterns_export.add_argument("--out", default="")
    patterns_export.add_argument("--limit", type=int, default=1000)

    analyze = sub.add_parser("analyze-site")
    analyze.add_argument("domain")
    analyze.add_argument("--industry", default=None)
    analyze.add_argument("--max-pages", type=int, default=4)
    analyze.add_argument("--timeout", type=int, default=8)
    analyze.add_argument("--no-playwright", action="store_true")
    analyze.add_argument("--no-crawl", action="store_true")
    analyze.add_argument("--report-dir", default="reports")

    validate = sub.add_parser("validate")
    validate.add_argument("--sample-size", type=int, default=80)
    validate.add_argument("--report", default="reports/accuracy_report.md")

    observatory_validation = sub.add_parser("validate-observatory")
    observatory_validation.add_argument("--limit", type=int, default=50)
    observatory_validation.add_argument("--report", default=str(DEFAULT_VALIDATION_REPORT))
    observatory_validation.add_argument("--site-report-dir", default="reports/sprint5_site_analyses")

    intelligence = sub.add_parser("intelligence")
    intelligence.add_argument("--csv", default=None, help="Optional manual outcome CSV import")
    intelligence.add_argument("--report", default=str(DEFAULT_INTELLIGENCE_REPORT))
    intelligence.add_argument("--rdap", action="store_true", help="Fetch RDAP domain-age metadata")
    intelligence.add_argument(
        "--search-counts",
        action="store_true",
        help="Fetch low-confidence public search result count estimates",
    )
    intelligence.add_argument("--limit", type=int, default=0)

    candidate_add = sub.add_parser("candidate-add")
    candidate_add.add_argument("domain")
    candidate_add.add_argument("--industry", default="unknown")
    candidate_add.add_argument("--source-name", default="manual")
    candidate_add.add_argument("--source-type", default="manual")
    candidate_add.add_argument("--reason", default="Manual candidate awaiting evidence review.")
    candidate_add.add_argument("--geography", default="")
    candidate_add.add_argument("--business-size", default="")
    candidate_add.add_argument("--website-type", default="")
    candidate_add.add_argument("--notes", default="")

    candidate_import = sub.add_parser("candidate-import")
    candidate_import.add_argument("--csv", required=True)
    candidate_import.add_argument("--source-name", default="user_curated_csv")
    candidate_import.add_argument("--source-type", default="csv_import")
    candidate_import.add_argument("--default-industry", default="unknown")
    candidate_import.add_argument("--dry-run", action="store_true")

    evidence_import = sub.add_parser("evidence-import")
    evidence_import.add_argument("--csv", required=True)
    evidence_import.add_argument("--source", default="manual_csv")
    evidence_import.add_argument("--dry-run", action="store_true")

    evidence_collect = sub.add_parser("evidence-collect")
    evidence_collect.add_argument("--limit", type=int, default=0)

    admissions_evaluate = sub.add_parser("admissions-evaluate")
    admissions_evaluate.add_argument("--limit", type=int, default=0)

    admissions_decide = sub.add_parser("admissions-decide")
    admissions_decide.add_argument("domain")
    admissions_decide.add_argument("--decision", choices=["admit", "reject", "defer"], required=True)
    admissions_decide.add_argument("--reviewer", required=True)
    admissions_decide.add_argument("--reason", required=True)
    admissions_decide.add_argument("--manual-approved", action="store_true")

    health = sub.add_parser("observatory-health")
    health.add_argument("--snapshot", action="store_true")
    health.add_argument("--report", default=str(DEFAULT_HEALTH_REPORT))
    health.add_argument("--no-report", action="store_true")

    sub.add_parser("observatory-migrate-candidates")

    firstvault_sync = sub.add_parser("firstvault-sync")
    firstvault_sync.add_argument("--status", action="store_true")
    firstvault_sync.add_argument("--dry-run", action="store_true")
    firstvault_sync.add_argument("--force", action="store_true")
    firstvault_sync.add_argument("--since", default=None, help="Replay runs updated on or after YYYY-MM-DD")
    firstvault_sync.add_argument(
        "--type",
        dest="sync_type",
        choices=["crawl", "patterns", "analysis", "intelligence", "all"],
        default="all",
    )

    summary = sub.add_parser("summary")
    summary.add_argument("--json", action="store_true")

    dash = sub.add_parser("serve")
    dash.add_argument("--port", type=int, default=8765)

    args = parser.parse_args()
    db_path = Path(args.db)

    if args.command == "init-db":
        conn = db.connect(db_path)
        db.init_db(conn)
        conn.close()
        print(f"initialized {db_path}")
    elif args.command == "crawl-domain":
        engine = CrawlEngine(
            db_path=db_path,
            max_pages=args.max_pages,
            timeout=args.timeout,
            use_playwright=not args.no_playwright,
            dataset_role=args.dataset_role,
        )
        print(json.dumps(engine.crawl_domain(args.domain, args.industry), indent=2))
    elif args.command in {"crawl-seed", "crawl-seed-500"}:
        result = run_seed_batch(args, db_path)
        print(json.dumps(result, indent=2))
    elif args.command == "patterns":
        report_path = None if args.no_report else args.report
        print(json.dumps(compute_patterns(db_path, report_path), indent=2))
    elif args.command == "patterns-validate":
        report_path = None if args.no_report else args.report
        print(
            json.dumps(
                run_pattern_validation(
                    db_path=db_path,
                    source_dataset=args.source_dataset,
                    report_path=report_path,
                    hypothesis_only=args.hypothesis_only,
                ),
                indent=2,
            )
        )
    elif args.command == "patterns-explore":
        print(
            json.dumps(
                explore_patterns(
                    db_path=db_path,
                    source_dataset=args.source_dataset,
                    industry=args.industry,
                    website_type=args.website_type,
                    category=args.category,
                    min_confidence=args.min_confidence,
                    stability=args.stability,
                    frequency_class=args.frequency_class,
                    emergence=args.emergence,
                    validation_status=args.validation_status,
                    limit=args.limit,
                ),
                indent=2,
            )
        )
    elif args.command == "patterns-export":
        if args.out:
            path = write_patterns_export(
                db_path,
                args.out,
                source_dataset=args.source_dataset,
                output_format=args.format,
                limit=args.limit,
            )
            print(json.dumps({"status": "completed", "path": path}, indent=2))
        else:
            payload = export_patterns_payload(
                db_path,
                source_dataset=args.source_dataset,
                limit=args.limit,
            )
            if args.format == "jsonl":
                for row in payload["patterns"]:
                    print(json.dumps(row, sort_keys=True))
            else:
                print(json.dumps(payload, indent=2))
    elif args.command == "analyze-site":
        print(
            json.dumps(
                analyze_site(
                    db_path=db_path,
                    domain=args.domain,
                    industry=args.industry,
                    max_pages=args.max_pages,
                    timeout=args.timeout,
                    use_playwright=not args.no_playwright,
                    crawl=not args.no_crawl,
                    report_dir=args.report_dir,
                ),
                indent=2,
            )
        )
    elif args.command == "validate":
        print(json.dumps(validate_sample(db_path, args.sample_size, args.report), indent=2))
    elif args.command == "validate-observatory":
        print(
            json.dumps(
                run_observatory_validation(
                    db_path=db_path,
                    limit=args.limit,
                    report_path=args.report,
                    site_report_dir=args.site_report_dir,
                ),
                indent=2,
            )
        )
    elif args.command == "intelligence":
        print(
            json.dumps(
                run_skytree_intelligence(
                    db_path=db_path,
                    csv_path=args.csv,
                    report_path=args.report,
                    rdap=args.rdap,
                    search_counts=args.search_counts,
                    limit=args.limit,
                ),
                indent=2,
            )
        )
    elif args.command == "candidate-add":
        print(
            json.dumps(
                add_candidate(
                    db_path=db_path,
                    domain=args.domain,
                    industry=args.industry,
                    source_name=args.source_name,
                    source_type=args.source_type,
                    reason=args.reason,
                    geography=args.geography,
                    business_size=args.business_size,
                    website_type=args.website_type,
                    notes=args.notes,
                ),
                indent=2,
            )
        )
    elif args.command == "candidate-import":
        print(
            json.dumps(
                import_candidate_csv(
                    db_path=db_path,
                    csv_path=args.csv,
                    source_name=args.source_name,
                    source_type=args.source_type,
                    default_industry=args.default_industry,
                    dry_run=args.dry_run,
                ),
                indent=2,
            )
        )
    elif args.command == "evidence-import":
        print(
            json.dumps(
                import_evidence_csv(
                    db_path=db_path,
                    csv_path=args.csv,
                    default_source=args.source,
                    dry_run=args.dry_run,
                ),
                indent=2,
            )
        )
    elif args.command == "evidence-collect":
        print(
            json.dumps(
                collect_existing_candidate_evidence(
                    db_path=db_path,
                    limit=args.limit,
                ),
                indent=2,
            )
        )
    elif args.command == "admissions-evaluate":
        print(
            json.dumps(
                evaluate_admissions(
                    db_path=db_path,
                    limit=args.limit,
                ),
                indent=2,
            )
        )
    elif args.command == "admissions-decide":
        print(
            json.dumps(
                decide_admission(
                    db_path=db_path,
                    domain=args.domain,
                    decision=args.decision,
                    reviewer=args.reviewer,
                    reason=args.reason,
                    manual_approved=args.manual_approved,
                ),
                indent=2,
            )
        )
    elif args.command == "observatory-health":
        print(
            json.dumps(
                observatory_health(
                    db_path=db_path,
                    write_snapshot=args.snapshot,
                    report_path=None if args.no_report else args.report,
                ),
                indent=2,
            )
        )
    elif args.command == "observatory-migrate-candidates":
        print(
            json.dumps(
                migrate_existing_proxy_sites_to_candidates(db_path),
                indent=2,
            )
        )
    elif args.command == "firstvault-sync":
        if args.since and not re.match(r"^\d{4}-\d{2}-\d{2}$", args.since):
            raise SystemExit("--since must use YYYY-MM-DD")
        from .firstvault_exporter import run_firstvault_sync, sync_status

        if args.status:
            result = sync_status(db_path)
        else:
            result = run_firstvault_sync(
                db_path=db_path,
                sync_type=args.sync_type,
                since=args.since,
                dry_run=args.dry_run,
                force=args.force,
            )
        print(json.dumps(result, indent=2))
    elif args.command == "summary":
        result = summary_data(db_path)
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            print_summary(result)
    elif args.command == "serve":
        serve(db_path, args.port)


def load_seed(path: Path, limit: int, offset: int = 0, balanced: bool = False) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    if balanced:
        rows = round_robin_by_industry(rows)
    return rows[offset : offset + limit]


def round_robin_by_industry(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    grouped: dict[str, list[dict[str, str]]] = {}
    order: list[str] = []
    for row in rows:
        industry = row["industry"]
        if industry not in grouped:
            grouped[industry] = []
            order.append(industry)
        grouped[industry].append(row)
    result: list[dict[str, str]] = []
    while any(grouped.values()):
        for industry in order:
            if grouped[industry]:
                result.append(grouped[industry].pop(0))
    return result


def run_seed_batch(args: argparse.Namespace, db_path: Path) -> dict[str, object]:
    args.workers = max(1, int(args.workers))
    rows = load_seed(
        Path(args.seed),
        args.limit,
        args.offset,
        balanced=args.command == "crawl-seed-500",
    )
    if args.dry_run:
        planned = [
            {"offset": args.offset + index, "industry": row["industry"], "domain": row["domain"]}
            for index, row in enumerate(rows)
        ]
        return {
            "dry_run": True,
            "planned_count": len(planned),
            "max_pages": args.max_pages,
            "site_timeout": args.site_timeout,
            "batch_timeout": args.batch_timeout,
            "workers": args.workers,
            "planned": planned,
            "resume_offset": args.offset,
        }

    return run_parallel_seed_batch(args, db_path, rows)


def run_parallel_seed_batch(
    args: argparse.Namespace,
    db_path: Path,
    rows: list[dict[str, str]],
) -> dict[str, object]:
    batch_id = str(uuid.uuid4())
    results: list[dict[str, object]] = []
    started = time.monotonic()
    stopped_reason: str | None = None
    next_offset = args.offset
    pending = deque((args.offset + index, row) for index, row in enumerate(rows))
    active: dict[concurrent.futures.Future[dict[str, object]], dict[str, object]] = {}
    completed_offsets: set[int] = set()
    failure_counts: Counter[str] = Counter()
    durations: list[float] = []
    retry_count = 0
    success_count = 0
    failed_count = 0
    available_workers = deque(range(1, args.workers + 1))

    conn = db.connect(db_path)
    db.init_db(conn)
    db.start_crawl_batch(
        conn,
        batch_id,
        args.command,
        args.seed,
        args.offset,
        args.limit,
        args.workers,
        args.max_pages,
        args.timeout,
        args.site_timeout,
        args.batch_timeout,
        len(rows),
    )
    for index, row in enumerate(rows):
        db.upsert_crawl_batch_site(
            conn,
            batch_id,
            args.offset + index,
            row["domain"],
            row["industry"],
            "queued",
        )
    conn.close()

    if not args.quiet:
        print(
            f"parallel crawl batch={batch_id} sites={len(rows)} workers={args.workers} "
            f"offset={args.offset}",
            flush=True,
        )

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as executor:
            while pending or active:
                elapsed = time.monotonic() - started
                if args.batch_timeout and elapsed >= args.batch_timeout and stopped_reason is None:
                    stopped_reason = "batch_timeout"
                    pending.clear()
                    kill_active_processes("batch_timeout")

                while pending and len(active) < args.workers and stopped_reason is None:
                    current_offset, row = pending.popleft()
                    worker_id = available_workers.popleft()
                    if not args.quiet:
                        print(
                            f"dispatch worker={worker_id} offset={current_offset} "
                            f"{row['domain']} ({row['industry']})",
                            flush=True,
                        )
                    update_batch_site_running(
                        db_path,
                        batch_id,
                        current_offset,
                        row,
                        worker_id,
                    )
                    future = executor.submit(
                        run_site_with_retry,
                        row,
                        args,
                        db_path,
                        current_offset,
                        worker_id,
                        batch_id,
                    )
                    active[future] = {
                        "offset": current_offset,
                        "row": row,
                        "worker_id": worker_id,
                    }
                    metrics = build_live_metrics(
                        started,
                        len(rows),
                        len(results),
                        success_count,
                        failed_count,
                        retry_count,
                        durations,
                        failure_counts,
                        len(active),
                        next_offset,
                    )
                    persist_batch_metrics(db_path, batch_id, metrics)

                if not active:
                    break

                done, _ = concurrent.futures.wait(
                    active,
                    timeout=0.5,
                    return_when=concurrent.futures.FIRST_COMPLETED,
                )
                if not done:
                    continue

                for future in done:
                    meta = active.pop(future)
                    current_offset = int(meta["offset"])
                    available_workers.append(int(meta["worker_id"]))
                    row = meta["row"]  # type: ignore[assignment]
                    try:
                        result = future.result()
                    except Exception as exc:
                        result = failed_site_result(
                            row,  # type: ignore[arg-type]
                            current_offset,
                            int(meta["worker_id"]),
                            "scheduler_error",
                            str(exc),
                        )

                    results.append(result)
                    completed_offsets.add(current_offset)
                    next_offset = contiguous_resume_offset(args.offset, completed_offsets)
                    duration = float(result.get("elapsed_seconds", 0) or 0)
                    if duration:
                        durations.append(duration)
                    retry_count += int(result.get("retry_count", 0) or 0)
                    reason = primary_result_failure(result)
                    if result.get("status") == "completed":
                        success_count += 1
                    else:
                        failed_count += 1
                        if reason:
                            failure_counts[reason] += 1

                    persist_batch_site_result(db_path, batch_id, current_offset, result)
                    metrics = build_live_metrics(
                        started,
                        len(rows),
                        len(results),
                        success_count,
                        failed_count,
                        retry_count,
                        durations,
                        failure_counts,
                        len(active),
                        next_offset,
                    )
                    persist_batch_metrics(db_path, batch_id, metrics, stopped_reason)
                    write_checkpoint(args, next_offset, results, stopped_reason=None, batch_id=batch_id, metrics=metrics)
                    print_live_result(current_offset, result, metrics, args.quiet)

                    if len(results) % 10 == 0:
                        print(
                            f"progress: {len(results)}/{len(rows)} sites complete; "
                            f"next_offset={next_offset}; elapsed={int(time.monotonic() - started)}s",
                            flush=True,
                        )
    except KeyboardInterrupt:
        stopped_reason = "keyboard_interrupt"
        kill_active_processes("keyboard_interrupt")
        print(
            f"interrupted safely; resume with --offset {next_offset}",
            flush=True,
        )
    finally:
        mark_all_stale_running(db_path)
        if stopped_reason:
            mark_batch_running_sites_failed(db_path, batch_id, stopped_reason)
        final_metrics = build_live_metrics(
            started,
            len(rows),
            len(results),
            success_count,
            failed_count,
            retry_count,
            durations,
            failure_counts,
            0,
            next_offset,
        )
        persist_batch_metrics(db_path, batch_id, final_metrics, stopped_reason)
        finish_status = "completed" if stopped_reason is None else "stopped"
        conn = db.connect(db_path)
        db.init_db(conn)
        db.finish_crawl_batch(conn, batch_id, finish_status, stopped_reason)
        conn.close()
        write_checkpoint(args, next_offset, results, stopped_reason=stopped_reason, batch_id=batch_id, metrics=final_metrics)

    pattern_result = compute_patterns(db_path)
    return {
        "batch_id": batch_id,
        "crawl_results": results,
        "pattern_result": pattern_result,
        "stopped_reason": stopped_reason,
        "resume_offset": next_offset,
        "metrics": final_metrics,
        "progress": {
            "completed_in_batch": len(results),
            "successful": success_count,
            "failed": failed_count,
            "requested": len(rows),
            "workers": args.workers,
            "elapsed_seconds": round(time.monotonic() - started, 2),
        },
    }


def run_site_with_retry(
    row: dict[str, str],
    args: argparse.Namespace,
    db_path: Path,
    current_offset: int,
    worker_id: int,
    batch_id: str,
) -> dict[str, object]:
    started = time.monotonic()
    attempts: list[dict[str, object]] = []
    process_key = f"{batch_id}:{current_offset}:1"
    result = run_site_subprocess(row, args, db_path, process_key=process_key)
    attempts.append(site_attempt_summary(result))
    retry_count = 0
    if should_retry_site_result(result):
        retry_count = 1
        time.sleep(1.0)
        process_key = f"{batch_id}:{current_offset}:2"
        result = run_site_subprocess(row, args, db_path, process_key=process_key)
        attempts.append(site_attempt_summary(result))

    result["offset"] = current_offset
    result["worker_id"] = worker_id
    result["attempts"] = len(attempts)
    result["attempt_history"] = attempts
    result["retry_count"] = retry_count
    result["elapsed_seconds"] = round(time.monotonic() - started, 2)
    return result


def should_retry_site_result(result: dict[str, object]) -> bool:
    if result.get("status") == "completed":
        return False
    reason = primary_result_failure(result)
    if not reason:
        return False
    if reason in SITE_NEVER_RETRY_FAILURES:
        return False
    return reason in SITE_RETRYABLE_FAILURES


def primary_result_failure(result: dict[str, object]) -> str | None:
    counts = result.get("failure_counts")
    if isinstance(counts, dict) and counts:
        return sorted(
            ((str(key), int(value)) for key, value in counts.items()),
            key=lambda item: (-item[1], item[0]),
        )[0][0]
    errors = result.get("errors")
    if isinstance(errors, list) and errors:
        first = str(errors[0])
        parts = first.split(":")
        if len(parts) >= 2:
            return parts[1]
        return first[:80]
    return None


def site_attempt_summary(result: dict[str, object]) -> dict[str, object]:
    return {
        "status": result.get("status"),
        "run_id": result.get("run_id"),
        "pages_crawled": result.get("pages_crawled", 0),
        "rendered_pages": result.get("rendered_pages", 0),
        "primary_failure": primary_result_failure(result),
    }


def failed_site_result(
    row: dict[str, str],
    current_offset: int,
    worker_id: int,
    reason: str,
    detail: str,
) -> dict[str, object]:
    return {
        "domain": row["domain"],
        "industry": row["industry"],
        "status": "failed",
        "pages_crawled": 0,
        "rendered_pages": 0,
        "failure_counts": {reason: 1},
        "errors": [f"{reason}:{detail}"],
        "offset": current_offset,
        "worker_id": worker_id,
        "attempts": 1,
        "retry_count": 0,
        "elapsed_seconds": 0,
    }


def contiguous_resume_offset(start_offset: int, completed_offsets: set[int]) -> int:
    next_offset = start_offset
    while next_offset in completed_offsets:
        next_offset += 1
    return next_offset


def build_live_metrics(
    started: float,
    total_sites: int,
    completed_total: int,
    success_count: int,
    failed_count: int,
    retry_count: int,
    durations: list[float],
    failure_counts: Counter[str],
    active_workers: int,
    next_offset: int,
) -> dict[str, object]:
    elapsed = max(0.001, time.monotonic() - started)
    sites_per_minute = (completed_total / elapsed) * 60
    avg_crawl_time = sum(durations) / len(durations) if durations else 0.0
    remaining = max(0, total_sites - completed_total)
    eta_seconds = (remaining / sites_per_minute) * 60 if sites_per_minute > 0 else None
    success_rate = success_count / completed_total if completed_total else 0.0
    failure_rate_by_category = {
        reason: round(count / completed_total, 3) if completed_total else 0.0
        for reason, count in sorted(failure_counts.items())
    }
    return {
        "sites_per_minute": round(sites_per_minute, 3),
        "average_crawl_time": round(avg_crawl_time, 3),
        "success_rate": round(success_rate, 3),
        "failure_rate_by_category": failure_rate_by_category,
        "failure_counts": dict(sorted(failure_counts.items())),
        "estimated_completion_seconds": round(eta_seconds, 1) if eta_seconds is not None else None,
        "active_workers": active_workers,
        "queue_remaining": remaining,
        "completed": success_count,
        "failed": failed_count,
        "finished": completed_total,
        "retries": retry_count,
        "next_offset": next_offset,
    }


def update_batch_site_running(
    db_path: Path,
    batch_id: str,
    current_offset: int,
    row: dict[str, str],
    worker_id: int,
) -> None:
    conn = db.connect(db_path)
    db.init_db(conn)
    db.upsert_crawl_batch_site(
        conn,
        batch_id,
        current_offset,
        row["domain"],
        row["industry"],
        "running",
        worker_id=worker_id,
        mark_started=True,
    )
    conn.close()


def persist_batch_site_result(
    db_path: Path,
    batch_id: str,
    current_offset: int,
    result: dict[str, object],
) -> None:
    conn = db.connect(db_path)
    db.init_db(conn)
    db.upsert_crawl_batch_site(
        conn,
        batch_id,
        current_offset,
        str(result.get("domain", "")),
        str(result.get("industry", "")),
        str(result.get("status", "failed")),
        worker_id=int(result.get("worker_id", 0) or 0),
        attempts=int(result.get("attempts", 1) or 1),
        retry_count=int(result.get("retry_count", 0) or 0),
        run_id=str(result.get("run_id")) if result.get("run_id") else None,
        pages_crawled=int(result.get("pages_crawled", 0) or 0),
        rendered_pages=int(result.get("rendered_pages", 0) or 0),
        failure_reason=primary_result_failure(result),
        elapsed_seconds=float(result.get("elapsed_seconds", 0) or 0),
        result=result,
        mark_completed=True,
    )
    conn.close()


def persist_batch_metrics(
    db_path: Path,
    batch_id: str,
    metrics: dict[str, object],
    stopped_reason: str | None = None,
) -> None:
    conn = db.connect(db_path)
    db.init_db(conn)
    db.update_crawl_batch_metrics(
        conn,
        batch_id,
        active_workers=int(metrics["active_workers"]),
        queue_remaining=int(metrics["queue_remaining"]),
        completed_sites=int(metrics["completed"]),
        failed_sites=int(metrics["failed"]),
        retry_count=int(metrics["retries"]),
        throughput_sites_per_minute=float(metrics["sites_per_minute"]),
        avg_crawl_seconds=float(metrics["average_crawl_time"]),
        success_rate=float(metrics["success_rate"]),
        failure_rate=metrics.get("failure_rate_by_category", {}),  # type: ignore[arg-type]
        eta_seconds=metrics.get("estimated_completion_seconds"),  # type: ignore[arg-type]
        next_offset=int(metrics["next_offset"]),
        stopped_reason=stopped_reason,
    )
    conn.close()


def print_live_result(
    current_offset: int,
    result: dict[str, object],
    metrics: dict[str, object],
    quiet: bool,
) -> None:
    reason = primary_result_failure(result) or ""
    if quiet:
        return
    print(
        f"done offset={current_offset} worker={result.get('worker_id')} "
        f"{result.get('domain')} {result.get('status')} pages={result.get('pages_crawled', 0)} "
        f"retries={result.get('retry_count', 0)} failure={reason}",
        flush=True,
    )
    print(
        "metrics: "
        f"finished={metrics['finished']} completed={metrics['completed']} failed={metrics['failed']} "
        f"active={metrics['active_workers']} remaining={metrics['queue_remaining']} "
        f"sites/min={metrics['sites_per_minute']} avg={metrics['average_crawl_time']}s "
        f"success={metrics['success_rate']} eta={metrics['estimated_completion_seconds']}s "
        f"failures={metrics['failure_counts']}",
        flush=True,
    )


def kill_active_processes(reason: str) -> None:
    with ACTIVE_PROCESSES_LOCK:
        items = list(ACTIVE_PROCESSES.items())
        for key, process in items:
            KILLED_PROCESS_REASONS[key] = reason
            if process.poll() is None:
                try:
                    process.kill()
                except OSError:
                    pass


def mark_batch_running_sites_failed(db_path: Path, batch_id: str, reason: str) -> None:
    conn = db.connect(db_path)
    db.init_db(conn)
    conn.execute(
        """
        UPDATE crawl_batch_sites
        SET status = 'failed', failure_reason = ?, completed_at = ?,
            updated_at = ?
        WHERE batch_id = ? AND status = 'running'
        """,
        (reason, db.utc_now(), db.utc_now(), batch_id),
    )
    conn.commit()
    conn.close()

def run_site_subprocess(
    row: dict[str, str],
    args: argparse.Namespace,
    db_path: Path,
    process_key: str | None = None,
) -> dict[str, object]:
    run_script = Path(__file__).resolve().parents[2] / "run_skytree.py"
    command = [
        sys.executable,
        str(run_script),
        "--db",
        str(db_path),
        "crawl-domain",
        row["domain"],
        "--industry",
        row["industry"],
        "--max-pages",
        str(args.max_pages),
        "--timeout",
        str(args.timeout),
        "--dataset-role",
        "candidate",
    ]
    if args.no_playwright:
        command.append("--no-playwright")

    process = subprocess.Popen(
        command,
        cwd=str(run_script.parent),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    process_key = process_key or f"{row['domain']}:{time.monotonic()}"
    with ACTIVE_PROCESSES_LOCK:
        ACTIVE_PROCESSES[process_key] = process
    try:
        stdout, stderr = process.communicate(timeout=args.site_timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        stdout, stderr = process.communicate()
        mark_site_timed_out(db_path, row["domain"], row["industry"], "site_timeout")
        return {
            "domain": row["domain"],
            "industry": row["industry"],
            "status": "failed",
            "pages_crawled": 0,
            "rendered_pages": 0,
            "failure_counts": {"site_timeout": 1},
            "errors": [f"site_timeout:{args.site_timeout}s"],
            "stdout_tail": stdout[-1000:],
            "stderr_tail": stderr[-1000:],
        }
    except KeyboardInterrupt:
        process.kill()
        process.wait(timeout=5)
        mark_site_timed_out(db_path, row["domain"], row["industry"], "keyboard_interrupt")
        raise
    finally:
        with ACTIVE_PROCESSES_LOCK:
            ACTIVE_PROCESSES.pop(process_key, None)

    with ACTIVE_PROCESSES_LOCK:
        killed_reason = KILLED_PROCESS_REASONS.pop(process_key, None)
    if killed_reason:
        mark_site_timed_out(db_path, row["domain"], row["industry"], killed_reason)
        return {
            "domain": row["domain"],
            "industry": row["industry"],
            "status": "failed",
            "pages_crawled": 0,
            "rendered_pages": 0,
            "failure_counts": {killed_reason: 1},
            "errors": [killed_reason],
            "stdout_tail": stdout[-1000:],
            "stderr_tail": stderr[-1000:],
        }

    payload = parse_json_from_stdout(stdout)
    if payload is None:
        return {
            "domain": row["domain"],
            "industry": row["industry"],
            "status": "failed",
            "pages_crawled": 0,
            "rendered_pages": 0,
            "failure_counts": {"subprocess_output_error": 1},
            "errors": ["subprocess did not return JSON"],
            "stdout_tail": stdout[-1000:],
            "stderr_tail": stderr[-1000:],
        }
    if stderr.strip():
        payload["stderr_tail"] = stderr[-1000:]
    return payload


def parse_json_from_stdout(stdout: str) -> dict[str, object] | None:
    text = stdout.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    start = text.rfind("{")
    if start >= 0:
        try:
            return json.loads(text[start:])
        except json.JSONDecodeError:
            return None
    return None


def write_checkpoint(
    args: argparse.Namespace,
    next_offset: int,
    results: list[dict[str, object]],
    stopped_reason: str | None,
    batch_id: str | None = None,
    metrics: dict[str, object] | None = None,
) -> None:
    CHECKPOINT_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "seed": args.seed,
        "command": args.command,
        "next_offset": next_offset,
        "limit": args.limit,
        "max_pages": args.max_pages,
        "timeout": args.timeout,
        "site_timeout": args.site_timeout,
        "batch_timeout": args.batch_timeout,
        "workers": args.workers,
        "batch_id": batch_id,
        "completed_in_batch": len(results),
        "stopped_reason": stopped_reason,
        "metrics": metrics or {},
        "updated_at": db.utc_now(),
    }
    CHECKPOINT_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def mark_site_timed_out(db_path: Path, domain: str, industry: str, reason: str) -> None:
    conn = db.connect(db_path)
    db.init_db(conn)
    canonical = canonical_host(normalize_root_url(domain))
    row = conn.execute("SELECT site_id FROM sites WHERE domain = ?", (canonical,)).fetchone()
    if row:
        now = db.utc_now()
        conn.execute(
            """
            UPDATE extraction_runs
            SET status = 'failed', completed_at = ?, primary_failure_reason = ?,
                failure_category_counts_json = ?, error_count = error_count + 1,
                errors_json = ?
            WHERE site_id = ? AND status = 'running'
            """,
            (
                now,
                reason,
                json.dumps({reason: 1}),
                json.dumps([reason]),
                row["site_id"],
            ),
        )
        db.update_queue_status(conn, canonical, industry, "failed", last_error=reason)
    conn.commit()
    conn.close()


def mark_all_stale_running(db_path: Path) -> None:
    conn = db.connect(db_path)
    db.init_db(conn)
    rows = conn.execute(
        """
        SELECT run_id, site_id
        FROM extraction_runs
        WHERE status = 'running'
        """
    ).fetchall()
    for row in rows:
        conn.execute(
            """
            UPDATE extraction_runs
            SET status = 'failed', completed_at = ?, primary_failure_reason = 'interrupted',
                failure_category_counts_json = '{"interrupted": 1}',
                error_count = error_count + 1,
                errors_json = '["interrupted"]'
            WHERE run_id = ?
            """,
            (db.utc_now(), row["run_id"]),
        )
    conn.commit()
    conn.close()


def summary_data(db_path: Path) -> dict[str, object]:
    conn = db.connect(db_path)
    db.init_db(conn)
    site_count = conn.execute("SELECT COUNT(*) AS count FROM sites").fetchone()["count"]
    run_count = conn.execute("SELECT COUNT(*) AS count FROM extraction_runs").fetchone()["count"]
    completed = conn.execute(
        "SELECT COUNT(*) AS count FROM extraction_runs WHERE status = 'completed'"
    ).fetchone()["count"]
    failed = conn.execute(
        "SELECT COUNT(*) AS count FROM extraction_runs WHERE status = 'failed'"
    ).fetchone()["count"]
    observations = conn.execute("SELECT COUNT(*) AS count FROM observations").fetchone()["count"]
    evidence = conn.execute("SELECT COUNT(*) AS count FROM evidence").fetchone()["count"]
    patterns = conn.execute("SELECT COUNT(*) AS count FROM patterns").fetchone()["count"]
    queue = conn.execute("SELECT COUNT(*) AS count FROM crawl_queue").fetchone()["count"]
    queued = conn.execute(
        "SELECT COUNT(*) AS count FROM crawl_queue WHERE status = 'queued'"
    ).fetchone()["count"]
    failure_rows = conn.execute("SELECT COUNT(*) AS count FROM crawl_failures").fetchone()["count"]
    rendered_pages = conn.execute("SELECT COUNT(*) AS count FROM pages WHERE rendered = 1").fetchone()["count"]
    latest_success = conn.execute(
        """
        SELECT
          SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) AS completed,
          COUNT(*) AS total
        FROM extraction_runs
        WHERE started_at = (
          SELECT MAX(r2.started_at)
          FROM extraction_runs r2
          WHERE r2.site_id = extraction_runs.site_id
        )
        """
    ).fetchone()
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
    by_industry = [
        dict(row)
        for row in conn.execute(
            """
            SELECT s.industry, COUNT(DISTINCT s.site_id) AS sites,
                   COUNT(DISTINCT r.run_id) AS runs,
                   COUNT(o.observation_id) AS observations
            FROM sites s
            LEFT JOIN extraction_runs r ON r.site_id = s.site_id
            LEFT JOIN observations o ON o.site_id = s.site_id
            GROUP BY s.industry
            ORDER BY s.industry
            """
        ).fetchall()
    ]
    dataset_counts = [
        dict(row)
        for row in conn.execute(
            """
            SELECT dataset, status, eligible_for_mining, COUNT(*) AS count
            FROM site_dataset_memberships
            GROUP BY dataset, status, eligible_for_mining
            ORDER BY dataset, status
            """
        ).fetchall()
    ]
    audit_targets = conn.execute("SELECT COUNT(*) AS count FROM audit_targets").fetchone()["count"]
    conn.close()
    try:
        from .firstvault_exporter import sync_status

        firstvault_sync = sync_status(db_path)
    except Exception as exc:
        firstvault_sync = {
            "latest": None,
            "item_status": [],
            "recent_runs": [],
            "error": f"{type(exc).__name__}: {exc}",
        }
    return {
        "sites": site_count,
        "runs": run_count,
        "completed_runs": completed,
        "failed_runs": failed,
        "observations": observations,
        "evidence": evidence,
        "patterns": patterns,
        "crawl_queue": queue,
        "queued": queued,
        "crawl_failures": failure_rows,
        "rendered_pages": rendered_pages,
        "latest_success_rate": (
            round(latest_success["completed"] / latest_success["total"], 3)
            if latest_success and latest_success["total"]
            else 0
        ),
        "failure_categories": failure_categories,
        "by_industry": by_industry,
        "dataset_counts": dataset_counts,
        "audit_targets": audit_targets,
        "firstvault_sync": firstvault_sync,
    }


def print_summary(result: dict[str, object]) -> None:
    print(f"Sites: {result['sites']}")
    print(f"Runs: {result['runs']} ({result['completed_runs']} completed, {result['failed_runs']} failed)")
    print(f"Observations: {result['observations']}")
    print(f"Evidence records: {result['evidence']}")
    print(f"Patterns: {result['patterns']}")
    print(f"Queue rows: {result['crawl_queue']} ({result['queued']} queued)")
    print(f"Crawl failures: {result['crawl_failures']}")
    print(f"Rendered pages: {result['rendered_pages']}")
    print(f"Latest success rate: {result['latest_success_rate']}")
    print(f"Audit targets: {result['audit_targets']}")
    print("Dataset membership:")
    for row in result["dataset_counts"]:  # type: ignore[index]
        mining = "mining" if row["eligible_for_mining"] else "not mining"
        print(f"  {row['dataset']} / {row['status']} / {mining}: {row['count']}")
    firstvault_sync = result.get("firstvault_sync")
    if isinstance(firstvault_sync, dict):
        latest = firstvault_sync.get("latest")
        if isinstance(latest, dict):
            print(
                "FirstVault sync: "
                f"{latest['status']} "
                f"({latest['exported_count']} exported, "
                f"{latest['skipped_count']} skipped, "
                f"{latest['failed_count']} failed, "
                f"last {latest['completed_at']})"
            )
        elif firstvault_sync.get("error"):
            print(f"FirstVault sync: unavailable ({firstvault_sync['error']})")
        else:
            print("FirstVault sync: no runs yet")
    print("By industry:")
    for row in result["by_industry"]:  # type: ignore[index]
        print(f"  {row['industry']}: {row['sites']} sites, {row['observations']} observations")


if __name__ == "__main__":
    main()
