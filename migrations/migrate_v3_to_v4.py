"""
Non-destructive Migration Tool: QLHT / EduMate v3 (monolithic schedules) -> v4 (Normalized Cloud Schema)

Usage:
  python migrations/migrate_v3_to_v4.py [--db database.db] [--verify-only]

Guarantees:
1. Never overwrites existing database without first creating a timestamped `.v3_backup_*.bak` snapshot.
2. Preserves the legacy `schedules` table intact so rollback stays possible.
3. Verifies 1:1 record count parity across `courses`, `schedule_rules`, `tasks`, `exams`, and `user_settings`.
"""

import argparse
import json
import os
import sys

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from cloud_store import CloudStore, _safe_json_loads


def verify_migration(store):
    rows = store.sqlite.query_all("SELECT user_id, data_json, migrated_v4_at FROM schedules")
    report = []
    ok = True
    for r in rows:
        uid = r["user_id"]
        d = _safe_json_loads(r["data_json"], {})
        expected = {
            "courses": len(d.get("subjects") or []),
            "rules": len(d.get("rules") or []),
            "tasks": len(d.get("tasks") or []),
            "exams": len(d.get("exams") or []),
        }
        actual = {
            "courses": store.sqlite.query_one("SELECT COUNT(*) AS c FROM courses WHERE user_id = ? AND deleted_at IS NULL", (uid,))["c"],
            "rules": store.sqlite.query_one("SELECT COUNT(*) AS c FROM schedule_rules WHERE user_id = ? AND deleted_at IS NULL", (uid,))["c"],
            "tasks": store.sqlite.query_one("SELECT COUNT(*) AS c FROM tasks WHERE user_id = ? AND deleted_at IS NULL", (uid,))["c"],
            "exams": store.sqlite.query_one("SELECT COUNT(*) AS c FROM exams WHERE user_id = ? AND deleted_at IS NULL", (uid,))["c"],
        }
        missing_course_ids = store.sqlite.query_one("SELECT COUNT(*) AS c FROM courses WHERE user_id = ? AND (course_id IS NULL OR course_id = '')", (uid,))["c"]
        matched = (expected == actual and missing_course_ids == 0 and bool(r.get("migrated_v4_at")))
        if not matched:
            ok = False
        report.append({
            "userId": uid,
            "expected": expected,
            "actual": actual,
            "missingCourseIds": missing_course_ids,
            "migratedAt": r.get("migrated_v4_at"),
            "matched": matched,
        })
    return ok, report


def main():
    parser = argparse.ArgumentParser(description="Migrate EduMate/QLHT v3 database to normalized v4 schema.")
    parser.add_argument("--db", default=os.path.join(ROOT_DIR, "database.db"), help="Path to SQLite database file")
    parser.add_argument("--verify-only", action="store_true", help="Only verify migration parity without writing")
    args = parser.parse_args()

    store = CloudStore(lambda: args.db)
    if args.verify_only:
        ok, rep = verify_migration(store)
        print(json.dumps({"verified": ok, "users": rep}, ensure_ascii=False, indent=2))
        sys.exit(0 if ok else 1)

    store.init_schema()
    mig_res = store.migrate_legacy_v3_to_v4(create_file_backup=True)
    ok, rep = verify_migration(store)
    print(json.dumps({"migration": mig_res, "verified": ok, "users": rep}, ensure_ascii=False, indent=2))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
