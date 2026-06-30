from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from seoskytree import db


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="migrate_observatory_audit_split",
        description="Mark legacy Skytree sites as unverified unless objective outcome evidence exists.",
    )
    parser.add_argument("--db", default=str(db.DEFAULT_DB_PATH))
    args = parser.parse_args()

    db_path = Path(args.db)
    conn = db.connect(db_path)
    try:
        db.init_db(conn)
        db.backfill_unverified_site_memberships(conn)
        outcome_supported = db.mark_outcome_supported_observatory_sites(conn)
        audit_runs = mark_existing_analysis_runs_as_audit(conn)
        site_counts = {
            row["dataset"]: row["count"]
            for row in conn.execute(
                """
                SELECT dataset, COUNT(*) AS count
                FROM site_dataset_memberships
                GROUP BY dataset
                ORDER BY dataset
                """
            ).fetchall()
        }
        print(json.dumps({
            "db": str(db_path),
            "outcome_supported_observatory_sites": outcome_supported,
            "analysis_runs_marked_audit_target": audit_runs,
            "site_membership_counts": site_counts,
        }, indent=2))
    finally:
        conn.close()


def mark_existing_analysis_runs_as_audit(conn) -> int:
    rows = conn.execute(
        """
        SELECT analysis_id, canonical_domain, industry, site_id, run_id
        FROM site_analyses
        WHERE run_id IS NOT NULL
        """
    ).fetchall()
    count = 0
    for row in rows:
        if row["site_id"]:
            db.register_audit_target(
                conn,
                row["canonical_domain"],
                row["industry"],
                row["analysis_id"],
                site_id=row["site_id"],
            )
        conn.execute(
            """
            UPDATE extraction_runs
            SET dataset_role = 'audit_target'
            WHERE run_id = ?
              AND dataset_role <> 'observatory'
            """,
            (row["run_id"],),
        )
        count += conn.total_changes
    conn.commit()
    return len(rows)


if __name__ == "__main__":
    main()
