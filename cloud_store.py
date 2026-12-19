"""
EduMate 2.0 / QLHT — Unified Cloud Database & Real-time Conflict Resolution Store

Architecture:
- Single authoritative storage engine supporting:
  1. SQLite WAL (local/self-hosted persistent DB, zero external dependencies)
  2. Supabase PostgREST HTTPS Adapter (when SUPABASE_URL & SUPABASE_SERVICE_ROLE_KEY
     are set on server environment variables — never exposed to client JS).
- Normalized schema v4 with optimistic concurrency (`version`), per-field version
  vectors (`field_versions_json`) for disjoint 3-way auto-merge, same-field
  conflict detection, idempotency (`sync_ops`), user-isolated audit logs,
  versioned server backups, multi-device sessions, recovery codes, and due
  notification evaluation.
"""

import copy
import json
import os
import secrets
import shutil
import sqlite3
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
import hashlib

VN_TZ = timezone(timedelta(hours=7))

DEFAULT_SLOTS = [
    ("07:00", "08:30"),
    ("08:45", "10:15"),
    ("10:30", "12:00"),
    ("12:30", "14:00"),
    ("14:15", "15:45"),
    ("16:00", "17:30"),
    ("17:45", "19:15"),
    ("19:30", "21:00"),
]

DEFAULT_NOTIFICATION_PREFS = {
    "classEnabled": True,
    "classLeadMinutes": [15],
    "examEnabled": True,
    "examLeadMinutes": [1440, 120, 30],
    "deadlineEnabled": True,
    "deadlineLeadMinutes": [1440, 60],
    "scheduleChangeEnabled": True,
    "soundEnabled": True,
}


def utc_now_iso():
    return datetime.now(timezone.utc).isoformat()


def generate_id(nbytes=8):
    return secrets.token_hex(nbytes)


def hash_secret(secret_text, salt=None):
    """PBKDF2-HMAC-SHA256 with 100,000 iterations and random 16-byte hex salt."""
    if not salt:
        salt = secrets.token_hex(16)
    key = hashlib.pbkdf2_hmac(
        "sha256",
        str(secret_text).encode("utf-8"),
        bytes.fromhex(salt),
        100000,
    )
    return key.hex(), salt


def verify_secret(secret_text, stored_hash, salt):
    if not stored_hash or not salt:
        return False
    key, _ = hash_secret(secret_text, salt)
    return secrets.compare_digest(key, stored_hash)


def _safe_json_loads(raw, fallback):
    if raw is None:
        return fallback
    if isinstance(raw, (dict, list)):
        return raw
    try:
        val = json.loads(raw)
        return val if val is not None else fallback
    except Exception:
        return fallback


def _vn_weekday(dt):
    """Return ISO weekday 1 (Mon) .. 7 (Sun)."""
    return dt.isoweekday()


def _parse_hhmm(val):
    parts = str(val or "").split(":")
    if len(parts) != 2:
        return None
    try:
        return int(parts[0]), int(parts[1])
    except ValueError:
        return None


class SqliteDriver:
    """Thread-safe SQLite driver with WAL mode and foreign key constraints."""

    def __init__(self, db_path_getter):
        self._get_path = db_path_getter
        self._lock = threading.RLock()

    def connect(self):
        conn = sqlite3.connect(self._get_path(), timeout=20.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def execute_ddl(self, ddl_statements):
        with self._lock:
            conn = self.connect()
            try:
                conn.execute("PRAGMA journal_mode = WAL")
            except Exception:
                pass
            for stmt in ddl_statements:
                conn.execute(stmt)
            conn.commit()
            conn.close()

    def ensure_column(self, table, column, col_def):
        with self._lock:
            conn = self.connect()
            cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
            if column not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_def}")
                conn.commit()
            conn.close()

    def query_all(self, sql, params=()):
        with self._lock:
            conn = self.connect()
            try:
                rows = conn.execute(sql, params).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def query_one(self, sql, params=()):
        rows = self.query_all(sql, params)
        return rows[0] if rows else None

    def run(self, sql, params=()):
        with self._lock:
            conn = self.connect()
            try:
                cur = conn.execute(sql, params)
                conn.commit()
                return cur.rowcount
            finally:
                conn.close()


class SupabaseRestDriver:
    """
    Pure-stdlib HTTPS PostgREST driver for Supabase PostgreSQL.
    Secrets (SUPABASE_SERVICE_ROLE_KEY) never leave backend Python process.
    """

    def __init__(self, base_url, service_key):
        self.base_url = base_url.rstrip("/")
        self.service_key = service_key
        self._lock = threading.RLock()

    def request(self, method, table, query_params=None, payload=None, extra_headers=None):
        url = f"{self.base_url}/rest/v1/{table}"
        if query_params:
            qs = "&".join(f"{k}={urllib.parse.quote(str(v), safe='.,()*')}" for k, v in query_params.items())
            url = f"{url}?{qs}"
        headers = {
            "apikey": self.service_key,
            "Authorization": f"Bearer {self.service_key}",
            "Content-Type": "application/json",
            "Prefer": "return=representation",
        }
        if extra_headers:
            headers.update(extra_headers)
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=12) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else []
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", errors="ignore")
            raise RuntimeError(f"Supabase REST {method} {table} failed ({e.code}): {detail}")

    def select(self, table, filters=None, order=None, limit=None):
        params = {"select": "*"}
        if filters:
            for col, expr in filters.items():
                params[col] = expr
        if order:
            params["order"] = order
        if limit:
            params["limit"] = str(limit)
        return self.request("GET", table, query_params=params)

    def upsert(self, table, row_dict, on_conflict=None):
        params = {"on_conflict": on_conflict} if on_conflict else None
        return self.request(
            "POST",
            table,
            query_params=params,
            payload=row_dict,
            extra_headers={"Prefer": "resolution=merge-duplicates,return=representation"},
        )

    def insert(self, table, row_dict):
        return self.request("POST", table, payload=row_dict)

    def update(self, table, filters, patch_dict):
        return self.request("PATCH", table, query_params=filters, payload=patch_dict)

    def delete(self, table, filters):
        return self.request("DELETE", table, query_params=filters)


class CloudStore:
    """
    Unified persistence, auth, realtime delta & 3-way conflict merge engine.
    Supports both SQLite WAL (local/self-hosted) and Supabase PostgREST Cloud DB.
    """

    def __init__(self, db_path_getter):
        self._get_db_path = db_path_getter
        self.sqlite = SqliteDriver(db_path_getter)
        self._lock = threading.RLock()

    def is_supabase_enabled(self):
        return bool(os.environ.get("SUPABASE_URL") and os.environ.get("SUPABASE_SERVICE_ROLE_KEY"))

    def _sb(self):
        if not self.is_supabase_enabled():
            return None
        return SupabaseRestDriver(
            os.environ.get("SUPABASE_URL"),
            os.environ.get("SUPABASE_SERVICE_ROLE_KEY"),
        )

    def backend_mode(self):
        return "supabase-postgres-rest" if self.is_supabase_enabled() else "sqlite-wal-local"

    # ------------------------------------------------------------------
    # Schema initialization & non-destructive migration (v3 -> v4)
    # ------------------------------------------------------------------
    def init_schema(self):
        if self.is_supabase_enabled():
            # Supabase schema is managed via supabase_schema.sql in Supabase SQL Editor.
            return

        ddl = [
            """
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                username TEXT UNIQUE NOT NULL,
                email TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                salt TEXT NOT NULL,
                display_name TEXT NOT NULL,
                recovery_code_hash TEXT,
                recovery_code_salt TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                device_id TEXT DEFAULT '',
                device_name TEXT DEFAULT 'Trình duyệt Web',
                user_agent TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                last_seen_at TEXT,
                expires_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS password_resets (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                token_hash TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                used_at TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS courses (
                user_id TEXT NOT NULL,
                id TEXT NOT NULL,
                course_id TEXT NOT NULL,
                name TEXT NOT NULL,
                code TEXT NOT NULL DEFAULT '',
                color TEXT NOT NULL DEFAULT '#2563eb',
                lecturer TEXT NOT NULL DEFAULT '',
                from_date TEXT,
                to_date TEXT,
                version INTEGER NOT NULL DEFAULT 1,
                field_versions_json TEXT NOT NULL DEFAULT '{}',
                last_device_id TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                deleted_at TEXT,
                PRIMARY KEY (user_id, id),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS schedule_rules (
                user_id TEXT NOT NULL,
                id TEXT NOT NULL,
                course_id TEXT NOT NULL,
                wd INTEGER NOT NULL,
                slot INTEGER NOT NULL,
                room TEXT NOT NULL DEFAULT '',
                lecturer TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                from_date TEXT,
                to_date TEXT,
                skip_json TEXT NOT NULL DEFAULT '[]',
                moved_json TEXT NOT NULL DEFAULT '{}',
                src TEXT DEFAULT '',
                detached_color TEXT DEFAULT '',
                detached_course_json TEXT,
                version INTEGER NOT NULL DEFAULT 1,
                field_versions_json TEXT NOT NULL DEFAULT '{}',
                last_device_id TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                deleted_at TEXT,
                PRIMARY KEY (user_id, id),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS tasks (
                user_id TEXT NOT NULL,
                id TEXT NOT NULL,
                title TEXT NOT NULL,
                course_id TEXT NOT NULL DEFAULT '',
                deadline TEXT,
                priority TEXT NOT NULL DEFAULT 'medium',
                completed INTEGER NOT NULL DEFAULT 0,
                reminder_offsets_json TEXT NOT NULL DEFAULT '[1440,60]',
                notes TEXT NOT NULL DEFAULT '',
                version INTEGER NOT NULL DEFAULT 1,
                field_versions_json TEXT NOT NULL DEFAULT '{}',
                last_device_id TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                deleted_at TEXT,
                PRIMARY KEY (user_id, id),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS exams (
                user_id TEXT NOT NULL,
                id TEXT NOT NULL,
                subject_name TEXT NOT NULL,
                course_id TEXT NOT NULL DEFAULT '',
                exam_date TEXT NOT NULL,
                exam_time TEXT NOT NULL,
                duration_min INTEGER NOT NULL DEFAULT 90,
                room TEXT NOT NULL DEFAULT '',
                seat TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                reminder_offsets_json TEXT NOT NULL DEFAULT '[1440,120,30]',
                version INTEGER NOT NULL DEFAULT 1,
                field_versions_json TEXT NOT NULL DEFAULT '{}',
                last_device_id TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                deleted_at TEXT,
                PRIMARY KEY (user_id, id),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS user_settings (
                user_id TEXT PRIMARY KEY,
                settings_json TEXT NOT NULL DEFAULT '{}',
                version INTEGER NOT NULL DEFAULT 1,
                field_versions_json TEXT NOT NULL DEFAULT '{}',
                last_device_id TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS audit_logs (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                device_id TEXT DEFAULT '',
                device_name TEXT DEFAULT '',
                entity_type TEXT NOT NULL,
                entity_id TEXT NOT NULL,
                action TEXT NOT NULL,
                summary TEXT NOT NULL,
                before_json TEXT,
                after_json TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS user_backups (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                label TEXT NOT NULL,
                trigger_type TEXT NOT NULL DEFAULT 'manual',
                data_json TEXT NOT NULL,
                counts_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS sync_ops (
                user_id TEXT NOT NULL,
                op_id TEXT NOT NULL,
                entity_type TEXT NOT NULL,
                entity_id TEXT NOT NULL,
                result_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (user_id, op_id),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS push_subscriptions (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                device_id TEXT NOT NULL,
                endpoint TEXT NOT NULL,
                p256dh TEXT NOT NULL DEFAULT '',
                auth_secret TEXT NOT NULL DEFAULT '',
                user_agent TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS schedules (
                user_id TEXT PRIMARY KEY,
                data_json TEXT NOT NULL,
                version INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL,
                migrated_v4_at TEXT,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS fap_connections (
                user_id TEXT PRIMARY KEY,
                status TEXT NOT NULL DEFAULT 'disconnected',
                student_roll TEXT NOT NULL DEFAULT '',
                student_campus TEXT NOT NULL DEFAULT '',
                student_label TEXT NOT NULL DEFAULT '',
                auto_sync_enabled INTEGER NOT NULL DEFAULT 1,
                auto_sync_interval_min INTEGER NOT NULL DEFAULT 30,
                conflict_policy TEXT NOT NULL DEFAULT 'preserve_user_edits',
                last_sync_at TEXT,
                last_error TEXT DEFAULT '',
                last_stats_json TEXT NOT NULL DEFAULT '{}',
                updated_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS fap_sync_logs (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                trigger_type TEXT NOT NULL DEFAULT 'manual',
                status TEXT NOT NULL DEFAULT 'synced',
                summary TEXT NOT NULL DEFAULT '',
                stats_json TEXT NOT NULL DEFAULT '{}',
                error_message TEXT DEFAULT '',
                duration_ms INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            """,
        ]
        self.sqlite.execute_ddl(ddl)

        # Backfill missing columns on pre-existing v3 SQLite tables cleanly
        self.sqlite.ensure_column("users", "recovery_code_hash", "TEXT")
        self.sqlite.ensure_column("users", "recovery_code_salt", "TEXT")
        self.sqlite.ensure_column("users", "updated_at", "TEXT")
        self.sqlite.ensure_column("sessions", "device_id", "TEXT DEFAULT ''")
        self.sqlite.ensure_column("sessions", "device_name", "TEXT DEFAULT 'Trình duyệt Web'")
        self.sqlite.ensure_column("sessions", "user_agent", "TEXT DEFAULT ''")
        self.sqlite.ensure_column("sessions", "last_seen_at", "TEXT")
        self.sqlite.ensure_column("schedules", "migrated_v4_at", "TEXT")
        self.sqlite.ensure_column("schedule_rules", "time_mode", "TEXT DEFAULT ''")
        self.sqlite.ensure_column("schedule_rules", "start_time", "TEXT DEFAULT ''")
        self.sqlite.ensure_column("schedule_rules", "end_time", "TEXT DEFAULT ''")
        self.sqlite.ensure_column("schedule_rules", "source", "TEXT DEFAULT ''")
        self.sqlite.ensure_column("schedule_rules", "fap_key", "TEXT DEFAULT ''")
        self.sqlite.ensure_column("schedule_rules", "fap_attendance", "TEXT DEFAULT ''")
        self.sqlite.ensure_column("schedule_rules", "fap_meet_url", "TEXT DEFAULT ''")
        self.sqlite.ensure_column("courses", "source", "TEXT DEFAULT ''")
        self.sqlite.ensure_column("exams", "source", "TEXT DEFAULT ''")
        self.sqlite.ensure_column("exams", "fap_exam_key", "TEXT DEFAULT ''")

        # Auto-migrate any existing unmigrated v3 schedules safely
        self.migrate_legacy_v3_to_v4(create_file_backup=True)

    def migrate_legacy_v3_to_v4(self, create_file_backup=True):
        """
        Safely migrate existing v3 single-JSON `schedules` rows into normalized
        entity tables without ever deleting `schedules`.
        """
        if self.is_supabase_enabled():
            return {"migratedUsers": 0, "details": []}

        pending = self.sqlite.query_all(
            "SELECT user_id, data_json, version, updated_at FROM schedules WHERE migrated_v4_at IS NULL"
        )
        if not pending:
            return {"migratedUsers": 0, "details": []}

        db_path = self._get_db_path()
        backup_file = None
        if create_file_backup and os.path.exists(db_path) and os.path.getsize(db_path) > 0:
            ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            backup_file = f"{db_path}.v3_backup_{ts}.bak"
            if not any(f.startswith(os.path.basename(db_path) + ".v3_backup_") for f in os.listdir(os.path.dirname(db_path) or ".")):
                shutil.copy2(db_path, backup_file)

        details = []
        now_str = utc_now_iso()
        for row in pending:
            uid = row["user_id"]
            data = _safe_json_loads(row["data_json"], {})
            subjects = data.get("subjects") if isinstance(data.get("subjects"), list) else []
            rules = data.get("rules") if isinstance(data.get("rules"), list) else []
            tasks = data.get("tasks") if isinstance(data.get("tasks"), list) else []
            exams = data.get("exams") if isinstance(data.get("exams"), list) else []
            settings = data.get("settings") if isinstance(data.get("settings"), dict) else {}

            # Create an immutable pre-migration backup row before populating normalized tables
            counts = {
                "courses": len(subjects),
                "rules": len(rules),
                "tasks": len(tasks),
                "exams": len(exams),
            }
            self.sqlite.run(
                """
                INSERT OR IGNORE INTO user_backups (id, user_id, label, trigger_type, data_json, counts_json, created_at)
                VALUES (?, ?, ?, 'migration', ?, ?, ?)
                """,
                (
                    f"mig_{uid}_{generate_id(4)}",
                    uid,
                    "Sao lưu tự động trước Migration v3 -> v4",
                    row["data_json"],
                    json.dumps(counts, ensure_ascii=False),
                    row.get("updated_at") or now_str,
                ),
            )

            self._seed_normalized_from_snapshot(uid, data, now_str, mark_origin="migration")
            self.sqlite.run(
                "UPDATE schedules SET migrated_v4_at = ? WHERE user_id = ?",
                (now_str, uid),
            )

            # Verify migrated counts match 1:1
            c_cnt = self.sqlite.query_one("SELECT COUNT(*) AS c FROM courses WHERE user_id = ? AND deleted_at IS NULL", (uid,))["c"]
            r_cnt = self.sqlite.query_one("SELECT COUNT(*) AS c FROM schedule_rules WHERE user_id = ? AND deleted_at IS NULL", (uid,))["c"]
            t_cnt = self.sqlite.query_one("SELECT COUNT(*) AS c FROM tasks WHERE user_id = ? AND deleted_at IS NULL", (uid,))["c"]
            e_cnt = self.sqlite.query_one("SELECT COUNT(*) AS c FROM exams WHERE user_id = ? AND deleted_at IS NULL", (uid,))["c"]
            summary = f"Migration v3->v4: {c_cnt} môn, {r_cnt} lịch, {t_cnt} bài tập, {e_cnt} kỳ thi"
            self._write_audit_log(uid, "migration", "Cloud Migrator", "system", uid, "migration", summary, None, counts)
            details.append({"userId": uid, "sourceCounts": counts, "migratedCounts": {"courses": c_cnt, "rules": r_cnt, "tasks": t_cnt, "exams": e_cnt}})

        return {"migratedUsers": len(pending), "backupFile": backup_file, "details": details}

    # ------------------------------------------------------------------
    # Low-level record serializers & normalized seeders
    # ------------------------------------------------------------------
    @staticmethod
    def _course_from_row(row):
        return {
            "id": row["id"],
            "courseId": row.get("course_id") or row["id"],
            "name": row.get("name", ""),
            "code": row.get("code", ""),
            "color": row.get("color", "#2563eb"),
            "lecturer": row.get("lecturer", ""),
            "from": row.get("from_date"),
            "to": row.get("to_date"),
            "_v": int(row.get("version") or 1),
            "_fv": _safe_json_loads(row.get("field_versions_json"), {}),
            "lastDeviceId": row.get("last_device_id", ""),
            "createdAt": row.get("created_at"),
            "updatedAt": row.get("updated_at"),
            "deletedAt": row.get("deleted_at"),
        }

    @staticmethod
    def _rule_from_row(row):
        detached_raw = _safe_json_loads(row.get("detached_course_json"), None)
        out = {
            "id": row["id"],
            "sid": row["course_id"],
            "courseId": row["course_id"],
            "wd": int(row["wd"]),
            "slot": int(row["slot"]),
            "room": row.get("room", ""),
            "lecturer": row.get("lecturer", ""),
            "notes": row.get("notes", ""),
            "from": row.get("from_date"),
            "to": row.get("to_date"),
            "skip": _safe_json_loads(row.get("skip_json"), []),
            "moved": _safe_json_loads(row.get("moved_json"), {}),
            "src": row.get("src") or "",
            "_v": int(row.get("version") or 1),
            "_fv": _safe_json_loads(row.get("field_versions_json"), {}),
            "lastDeviceId": row.get("last_device_id", ""),
            "createdAt": row.get("created_at"),
            "updatedAt": row.get("updated_at"),
            "deletedAt": row.get("deleted_at"),
        }
        if row.get("detached_color"):
            out["detachedColor"] = row["detached_color"]
        if detached_raw:
            out["detachedCourse"] = detached_raw
        if row.get("time_mode") == "custom" or (row.get("start_time") and row.get("end_time")):
            out["timeMode"] = "custom"
            if row.get("start_time"):
                out["startTime"] = row["start_time"]
            if row.get("end_time"):
                out["endTime"] = row["end_time"]
        if row.get("source"):
            out["source"] = row["source"]
        if row.get("fap_key"):
            out["fapKey"] = row["fap_key"]
        if row.get("fap_attendance"):
            out["fapAttendance"] = row["fap_attendance"]
        if row.get("fap_meet_url"):
            out["fapMeetUrl"] = row["fap_meet_url"]
        return out

    @staticmethod
    def _task_from_row(row):
        return {
            "id": row["id"],
            "title": row.get("title", ""),
            "sid": row.get("course_id", ""),
            "courseId": row.get("course_id", ""),
            "deadline": row.get("deadline"),
            "priority": row.get("priority", "medium"),
            "completed": bool(row.get("completed", False)),
            "reminderOffsets": _safe_json_loads(row.get("reminder_offsets_json"), [1440, 60]),
            "notes": row.get("notes", ""),
            "_v": int(row.get("version") or 1),
            "_fv": _safe_json_loads(row.get("field_versions_json"), {}),
            "lastDeviceId": row.get("last_device_id", ""),
            "createdAt": row.get("created_at"),
            "updatedAt": row.get("updated_at"),
            "deletedAt": row.get("deleted_at"),
        }

    @staticmethod
    def _exam_from_row(row):
        return {
            "id": row["id"],
            "subjectName": row.get("subject_name", ""),
            "sid": row.get("course_id", ""),
            "courseId": row.get("course_id", ""),
            "date": row.get("exam_date", ""),
            "time": row.get("exam_time", ""),
            "durationMin": int(row.get("duration_min") or 90),
            "room": row.get("room", ""),
            "seat": row.get("seat", ""),
            "notes": row.get("notes", ""),
            "reminderOffsets": _safe_json_loads(row.get("reminder_offsets_json"), [1440, 120, 30]),
            "_v": int(row.get("version") or 1),
            "_fv": _safe_json_loads(row.get("field_versions_json"), {}),
            "lastDeviceId": row.get("last_device_id", ""),
            "createdAt": row.get("created_at"),
            "updatedAt": row.get("updated_at"),
            "deletedAt": row.get("deleted_at"),
        }

    # ------------------------------------------------------------------
    # Authentication & Session Management
    # ------------------------------------------------------------------
    def get_user_by_login(self, login_id):
        lid = str(login_id or "").strip().lower()
        if not lid:
            return None
        sb = self._sb()
        if sb:
            rows = sb.select("users", {"or": f"(username.eq.{lid},email.eq.{lid})"}, limit=1)
            return rows[0] if rows else None
        return self.sqlite.query_one(
            "SELECT * FROM users WHERE username = ? OR email = ?",
            (lid, lid),
        )

    def get_user_by_id(self, user_id):
        sb = self._sb()
        if sb:
            rows = sb.select("users", {"id": f"eq.{user_id}"}, limit=1)
            return rows[0] if rows else None
        return self.sqlite.query_one("SELECT * FROM users WHERE id = ?", (user_id,))

    def create_user(self, username, email, password, display_name, device_id="", device_name="", user_agent=""):
        username = username.strip().lower()
        email = email.strip().lower()
        display_name = (display_name or username).strip()
        if self.get_user_by_login(username) or self.get_user_by_login(email):
            return None, "Tên đăng nhập hoặc email đã tồn tại."

        user_id = generate_id(8)
        pwd_hash, salt = hash_secret(password)
        raw_recovery = f"QLHT-{secrets.token_hex(2).upper()}-{secrets.token_hex(2).upper()}-{secrets.token_hex(2).upper()}"
        rec_hash, rec_salt = hash_secret(raw_recovery)
        now_str = utc_now_iso()

        user_row = {
            "id": user_id,
            "username": username,
            "email": email,
            "password_hash": pwd_hash,
            "salt": salt,
            "display_name": display_name,
            "recovery_code_hash": rec_hash,
            "recovery_code_salt": rec_salt,
            "created_at": now_str,
            "updated_at": now_str,
        }
        sb = self._sb()
        if sb:
            sb.insert("users", user_row)
        else:
            self.sqlite.run(
                """
                INSERT INTO users (id, username, email, password_hash, salt, display_name,
                                   recovery_code_hash, recovery_code_salt, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (user_id, username, email, pwd_hash, salt, display_name, rec_hash, rec_salt, now_str, now_str),
            )

        token = self.create_session(user_id, device_id, device_name, user_agent)
        user_obj = {
            "id": user_id,
            "username": username,
            "email": email,
            "displayName": display_name,
            "createdAt": now_str,
        }
        return {"token": token, "user": user_obj, "recoveryCode": raw_recovery}, None

    def create_session(self, user_id, device_id="", device_name="", user_agent=""):
        token = generate_id(32)
        now_str = utc_now_iso()
        expires_at = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
        dev_name = (device_name or "Trình duyệt Web")[:80]
        ua = (user_agent or "")[:200]
        sb = self._sb()
        row = {
            "token": token,
            "user_id": user_id,
            "device_id": device_id or "",
            "device_name": dev_name,
            "user_agent": ua,
            "created_at": now_str,
            "last_seen_at": now_str,
            "expires_at": expires_at,
        }
        if sb:
            sb.insert("sessions", row)
        else:
            self.sqlite.run(
                """
                INSERT INTO sessions (token, user_id, device_id, device_name, user_agent, created_at, last_seen_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (token, user_id, row["device_id"], dev_name, ua, now_str, now_str, expires_at),
            )
        return token

    def get_authenticated_user(self, headers, touch_session=True):
        auth_header = headers.get("Authorization", "")
        token = ""
        if auth_header.startswith("Bearer "):
            token = auth_header[7:].strip()
        if not token:
            return None
        now_str = utc_now_iso()
        sb = self._sb()
        if sb:
            srows = sb.select("sessions", {"token": f"eq.{token}", "expires_at": f"gt.{now_str}"}, limit=1)
            if not srows:
                return None
            sess = srows[0]
            user = self.get_user_by_id(sess["user_id"])
            if not user:
                return None
            if touch_session:
                try:
                    sb.update("sessions", {"token": f"eq.{token}"}, {"last_seen_at": now_str})
                except Exception:
                    pass
            return {
                "id": user["id"],
                "username": user["username"],
                "email": user["email"],
                "displayName": user["display_name"],
                "createdAt": user["created_at"],
                "hasRecoveryCode": bool(user.get("recovery_code_hash")),
                "sessionId": hashlib.sha256(token.encode()).hexdigest()[:12],
            }

        row = self.sqlite.query_one(
            """
            SELECT u.id, u.username, u.email, u.display_name, u.created_at, u.recovery_code_hash, s.last_seen_at
            FROM sessions s
            JOIN users u ON s.user_id = u.id
            WHERE s.token = ? AND s.expires_at > ?
            """,
            (token, now_str),
        )
        if not row:
            return None
        if touch_session:
            self.sqlite.run("UPDATE sessions SET last_seen_at = ? WHERE token = ?", (now_str, token))
        return {
            "id": row["id"],
            "username": row["username"],
            "email": row["email"],
            "displayName": row["display_name"],
            "createdAt": row["created_at"],
            "hasRecoveryCode": bool(row.get("recovery_code_hash")),
            "sessionId": hashlib.sha256(token.encode()).hexdigest()[:12],
        }

    def delete_session_token(self, token):
        if not token:
            return
        sb = self._sb()
        if sb:
            sb.delete("sessions", {"token": f"eq.{token}"})
        else:
            self.sqlite.run("DELETE FROM sessions WHERE token = ?", (token,))

    def list_user_sessions(self, user_id, current_token=""):
        now_str = utc_now_iso()
        cur_prefix = hashlib.sha256(current_token.encode()).hexdigest()[:12] if current_token else ""
        sb = self._sb()
        if sb:
            rows = sb.select("sessions", {"user_id": f"eq.{user_id}", "expires_at": f"gt.{now_str}"}, order="last_seen_at.desc")
        else:
            rows = self.sqlite.query_all(
                "SELECT token, device_id, device_name, user_agent, created_at, last_seen_at, expires_at FROM sessions WHERE user_id = ? AND expires_at > ? ORDER BY COALESCE(last_seen_at, created_at) DESC",
                (user_id, now_str),
            )
        out = []
        for r in rows:
            sid = hashlib.sha256(r["token"].encode()).hexdigest()[:12]
            out.append({
                "sessionId": sid,
                "deviceId": r.get("device_id") or "",
                "deviceName": r.get("device_name") or "Thiết bị",
                "userAgent": r.get("user_agent") or "",
                "createdAt": r["created_at"],
                "lastSeenAt": r.get("last_seen_at") or r["created_at"],
                "expiresAt": r["expires_at"],
                "isCurrent": bool(cur_prefix and sid == cur_prefix),
            })
        return out

    def revoke_user_session(self, user_id, session_id_prefix):
        now_str = utc_now_iso()
        sb = self._sb()
        if sb:
            rows = sb.select("sessions", {"user_id": f"eq.{user_id}", "expires_at": f"gt.{now_str}"})
        else:
            rows = self.sqlite.query_all("SELECT token FROM sessions WHERE user_id = ?", (user_id,))
        revoked = 0
        for r in rows:
            sid = hashlib.sha256(r["token"].encode()).hexdigest()[:12]
            if sid == session_id_prefix:
                self.delete_session_token(r["token"])
                revoked += 1
        return revoked > 0

    def update_password(self, user_id, new_password):
        new_hash, new_salt = hash_secret(new_password)
        now_str = utc_now_iso()
        sb = self._sb()
        if sb:
            sb.update("users", {"id": f"eq.{user_id}"}, {"password_hash": new_hash, "salt": new_salt, "updated_at": now_str})
        else:
            self.sqlite.run(
                "UPDATE users SET password_hash = ?, salt = ?, updated_at = ? WHERE id = ?",
                (new_hash, new_salt, now_str, user_id),
            )

    def regenerate_recovery_code(self, user_id):
        raw_recovery = f"QLHT-{secrets.token_hex(2).upper()}-{secrets.token_hex(2).upper()}-{secrets.token_hex(2).upper()}"
        rec_hash, rec_salt = hash_secret(raw_recovery)
        now_str = utc_now_iso()
        sb = self._sb()
        if sb:
            sb.update("users", {"id": f"eq.{user_id}"}, {"recovery_code_hash": rec_hash, "recovery_code_salt": rec_salt, "updated_at": now_str})
        else:
            self.sqlite.run(
                "UPDATE users SET recovery_code_hash = ?, recovery_code_salt = ?, updated_at = ? WHERE id = ?",
                (rec_hash, rec_salt, now_str, user_id),
            )
        self._write_audit_log(user_id, "", "Security", "auth", user_id, "update", "Tạo lại mã khôi phục mật khẩu", None, None)
        return raw_recovery

    def reset_password_with_recovery(self, login_id, recovery_code, new_password):
        user = self.get_user_by_login(login_id)
        if not user or not user.get("recovery_code_hash"):
            return False, "Tài khoản không tồn tại hoặc chưa thiết lập Mã khôi phục."
        norm_code = str(recovery_code or "").strip().upper()
        if not verify_secret(norm_code, user["recovery_code_hash"], user["recovery_code_salt"]):
            return False, "Mã khôi phục bảo mật không chính xác."
        self.update_password(user["id"], new_password)
        # Revoke all active sessions on password reset for account security
        sb = self._sb()
        if sb:
            sb.delete("sessions", {"user_id": f"eq.{user['id']}"})
        else:
            self.sqlite.run("DELETE FROM sessions WHERE user_id = ?", (user["id"],))
        self._write_audit_log(user["id"], "", "Recovery Flow", "auth", user["id"], "update", "Khôi phục mật khẩu & thu hồi phiên cũ", None, None)
        return True, None

    # ------------------------------------------------------------------
    # Entity Bootstrap & Legacy Compatibility Snapshot
    # ------------------------------------------------------------------
    def _seed_normalized_from_snapshot(self, user_id, data_obj, now_str, mark_origin="sync"):
        subjects = data_obj.get("subjects") if isinstance(data_obj.get("subjects"), list) else []
        rules = data_obj.get("rules") if isinstance(data_obj.get("rules"), list) else []
        tasks = data_obj.get("tasks") if isinstance(data_obj.get("tasks"), list) else []
        exams = data_obj.get("exams") if isinstance(data_obj.get("exams"), list) else []
        settings = data_obj.get("settings") if isinstance(data_obj.get("settings"), dict) else {}

        for s in subjects:
            if not isinstance(s, dict):
                continue
            sid = str(s.get("courseId") or s.get("id") or generate_id(4))
            fv = s.get("_fv") if isinstance(s.get("_fv"), dict) else {"name": 1, "code": 1, "color": 1, "lecturer": 1, "from": 1, "to": 1}
            ver = int(s.get("_v") or 1)
            row = {
                "user_id": user_id,
                "id": sid,
                "course_id": sid,
                "name": s.get("name", "Môn học"),
                "code": s.get("code", ""),
                "color": s.get("color", "#2563eb"),
                "lecturer": s.get("lecturer", ""),
                "from_date": s.get("from"),
                "to_date": s.get("to"),
                "version": ver,
                "field_versions_json": json.dumps(fv, ensure_ascii=False),
                "last_device_id": mark_origin,
                "created_at": s.get("createdAt") or now_str,
                "updated_at": now_str,
                "deleted_at": None,
            }
            self._upsert_entity_row("courses", row)

        for r in rules:
            if not isinstance(r, dict):
                continue
            rid = str(r.get("id") or generate_id(4))
            cid = str(r.get("courseId") or r.get("sid") or "")
            fv = r.get("_fv") if isinstance(r.get("_fv"), dict) else {"slot": 1, "wd": 1, "room": 1, "lecturer": 1, "notes": 1, "from": 1, "to": 1, "skip": 1, "moved": 1}
            ver = int(r.get("_v") or 1)
            row = {
                "user_id": user_id,
                "id": rid,
                "course_id": cid,
                "wd": int(r.get("wd") or 1),
                "slot": int(r.get("slot") or 1),
                "room": r.get("room", ""),
                "lecturer": r.get("lecturer", ""),
                "notes": r.get("notes", ""),
                "from_date": r.get("from"),
                "to_date": r.get("to"),
                "skip_json": json.dumps(r.get("skip") or [], ensure_ascii=False),
                "moved_json": json.dumps(r.get("moved") or {}, ensure_ascii=False),
                "src": r.get("src", ""),
                "detached_color": r.get("detachedColor", ""),
                "detached_course_json": json.dumps(r["detachedCourse"], ensure_ascii=False) if r.get("detachedCourse") else None,
                "time_mode": "custom" if r.get("timeMode") == "custom" else "",
                "start_time": str(r.get("startTime") or "") if r.get("timeMode") == "custom" else "",
                "end_time": str(r.get("endTime") or "") if r.get("timeMode") == "custom" else "",
                "source": str(r.get("source") or "")[:24],
                "fap_key": str(r.get("fapKey") or "")[:120],
                "fap_attendance": str(r.get("fapAttendance") or "")[:24],
                "fap_meet_url": str(r.get("fapMeetUrl") or "")[:200],
                "version": ver,
                "field_versions_json": json.dumps(fv, ensure_ascii=False),
                "last_device_id": mark_origin,
                "created_at": r.get("createdAt") or now_str,
                "updated_at": now_str,
                "deleted_at": None,
            }
            self._upsert_entity_row("schedule_rules", row)

        for t in tasks:
            if not isinstance(t, dict):
                continue
            tid = str(t.get("id") or generate_id(4))
            fv = t.get("_fv") if isinstance(t.get("_fv"), dict) else {"title": 1, "deadline": 1, "priority": 1, "completed": 1, "courseId": 1}
            row = {
                "user_id": user_id,
                "id": tid,
                "title": t.get("title", "Bài tập"),
                "course_id": t.get("courseId") or t.get("sid") or "",
                "deadline": t.get("deadline"),
                "priority": t.get("priority", "medium"),
                "completed": bool(t.get("completed", False)) if self.is_supabase_enabled() else (1 if t.get("completed") else 0),
                "reminder_offsets_json": json.dumps(t.get("reminderOffsets") or [1440, 60], ensure_ascii=False),
                "notes": t.get("notes", ""),
                "version": int(t.get("_v") or 1),
                "field_versions_json": json.dumps(fv, ensure_ascii=False),
                "last_device_id": mark_origin,
                "created_at": t.get("createdAt") or now_str,
                "updated_at": now_str,
                "deleted_at": None,
            }
            self._upsert_entity_row("tasks", row)

        for ex in exams:
            if not isinstance(ex, dict):
                continue
            exid = str(ex.get("id") or generate_id(4))
            fv = ex.get("_fv") if isinstance(ex.get("_fv"), dict) else {"subjectName": 1, "date": 1, "time": 1, "room": 1, "seat": 1}
            row = {
                "user_id": user_id,
                "id": exid,
                "subject_name": ex.get("subjectName", "Kỳ thi"),
                "course_id": ex.get("courseId") or ex.get("sid") or "",
                "exam_date": ex.get("date", ""),
                "exam_time": ex.get("time", ""),
                "duration_min": int(ex.get("durationMin") or 90),
                "room": ex.get("room", ""),
                "seat": ex.get("seat", ""),
                "notes": ex.get("notes", ""),
                "reminder_offsets_json": json.dumps(ex.get("reminderOffsets") or [1440, 120, 30], ensure_ascii=False),
                "version": int(ex.get("_v") or 1),
                "field_versions_json": json.dumps(fv, ensure_ascii=False),
                "last_device_id": mark_origin,
                "created_at": ex.get("createdAt") or now_str,
                "updated_at": now_str,
                "deleted_at": None,
            }
            self._upsert_entity_row("exams", row)

        if settings:
            self._upsert_settings_row(user_id, settings, version=1, field_versions={k: 1 for k in settings}, device_id=mark_origin, now_str=now_str)

    def _upsert_entity_row(self, table, row):
        sb = self._sb()
        if sb:
            sb.upsert(table, row, on_conflict="user_id,id")
            return
        cols = list(row.keys())
        placeholders = ", ".join(["?"] * len(cols))
        updates = ", ".join(f"{c} = excluded.{c}" for c in cols if c not in ("user_id", "id"))
        sql = f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({placeholders}) ON CONFLICT(user_id, id) DO UPDATE SET {updates}"
        self.sqlite.run(sql, tuple(row[c] for c in cols))

    def _upsert_settings_row(self, user_id, settings_dict, version, field_versions, device_id, now_str):
        sb = self._sb()
        row = {
            "user_id": user_id,
            "settings_json": json.dumps(settings_dict, ensure_ascii=False),
            "version": version,
            "field_versions_json": json.dumps(field_versions, ensure_ascii=False),
            "last_device_id": device_id or "",
            "created_at": now_str,
            "updated_at": now_str,
        }
        if sb:
            sb.upsert("user_settings", row, on_conflict="user_id")
            return
        self.sqlite.run(
            """
            INSERT INTO user_settings (user_id, settings_json, version, field_versions_json, last_device_id, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                settings_json = excluded.settings_json,
                version = excluded.version,
                field_versions_json = excluded.field_versions_json,
                last_device_id = excluded.last_device_id,
                updated_at = excluded.updated_at
            """,
            (user_id, row["settings_json"], version, row["field_versions_json"], row["last_device_id"], now_str, now_str),
        )

    def _select_user_rows(self, table, user_id, include_deleted=False):
        sb = self._sb()
        if sb:
            filters = {"user_id": f"eq.{user_id}"}
            if not include_deleted:
                filters["deleted_at"] = "is.null"
            return sb.select(table, filters)
        if include_deleted:
            return self.sqlite.query_all(f"SELECT * FROM {table} WHERE user_id = ?", (user_id,))
        return self.sqlite.query_all(f"SELECT * FROM {table} WHERE user_id = ? AND deleted_at IS NULL", (user_id,))

    def get_bootstrap_data(self, user_id, include_deleted=False):
        """Return normalized snapshot (and whether user has any saved state at all)."""
        sb = self._sb()
        if sb:
            set_rows = sb.select("user_settings", {"user_id": f"eq.{user_id}"}, limit=1)
            sched_rows = sb.select("schedules", {"user_id": f"eq.{user_id}"}, limit=1)
        else:
            set_rows = self.sqlite.query_all("SELECT * FROM user_settings WHERE user_id = ?", (user_id,))
            sched_rows = self.sqlite.query_all("SELECT version, updated_at FROM schedules WHERE user_id = ?", (user_id,))

        c_rows = self._select_user_rows("courses", user_id, include_deleted=include_deleted)
        r_rows = self._select_user_rows("schedule_rules", user_id, include_deleted=include_deleted)
        t_rows = self._select_user_rows("tasks", user_id, include_deleted=include_deleted)
        e_rows = self._select_user_rows("exams", user_id, include_deleted=include_deleted)

        has_any = bool(c_rows or r_rows or t_rows or e_rows or set_rows or sched_rows)
        if not has_any:
            return {"hasData": False, "data": None, "version": 0, "updatedAt": None}

        set_row = set_rows[0] if set_rows else None
        settings = _safe_json_loads(set_row["settings_json"], {}) if set_row else {}
        if set_row:
            settings["_v"] = int(set_row.get("version") or 1)
            settings["_fv"] = _safe_json_loads(set_row.get("field_versions_json"), {})

        courses = [self._course_from_row(r) for r in c_rows]
        rules = [self._rule_from_row(r) for r in r_rows]
        tasks = [self._task_from_row(r) for r in t_rows]
        exams = [self._exam_from_row(r) for r in e_rows]

        max_ver = max(
            [sched_rows[0]["version"] if sched_rows else 0]
            + [c["_v"] for c in courses]
            + [r["_v"] for r in rules]
            + [t["_v"] for t in tasks]
            + [e["_v"] for e in exams]
            + [settings.get("_v", 1)]
        )
        updated_at = (set_row and set_row.get("updated_at")) or (sched_rows and sched_rows[0].get("updated_at")) or utc_now_iso()

        data = {
            "v": 4,
            "subjects": courses,
            "rules": rules,
            "tasks": tasks,
            "exams": exams,
            "personalEvents": [],
            "settings": settings,
            "serverRevision": max_ver,
        }
        return {"hasData": True, "data": data, "version": max_ver, "updatedAt": updated_at}

    def legacy_sync_push(self, user_id, data_obj, device_id="legacy", device_name="Legacy Sync"):
        """
        Backward-compatible whole-snapshot push (kept for existing clients & test_backend.py).
        Syncs normalized tables cleanly so v1/v2 clients share one source of truth.
        """
        with self._lock:
            now_str = utc_now_iso()
            data_str = json.dumps(data_obj, ensure_ascii=False)
            sb = self._sb()
            existing_ver = 0
            if sb:
                srows = sb.select("schedules", {"user_id": f"eq.{user_id}"}, limit=1)
                existing_ver = srows[0]["version"] if srows else 0
                ver = existing_ver + 1
                sb.upsert(
                    "schedules",
                    {
                        "user_id": user_id,
                        "data_json": data_str,
                        "version": ver,
                        "updated_at": now_str,
                        "migrated_v4_at": now_str,
                    },
                    on_conflict="user_id",
                )
            else:
                self.sqlite.run(
                    """
                    INSERT INTO schedules (user_id, data_json, version, updated_at, migrated_v4_at)
                    VALUES (?, ?, 1, ?, ?)
                    ON CONFLICT(user_id) DO UPDATE SET
                        data_json = excluded.data_json,
                        version = schedules.version + 1,
                        updated_at = excluded.updated_at,
                        migrated_v4_at = excluded.migrated_v4_at
                    """,
                    (user_id, data_str, now_str, now_str),
                )
                ver = self.sqlite.query_one("SELECT version FROM schedules WHERE user_id = ?", (user_id,))["version"]

            # Sync normalized rows non-destructively & soft-delete removed ones
            self._replace_normalized_from_snapshot(user_id, data_obj, now_str, device_id)
            self._write_audit_log(
                user_id,
                device_id,
                device_name,
                "snapshot",
                user_id,
                "update",
                "Đồng bộ toàn bộ dữ liệu (Snapshot Sync)",
                None,
                {
                    "subjects": len(data_obj.get("subjects") or []),
                    "rules": len(data_obj.get("rules") or []),
                    "tasks": len(data_obj.get("tasks") or []),
                    "exams": len(data_obj.get("exams") or []),
                },
            )
            return {"version": ver, "updatedAt": now_str}

    def _replace_normalized_from_snapshot(self, user_id, data_obj, now_str, device_id):
        # Collect incoming IDs per type so omitted items are tombstoned cleanly
        incoming = {
            "courses": {str(s.get("courseId") or s.get("id")) for s in (data_obj.get("subjects") or []) if isinstance(s, dict) and (s.get("courseId") or s.get("id"))},
            "schedule_rules": {str(r.get("id")) for r in (data_obj.get("rules") or []) if isinstance(r, dict) and r.get("id")},
            "tasks": {str(t.get("id")) for t in (data_obj.get("tasks") or []) if isinstance(t, dict) and t.get("id")},
            "exams": {str(e.get("id")) for e in (data_obj.get("exams") or []) if isinstance(e, dict) and e.get("id")},
        }
        for table, keep_ids in incoming.items():
            cur_rows = self._select_user_rows(table, user_id, include_deleted=False)
            for row in cur_rows:
                if row["id"] not in keep_ids:
                    if self._sb():
                        self._sb().update(table, {"user_id": f"eq.{user_id}", "id": f"eq.{row['id']}"}, {"deleted_at": now_str, "updated_at": now_str, "last_device_id": device_id})
                    else:
                        self.sqlite.run(f"UPDATE {table} SET deleted_at = ?, updated_at = ?, last_device_id = ? WHERE user_id = ? AND id = ?", (now_str, now_str, device_id, user_id, row["id"]))
        self._seed_normalized_from_snapshot(user_id, data_obj, now_str, mark_origin=device_id)

    # ------------------------------------------------------------------
    # Granular Delta Sync + 3-Way Field-Level Conflict Resolution
    # ------------------------------------------------------------------
    def _entity_meta(self, entity_type):
        mapping = {
            "course": ("courses", self._course_from_row),
            "rule": ("schedule_rules", self._rule_from_row),
            "task": ("tasks", self._task_from_row),
            "exam": ("exams", self._exam_from_row),
        }
        return mapping.get(entity_type)

    def _validate_entity_payload(self, entity_type, obj):
        if entity_type == "course":
            name = str(obj.get("name") or "").strip()
            if not name:
                return "Tên môn học không được để trống."
        elif entity_type == "rule":
            wd = obj.get("wd")
            slot = obj.get("slot")
            if wd is not None and not (1 <= int(wd) <= 7):
                return "Thứ học phải nằm trong khoảng 1..7."
            if slot is not None and not (1 <= int(slot) <= 8):
                return "Tiết học phải nằm trong khoảng 1..8."
        elif entity_type == "task":
            title = str(obj.get("title") or "").strip()
            if not title:
                return "Tên bài tập không được để trống."
        elif entity_type == "exam":
            if not str(obj.get("subjectName") or "").strip():
                return "Tên môn thi không được để trống."
        return None

    def _fetch_entity_row(self, table, user_id, entity_id):
        sb = self._sb()
        if sb:
            rows = sb.select(table, {"user_id": f"eq.{user_id}", "id": f"eq.{entity_id}"}, limit=1)
            return rows[0] if rows else None
        return self.sqlite.query_one(
            f"SELECT * FROM {table} WHERE user_id = ? AND id = ?",
            (user_id, entity_id),
        )

    def _build_db_row_from_obj(self, entity_type, user_id, obj, version, field_versions, device_id, created_at, now_str, deleted_at=None):
        eid = str(obj["id"])
        fv_str = json.dumps(field_versions, ensure_ascii=False)
        if entity_type == "course":
            cid = str(obj.get("courseId") or eid)
            return {
                "user_id": user_id,
                "id": eid,
                "course_id": cid,
                "name": str(obj.get("name") or "Môn học")[:120],
                "code": str(obj.get("code") or "")[:30],
                "color": str(obj.get("color") or "#2563eb")[:16],
                "lecturer": str(obj.get("lecturer") or "")[:100],
                "from_date": obj.get("from") or None,
                "to_date": obj.get("to") or None,
                "version": version,
                "field_versions_json": fv_str,
                "last_device_id": device_id,
                "created_at": created_at,
                "updated_at": now_str,
                "deleted_at": deleted_at,
            }
        if entity_type == "rule":
            cid = str(obj.get("courseId") or obj.get("sid") or "")
            return {
                "user_id": user_id,
                "id": eid,
                "course_id": cid,
                "wd": int(obj.get("wd") or 1),
                "slot": int(obj.get("slot") or 1),
                "room": str(obj.get("room") or "")[:80],
                "lecturer": str(obj.get("lecturer") or "")[:100],
                "notes": str(obj.get("notes") or "")[:500],
                "from_date": obj.get("from") or None,
                "to_date": obj.get("to") or None,
                "skip_json": json.dumps(obj.get("skip") or [], ensure_ascii=False),
                "moved_json": json.dumps(obj.get("moved") or {}, ensure_ascii=False),
                "src": str(obj.get("src") or "")[:30],
                "detached_color": str(obj.get("detachedColor") or "")[:16],
                "detached_course_json": json.dumps(obj["detachedCourse"], ensure_ascii=False) if obj.get("detachedCourse") else None,
                "time_mode": "custom" if obj.get("timeMode") == "custom" else "",
                "start_time": str(obj.get("startTime") or "")[:10] if obj.get("timeMode") == "custom" else "",
                "end_time": str(obj.get("endTime") or "")[:10] if obj.get("timeMode") == "custom" else "",
                "source": str(obj.get("source") or "")[:24],
                "fap_key": str(obj.get("fapKey") or "")[:120],
                "fap_attendance": str(obj.get("fapAttendance") or "")[:24],
                "fap_meet_url": str(obj.get("fapMeetUrl") or "")[:200],
                "version": version,
                "field_versions_json": fv_str,
                "last_device_id": device_id,
                "created_at": created_at,
                "updated_at": now_str,
                "deleted_at": deleted_at,
            }
        if entity_type == "task":
            cid = str(obj.get("courseId") or obj.get("sid") or "")
            return {
                "user_id": user_id,
                "id": eid,
                "title": str(obj.get("title") or "Bài tập")[:200],
                "course_id": cid,
                "deadline": obj.get("deadline") or None,
                "priority": str(obj.get("priority") or "medium")[:20],
                "completed": bool(obj.get("completed", False)) if self.is_supabase_enabled() else (1 if obj.get("completed") else 0),
                "reminder_offsets_json": json.dumps(obj.get("reminderOffsets") if obj.get("reminderOffsets") is not None else [1440, 60], ensure_ascii=False),
                "notes": str(obj.get("notes") or "")[:500],
                "version": version,
                "field_versions_json": fv_str,
                "last_device_id": device_id,
                "created_at": created_at,
                "updated_at": now_str,
                "deleted_at": deleted_at,
            }
        if entity_type == "exam":
            cid = str(obj.get("courseId") or obj.get("sid") or "")
            return {
                "user_id": user_id,
                "id": eid,
                "subject_name": str(obj.get("subjectName") or "Kỳ thi")[:160],
                "course_id": cid,
                "exam_date": str(obj.get("date") or ""),
                "exam_time": str(obj.get("time") or "08:00"),
                "duration_min": int(obj.get("durationMin") or 90),
                "room": str(obj.get("room") or "")[:80],
                "seat": str(obj.get("seat") or "")[:60],
                "notes": str(obj.get("notes") or "")[:500],
                "reminder_offsets_json": json.dumps(ex_rem := (obj.get("reminderOffsets") if obj.get("reminderOffsets") is not None else [1440, 120, 30]), ensure_ascii=False),
                "version": version,
                "field_versions_json": fv_str,
                "last_device_id": device_id,
                "created_at": created_at,
                "updated_at": now_str,
                "deleted_at": deleted_at,
            }
        raise ValueError(f"Unsupported entity_type: {entity_type}")

    def _get_cached_op(self, user_id, op_id):
        sb = self._sb()
        if sb:
            rows = sb.select("sync_ops", {"user_id": f"eq.{user_id}", "op_id": f"eq.{op_id}"}, limit=1)
            return _safe_json_loads(rows[0]["result_json"], None) if rows else None
        row = self.sqlite.query_one("SELECT result_json FROM sync_ops WHERE user_id = ? AND op_id = ?", (user_id, op_id))
        return _safe_json_loads(row["result_json"], None) if row else None

    def _save_sync_op(self, user_id, op_id, entity_type, entity_id, result_obj):
        now_str = utc_now_iso()
        res_str = json.dumps(result_obj, ensure_ascii=False)
        sb = self._sb()
        if sb:
            sb.upsert(
                "sync_ops",
                {
                    "user_id": user_id,
                    "op_id": op_id,
                    "entity_type": entity_type,
                    "entity_id": entity_id,
                    "result_json": res_str,
                    "created_at": now_str,
                },
                on_conflict="user_id,op_id",
            )
            return
        self.sqlite.run(
            "INSERT OR IGNORE INTO sync_ops (user_id, op_id, entity_type, entity_id, result_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, op_id, entity_type, entity_id, res_str, now_str),
        )

    def _write_audit_log(self, user_id, device_id, device_name, entity_type, entity_id, action, summary, before_obj, after_obj):
        aid = generate_id(8)
        now_str = utc_now_iso()
        b_str = json.dumps(before_obj, ensure_ascii=False) if before_obj is not None else None
        a_str = json.dumps(after_obj, ensure_ascii=False) if after_obj is not None else None
        sb = self._sb()
        row = {
            "id": aid,
            "user_id": user_id,
            "device_id": device_id or "",
            "device_name": (device_name or "Thiết bị")[:80],
            "entity_type": entity_type,
            "entity_id": str(entity_id),
            "action": action,
            "summary": str(summary)[:240],
            "before_json": b_str,
            "after_json": a_str,
            "created_at": now_str,
        }
        if sb:
            sb.insert("audit_logs", row)
        else:
            self.sqlite.run(
                """
                INSERT INTO audit_logs (id, user_id, device_id, device_name, entity_type, entity_id, action, summary, before_json, after_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (aid, user_id, row["device_id"], row["device_name"], entity_type, row["entity_id"], action, row["summary"], b_str, a_str, now_str),
            )

    def _merge_moved_map(self, server_moved, inc_moved, base_moved, server_fv, base_version, server_ver, force_res):
        """3-way per-date, per-subfield merge for recurring rule single-day overrides (`rule.moved`)."""
        merged = copy.deepcopy(server_moved) if isinstance(server_moved, dict) else {}
        base_m = base_moved if isinstance(base_moved, dict) else {}
        inc_m = inc_moved if isinstance(inc_moved, dict) else {}
        conflicts = []
        touched = []

        for d in sorted(set(base_m.keys()) | set(inc_m.keys())):
            b_d = base_m.get(d)
            i_d = inc_m.get(d)
            s_d = merged.get(d)
            if b_d == i_d:
                continue

            if d not in inc_m:
                # Client removed override for date `d`
                sub_changed = any(
                    k.startswith(f"moved.{d}.") and int(v) > base_version
                    for k, v in server_fv.items()
                )
                coarse_changed = (
                    s_d is not None and s_d != b_d
                    and int(server_fv.get("moved", 0)) > base_version
                )
                if not force_res and base_version < server_ver and (sub_changed or coarse_changed):
                    conflicts.append(f"moved.{d}")
                else:
                    merged.pop(d, None)
                    touched.append(f"moved.{d}")
                continue

            if isinstance(i_d, dict) and (b_d is None or isinstance(b_d, dict)) and (s_d is None or isinstance(s_d, dict)):
                b_sub = b_d or {}
                s_sub = s_d or {}
                for sk in sorted(set(b_sub.keys()) | set(i_d.keys())):
                    b_val = b_sub.get(sk)
                    has_inc = sk in i_d
                    i_val = i_d.get(sk) if has_inc else None
                    if (sk in b_sub) == has_inc and b_val == i_val:
                        continue

                    fv_key = f"moved.{d}.{sk}"
                    sfv_raw = server_fv.get(fv_key)
                    if sfv_raw is None:
                        if int(server_fv.get("moved", 0)) > base_version and s_sub.get(sk) != b_val:
                            sfv_sub = int(server_fv.get("moved", server_ver))
                        else:
                            sfv_sub = 0
                    else:
                        sfv_sub = int(sfv_raw)

                    s_val = s_sub.get(sk)
                    if not force_res and base_version < server_ver and sfv_sub > base_version and s_val != i_val:
                        conflicts.append(fv_key)
                        continue

                    target = merged.setdefault(d, {})
                    if has_inc:
                        target[sk] = copy.deepcopy(i_val)
                    else:
                        target.pop(sk, None)
                    touched.append(fv_key)
                if d in merged and merged[d] == {}:
                    merged.pop(d, None)
            else:
                fv_key = f"moved.{d}"
                sfv_sub = int(server_fv.get(fv_key, server_fv.get("moved", server_ver) if s_d != b_d else 0))
                if not force_res and base_version < server_ver and sfv_sub > base_version and s_d != i_d:
                    conflicts.append(fv_key)
                else:
                    merged[d] = copy.deepcopy(i_d)
                    touched.append(fv_key)

        return merged, conflicts, touched

    def apply_ops_batch(self, user_id, device_id, device_name, ops):
        """
        Execute an ordered batch of granular mutations with:
        - Idempotency via `sync_ops`
        - Optimistic concurrency (`baseVersion`)
        - Disjoint field auto-merge via per-field version vectors (`fieldVersions`)
        - Explicit same-field conflict extraction (returns 409/conflict details instead of silent LWW overwrite)
        """
        with self._lock:
            results = []
            conflicts = []
            sse_deltas = []
            now_str = utc_now_iso()

            for op in ops:
                if not isinstance(op, dict):
                    return {"success": False, "error": "Thao tác đồng bộ không hợp lệ."}, 400
                op_id = str(op.get("opId") or "").strip()
                entity_type = str(op.get("entityType") or "").strip()
                entity_id = str(op.get("entityId") or "").strip()
                action = str(op.get("action") or "upsert").strip()
                base_version = int(op.get("baseVersion") or 0)
                changed_fields = op.get("changedFields") if isinstance(op.get("changedFields"), dict) else {}
                full_record = op.get("fullRecord") if isinstance(op.get("fullRecord"), dict) else {}
                force_res = op.get("forceResolution")
                reason = str(op.get("summary") or "").strip()

                if not op_id or not entity_type or not entity_id:
                    return {"success": False, "error": "Thiếu opId, entityType hoặc entityId."}, 400

                cached = self._get_cached_op(user_id, op_id)
                if cached is not None:
                    cached["idempotent"] = True
                    results.append(cached)
                    continue

                if entity_type == "settings":
                    res, cfl, delta = self._apply_settings_op(user_id, device_id, device_name, op_id, base_version, changed_fields, full_record, force_res, reason, now_str)
                    if cfl:
                        conflicts.append(cfl)
                    if res:
                        results.append(res)
                    if delta:
                        sse_deltas.append(delta)
                    continue

                meta = self._entity_meta(entity_type)
                if not meta:
                    return {"success": False, "error": f"Loại thực thể không hỗ trợ: {entity_type}"}, 400
                table, to_obj = meta

                existing_row = self._fetch_entity_row(table, user_id, entity_id)
                existing_obj = to_obj(existing_row) if existing_row else None

                # --- CASE 1: Creating or deleting non-existent record ---
                if existing_obj is None:
                    if action == "delete":
                        out = {"opId": op_id, "entityType": entity_type, "entityId": entity_id, "status": "applied", "deleted": True, "version": 0}
                        self._save_sync_op(user_id, op_id, entity_type, entity_id, out)
                        results.append(out)
                        continue
                    candidate = {**full_record, **changed_fields, "id": entity_id}
                    err = self._validate_entity_payload(entity_type, candidate)
                    if err:
                        return {"success": False, "error": err}, 400
                    fv = {k: 1 for k in candidate.keys() if not k.startswith("_") and k != "id"}
                    if entity_type == "rule" and isinstance(candidate.get("moved"), dict):
                        for md, mval in candidate["moved"].items():
                            if isinstance(mval, dict):
                                for msub in mval.keys():
                                    fv[f"moved.{md}.{msub}"] = 1
                    db_row = self._build_db_row_from_obj(entity_type, user_id, candidate, 1, fv, device_id, now_str, now_str, deleted_at=None)
                    self._upsert_entity_row(table, db_row)
                    saved = to_obj(db_row)
                    summary = reason or self._default_summary(entity_type, "create", saved)
                    self._write_audit_log(user_id, device_id, device_name, entity_type, entity_id, "create", summary, None, saved)
                    out = {"opId": op_id, "entityType": entity_type, "entityId": entity_id, "status": "applied", "version": 1, "record": saved}
                    self._save_sync_op(user_id, op_id, entity_type, entity_id, out)
                    results.append(out)
                    sse_deltas.append({"entityType": entity_type, "entityId": entity_id, "action": "upsert", "record": saved, "summary": summary})
                    continue

                server_ver = int(existing_obj["_v"])
                server_fv = dict(existing_obj.get("_fv") or {})
                is_deleted_on_server = bool(existing_obj.get("deletedAt"))

                # --- CASE 2: Soft Delete existing record ---
                if action == "delete":
                    if is_deleted_on_server:
                        out = {"opId": op_id, "entityType": entity_type, "entityId": entity_id, "status": "applied", "deleted": True, "version": server_ver, "record": existing_obj}
                        self._save_sync_op(user_id, op_id, entity_type, entity_id, out)
                        results.append(out)
                        continue
                    if not force_res and base_version < server_ver:
                        conflicts.append({
                            "opId": op_id,
                            "entityType": entity_type,
                            "entityId": entity_id,
                            "conflictType": "delete_vs_edit",
                            "conflictingFields": ["deletedAt"],
                            "baseVersion": base_version,
                            "serverVersion": server_ver,
                            "serverUpdatedAt": existing_obj.get("updatedAt"),
                            "serverDeviceId": existing_obj.get("lastDeviceId"),
                            "serverRecord": existing_obj,
                            "clientPatch": {"deleted": True},
                        })
                        continue
                    new_ver = server_ver + 1
                    server_fv["deletedAt"] = new_ver
                    db_row = self._build_db_row_from_obj(entity_type, user_id, existing_obj, new_ver, server_fv, device_id, existing_obj.get("createdAt") or now_str, now_str, deleted_at=now_str)
                    self._upsert_entity_row(table, db_row)
                    saved = to_obj(db_row)
                    summary = reason or self._default_summary(entity_type, "delete", existing_obj)
                    self._write_audit_log(user_id, device_id, device_name, entity_type, entity_id, "delete", summary, existing_obj, saved)
                    out = {"opId": op_id, "entityType": entity_type, "entityId": entity_id, "status": "applied", "deleted": True, "version": new_ver, "record": saved}
                    self._save_sync_op(user_id, op_id, entity_type, entity_id, out)
                    results.append(out)
                    sse_deltas.append({"entityType": entity_type, "entityId": entity_id, "action": "delete", "record": saved, "summary": summary})
                    continue

                # --- CASE 3: Upsert / Restore existing record ---
                patch = dict(changed_fields)
                if not patch and full_record:
                    # Infer diff if only fullRecord supplied
                    for k, v in full_record.items():
                        if k not in ("id", "_v", "_fv", "createdAt", "updatedAt", "lastDeviceId", "deletedAt"):
                            if existing_obj.get(k) != v:
                                patch[k] = v

                # Check edit vs server deletion conflict
                if not force_res and is_deleted_on_server and action != "restore":
                    conflicts.append({
                        "opId": op_id,
                        "entityType": entity_type,
                        "entityId": entity_id,
                        "conflictType": "edit_vs_delete",
                        "conflictingFields": ["deletedAt"] + list(patch.keys()),
                        "baseVersion": base_version,
                        "serverVersion": server_ver,
                        "serverUpdatedAt": existing_obj.get("updatedAt"),
                        "serverDeviceId": existing_obj.get("lastDeviceId"),
                        "serverRecord": existing_obj,
                        "clientPatch": patch or full_record,
                    })
                    continue

                conflicting_fields = []
                merged_flag = False
                moved_patch_merged = None
                moved_touched_keys = []
                moved_handled_granularly = False
                base_fields = op.get("baseFields") if isinstance(op.get("baseFields"), dict) else {}

                if entity_type == "rule" and "moved" in patch and isinstance(patch.get("moved"), dict):
                    has_base_moved = isinstance(base_fields.get("moved"), dict)
                    if has_base_moved or force_res == "overwrite":
                        moved_handled_granularly = True
                        if force_res == "overwrite" and not has_base_moved:
                            moved_patch_merged = copy.deepcopy(patch["moved"])
                            s_mv = existing_obj.get("moved") if isinstance(existing_obj.get("moved"), dict) else {}
                            for md in set(s_mv.keys()) | set(moved_patch_merged.keys()):
                                if s_mv.get(md) != moved_patch_merged.get(md):
                                    if isinstance(moved_patch_merged.get(md), dict) and isinstance(s_mv.get(md), dict):
                                        for msub in set(s_mv[md].keys()) | set(moved_patch_merged[md].keys()):
                                            if s_mv[md].get(msub) != moved_patch_merged[md].get(msub):
                                                moved_touched_keys.append(f"moved.{md}.{msub}")
                                    elif isinstance(moved_patch_merged.get(md), dict):
                                        for msub in moved_patch_merged[md].keys():
                                            moved_touched_keys.append(f"moved.{md}.{msub}")
                                    else:
                                        moved_touched_keys.append(f"moved.{md}")
                        else:
                            moved_patch_merged, mv_conflicts, moved_touched_keys = self._merge_moved_map(
                                existing_obj.get("moved") if isinstance(existing_obj.get("moved"), dict) else {},
                                patch["moved"],
                                base_fields.get("moved") or {},
                                server_fv,
                                base_version,
                                server_ver,
                                bool(force_res),
                            )
                            conflicting_fields.extend(mv_conflicts)

                if not force_res and base_version < server_ver:
                    for field_name, incoming_val in patch.items():
                        if field_name == "moved" and moved_handled_granularly:
                            continue
                        sfv = int(server_fv.get(field_name, server_ver))
                        if sfv > base_version and existing_obj.get(field_name) != incoming_val:
                            conflicting_fields.append(field_name)
                    if conflicting_fields:
                        conflicts.append({
                            "opId": op_id,
                            "entityType": entity_type,
                            "entityId": entity_id,
                            "conflictType": "field_conflict",
                            "conflictingFields": conflicting_fields,
                            "baseVersion": base_version,
                            "serverVersion": server_ver,
                            "serverUpdatedAt": existing_obj.get("updatedAt"),
                            "serverDeviceId": existing_obj.get("lastDeviceId"),
                            "serverRecord": existing_obj,
                            "clientPatch": patch,
                        })
                        continue
                    merged_flag = bool(patch)

                merged_obj = dict(existing_obj)
                if force_res == "overwrite" and full_record:
                    merged_obj.update({k: v for k, v in full_record.items() if k not in ("createdAt", "_v", "_fv")})
                merged_obj.update(patch)
                if moved_handled_granularly and moved_patch_merged is not None:
                    merged_obj["moved"] = moved_patch_merged
                merged_obj["id"] = entity_id
                if entity_type in ("rule", "task", "exam") and "sid" in merged_obj and not merged_obj.get("courseId"):
                    merged_obj["courseId"] = merged_obj["sid"]

                err = self._validate_entity_payload(entity_type, merged_obj)
                if err:
                    return {"success": False, "error": err}, 400

                new_ver = server_ver + 1
                for k in patch.keys():
                    server_fv[k] = new_ver
                for mk in moved_touched_keys:
                    server_fv[mk] = new_ver
                if action == "restore":
                    server_fv["deletedAt"] = new_ver

                db_row = self._build_db_row_from_obj(
                    entity_type,
                    user_id,
                    merged_obj,
                    new_ver,
                    server_fv,
                    device_id,
                    existing_obj.get("createdAt") or now_str,
                    now_str,
                    deleted_at=None,
                )
                self._upsert_entity_row(table, db_row)
                saved = to_obj(db_row)

                audit_action = "conflict_resolve" if force_res else ("merge" if merged_flag else ("restore" if action == "restore" else "update"))
                summary = reason or self._default_summary(entity_type, audit_action, saved, changed_keys=list(patch.keys()))
                self._write_audit_log(user_id, device_id, device_name, entity_type, entity_id, audit_action, summary, existing_obj, saved)

                out = {
                    "opId": op_id,
                    "entityType": entity_type,
                    "entityId": entity_id,
                    "status": "merged" if merged_flag else "applied",
                    "mergedFields": list(patch.keys()) if merged_flag else [],
                    "version": new_ver,
                    "record": saved,
                }
                self._save_sync_op(user_id, op_id, entity_type, entity_id, out)
                results.append(out)
                sse_deltas.append({"entityType": entity_type, "entityId": entity_id, "action": "upsert", "record": saved, "summary": summary, "merged": merged_flag})

            status_code = 409 if (conflicts and not results) else 200
            return {
                "success": len(conflicts) == 0,
                "results": results,
                "conflicts": conflicts,
                "deltas": sse_deltas,
                "serverTime": now_str,
            }, status_code

    def _apply_settings_op(self, user_id, device_id, device_name, op_id, base_version, changed_fields, full_record, force_res, reason, now_str):
        sb = self._sb()
        if sb:
            rows = sb.select("user_settings", {"user_id": f"eq.{user_id}"}, limit=1)
        else:
            rows = self.sqlite.query_all("SELECT * FROM user_settings WHERE user_id = ?", (user_id,))
        row = rows[0] if rows else None
        existing = _safe_json_loads(row["settings_json"], {}) if row else {}
        server_ver = int(row["version"]) if row else 0
        server_fv = _safe_json_loads(row.get("field_versions_json"), {}) if row else {}

        patch = {k: v for k, v in changed_fields.items() if not str(k).startswith("_")}
        if not patch and full_record:
            for k, v in full_record.items():
                if not str(k).startswith("_") and existing.get(k) != v:
                    patch[k] = v

        conflicting = []
        if row and not force_res and base_version < server_ver:
            for k, v in patch.items():
                if int(server_fv.get(k, server_ver)) > base_version and existing.get(k) != v:
                    conflicting.append(k)
        if conflicting:
            cfl = {
                "opId": op_id,
                "entityType": "settings",
                "entityId": user_id,
                "conflictType": "field_conflict",
                "conflictingFields": conflicting,
                "baseVersion": base_version,
                "serverVersion": server_ver,
                "serverUpdatedAt": row.get("updated_at") if row else now_str,
                "serverDeviceId": row.get("last_device_id") if row else "",
                "serverRecord": {**existing, "_v": server_ver, "_fv": server_fv},
                "clientPatch": patch,
            }
            return None, cfl, None

        merged = dict(existing)
        merged.update(patch)
        new_ver = server_ver + 1
        for k in patch:
            server_fv[k] = new_ver
        self._upsert_settings_row(user_id, merged, new_ver, server_fv, device_id, now_str)
        saved = {**merged, "_v": new_ver, "_fv": server_fv}
        summary = reason or f"Cập nhật cài đặt ({', '.join(patch.keys()) or 'hệ thống'})"
        self._write_audit_log(user_id, device_id, device_name, "settings", user_id, "update", summary, existing, merged)
        res = {"opId": op_id, "entityType": "settings", "entityId": user_id, "status": "applied", "version": new_ver, "record": saved}
        self._save_sync_op(user_id, op_id, "settings", user_id, res)
        delta = {"entityType": "settings", "entityId": user_id, "action": "upsert", "record": saved, "summary": summary}
        return res, None, delta

    @staticmethod
    def _default_summary(entity_type, action, obj, changed_keys=None):
        labels = {"course": "môn học", "rule": "buổi học", "task": "bài tập", "exam": "lịch thi", "settings": "cài đặt"}
        verbs = {"create": "Thêm", "update": "Cập nhật", "delete": "Xóa", "merge": "Hợp nhất", "conflict_resolve": "Giải quyết xung đột", "restore": "Khôi phục"}
        title = obj.get("name") or obj.get("title") or obj.get("subjectName") or (f"Tiết {obj.get('slot')}" if obj.get("slot") else obj.get("id", ""))
        fields_note = f" [{', '.join(changed_keys)}]" if changed_keys else ""
        return f"{verbs.get(action, action)} {labels.get(entity_type, entity_type)}: {title}{fields_note}"

    # ------------------------------------------------------------------
    # Audit Logs & Cloud Backups (Strictly user-scoped)
    # ------------------------------------------------------------------
    def list_audit_logs(self, user_id, limit=60):
        limit = max(1, min(200, int(limit)))
        sb = self._sb()
        if sb:
            rows = sb.select("audit_logs", {"user_id": f"eq.{user_id}"}, order="created_at.desc", limit=limit)
        else:
            rows = self.sqlite.query_all(
                "SELECT id, device_id, device_name, entity_type, entity_id, action, summary, before_json, after_json, created_at FROM audit_logs WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
                (user_id, limit),
            )
        return [
            {
                "id": r["id"],
                "deviceId": r.get("device_id") or "",
                "deviceName": r.get("device_name") or "",
                "entityType": r["entity_type"],
                "entityId": r["entity_id"],
                "action": r["action"],
                "summary": r["summary"],
                "before": _safe_json_loads(r.get("before_json"), None),
                "after": _safe_json_loads(r.get("after_json"), None),
                "createdAt": r["created_at"],
            }
            for r in rows
        ]

    def create_backup(self, user_id, label="", trigger_type="manual"):
        snap = self.get_bootstrap_data(user_id)
        data = snap["data"] or {"v": 4, "subjects": [], "rules": [], "tasks": [], "exams": [], "settings": {}}
        counts = {
            "courses": len(data.get("subjects") or []),
            "rules": len(data.get("rules") or []),
            "tasks": len(data.get("tasks") or []),
            "exams": len(data.get("exams") or []),
        }
        bid = f"bak_{generate_id(6)}"
        now_str = utc_now_iso()
        bak_label = (label or f"Sao lưu thủ công ({now_str[:16].replace('T', ' ')})")[:120]
        row = {
            "id": bid,
            "user_id": user_id,
            "label": bak_label,
            "trigger_type": trigger_type,
            "data_json": json.dumps(data, ensure_ascii=False),
            "counts_json": json.dumps(counts, ensure_ascii=False),
            "created_at": now_str,
        }
        sb = self._sb()
        if sb:
            sb.insert("user_backups", row)
        else:
            self.sqlite.run(
                "INSERT INTO user_backups (id, user_id, label, trigger_type, data_json, counts_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (bid, user_id, bak_label, trigger_type, row["data_json"], row["counts_json"], now_str),
            )
        self._write_audit_log(user_id, "", "Backup Engine", "backup", bid, "create", f"Tạo bản sao lưu: {bak_label}", None, counts)
        return {"id": bid, "label": bak_label, "triggerType": trigger_type, "counts": counts, "createdAt": now_str}

    def list_backups(self, user_id, limit=25):
        sb = self._sb()
        if sb:
            rows = sb.select("user_backups", {"user_id": f"eq.{user_id}"}, order="created_at.desc", limit=limit)
        else:
            rows = self.sqlite.query_all(
                "SELECT id, label, trigger_type, counts_json, created_at FROM user_backups WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
                (user_id, limit),
            )
        return [
            {
                "id": r["id"],
                "label": r["label"],
                "triggerType": r.get("trigger_type") or "manual",
                "counts": _safe_json_loads(r.get("counts_json"), {}),
                "createdAt": r["created_at"],
            }
            for r in rows
        ]

    def get_backup_detail(self, user_id, backup_id):
        sb = self._sb()
        if sb:
            rows = sb.select("user_backups", {"user_id": f"eq.{user_id}", "id": f"eq.{backup_id}"}, limit=1)
            r = rows[0] if rows else None
        else:
            r = self.sqlite.query_one("SELECT * FROM user_backups WHERE user_id = ? AND id = ?", (user_id, backup_id))
        if not r:
            return None
        return {
            "id": r["id"],
            "label": r["label"],
            "triggerType": r.get("trigger_type") or "manual",
            "counts": _safe_json_loads(r.get("counts_json"), {}),
            "data": _safe_json_loads(r.get("data_json"), {}),
            "createdAt": r["created_at"],
        }

    def restore_backup(self, user_id, backup_id, device_id="", device_name=""):
        target = self.get_backup_detail(user_id, backup_id)
        if not target:
            return None, "Không tìm thấy bản sao lưu hợp lệ của tài khoản."
        # Safety-first: always capture pre_restore snapshot so rollback is guaranteed
        safety = self.create_backup(user_id, label=f"Trước khi khôi phục: {target['label']}", trigger_type="pre_restore")
        res = self.legacy_sync_push(user_id, target["data"], device_id=device_id, device_name=device_name)
        self._write_audit_log(user_id, device_id, device_name, "backup", backup_id, "restore", f"Khôi phục bản sao lưu: {target['label']}", None, target["counts"])
        return {"restored": target, "safetyBackup": safety, "syncResult": res}, None

    # ------------------------------------------------------------------
    # Web Push Subscriptions & Due Notification Evaluator
    # ------------------------------------------------------------------
    def save_push_subscription(self, user_id, device_id, sub_obj, user_agent=""):
        endpoint = str(sub_obj.get("endpoint") or "").strip()
        if not endpoint:
            return None, "Thiếu Push endpoint."
        keys = sub_obj.get("keys") if isinstance(sub_obj.get("keys"), dict) else {}
        p256dh = str(keys.get("p256dh") or "")
        auth_sec = str(keys.get("auth") or "")
        sid = hashlib.sha256(f"{user_id}:{endpoint}".encode()).hexdigest()[:16]
        now_str = utc_now_iso()
        row = {
            "id": sid,
            "user_id": user_id,
            "device_id": device_id or "",
            "endpoint": endpoint,
            "p256dh": p256dh,
            "auth_secret": auth_sec,
            "user_agent": (user_agent or "")[:200],
            "created_at": now_str,
            "updated_at": now_str,
        }
        sb = self._sb()
        if sb:
            sb.upsert("push_subscriptions", row, on_conflict="id")
        else:
            self.sqlite.run(
                """
                INSERT INTO push_subscriptions (id, user_id, device_id, endpoint, p256dh, auth_secret, user_agent, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    device_id = excluded.device_id,
                    p256dh = excluded.p256dh,
                    auth_secret = excluded.auth_secret,
                    user_agent = excluded.user_agent,
                    updated_at = excluded.updated_at
                """,
                (sid, user_id, row["device_id"], endpoint, p256dh, auth_sec, row["user_agent"], now_str, now_str),
            )
        return {"id": sid, "endpoint": endpoint, "updatedAt": now_str}, None

    def list_push_subscriptions(self, user_id):
        sb = self._sb()
        if sb:
            return sb.select("push_subscriptions", {"user_id": f"eq.{user_id}"})
        return self.sqlite.query_all("SELECT id, device_id, endpoint, created_at, updated_at FROM push_subscriptions WHERE user_id = ?", (user_id,))

    def evaluate_due_notifications(self, user_id, now_dt=None):
        """
        Server-authoritative evaluation of upcoming class, exam & deadline alerts
        in Asia/Ho_Chi_Minh timezone.
        """
        boot = self.get_bootstrap_data(user_id)
        if not boot["hasData"] or not boot["data"]:
            return []
        data = boot["data"]
        prefs = {**DEFAULT_NOTIFICATION_PREFS, **((data.get("settings") or {}).get("notifications") or {})}

        now_local = (now_dt or datetime.now(VN_TZ)).astimezone(VN_TZ)
        today_str = now_local.strftime("%Y-%m-%d")
        wd_today = _vn_weekday(now_local)
        subjects_map = {s["id"]: s for s in data.get("subjects") or []}
        alerts = []

        # 1. Class reminders
        if prefs.get("classEnabled", True):
            leads = sorted({max(0, int(x)) for x in (prefs.get("classLeadMinutes") or [15])})
            for r in data.get("rules") or []:
                fdate = r.get("from")
                tdate = r.get("to")
                if (fdate and today_str < fdate) or (tdate and today_str > tdate):
                    continue
                if int(r.get("wd") or 0) != wd_today:
                    continue
                if today_str in (r.get("skip") or []):
                    continue
                moved = (r.get("moved") or {}).get(today_str) or {}
                slot = int(moved.get("slot") or r.get("slot") or 1)
                if not (1 <= slot <= 8):
                    continue
                sh, sm = [int(p) for p in DEFAULT_SLOTS[slot - 1][0].split(":")]
                start_dt = now_local.replace(hour=sh, minute=sm, second=0, microsecond=0)
                diff_min = (start_dt - now_local).total_seconds() / 60.0
                sub = subjects_map.get(r.get("courseId") or r.get("sid"), {})
                cname = moved.get("name") or sub.get("name") or "Môn học"
                ccode = moved.get("code") or sub.get("code") or ""
                room = moved.get("room") or r.get("room") or ""
                for lead in leads:
                    if -1.0 <= (diff_min - lead) <= 2.0:
                        alerts.append({
                            "key": f"class:{r['id']}:{today_str}:s{slot}:m{lead}",
                            "kind": "class",
                            "title": f"⏰ Sắp đến giờ học: {cname} ({ccode})" if ccode else f"⏰ Sắp đến giờ học: {cname}",
                            "body": f"Tiết {slot} ({DEFAULT_SLOTS[slot-1][0]}–{DEFAULT_SLOTS[slot-1][1]}) · Phòng {room or '--'} · Còn {max(0, round(diff_min))} phút",
                            "triggerAt": start_dt.isoformat(),
                            "leadMinutes": lead,
                        })

        # 2. Exam reminders
        if prefs.get("examEnabled", True):
            for ex in data.get("exams") or []:
                d_str = ex.get("date")
                hm = _parse_hhmm(ex.get("time") or "08:00")
                if not d_str or not hm:
                    continue
                try:
                    ex_dt = datetime.strptime(d_str, "%Y-%m-%d").replace(hour=hm[0], minute=hm[1], tzinfo=VN_TZ)
                except ValueError:
                    continue
                diff_min = (ex_dt - now_local).total_seconds() / 60.0
                leads = ex.get("reminderOffsets") or prefs.get("examLeadMinutes") or [1440, 120, 30]
                for lead in leads:
                    lead_int = max(0, int(lead))
                    if -1.0 <= (diff_min - lead_int) <= 2.0:
                        alerts.append({
                            "key": f"exam:{ex['id']}:m{lead_int}",
                            "kind": "exam",
                            "title": f"🎯 Nhắc lịch thi: {ex.get('subjectName', 'Kỳ thi')}",
                            "body": f"{d_str} lúc {ex.get('time')} · Phòng {ex.get('room') or '--'}",
                            "triggerAt": ex_dt.isoformat(),
                            "leadMinutes": lead_int,
                        })

        # 3. Deadline reminders
        if prefs.get("deadlineEnabled", True):
            for t in data.get("tasks") or []:
                if t.get("completed") or not t.get("deadline"):
                    continue
                try:
                    dl_raw = str(t["deadline"]).replace("Z", "+07:00")
                    dl_dt = datetime.fromisoformat(dl_raw)
                    if dl_dt.tzinfo is None:
                        dl_dt = dl_dt.replace(tzinfo=VN_TZ)
                except ValueError:
                    continue
                diff_min = (dl_dt - now_local).total_seconds() / 60.0
                leads = t.get("reminderOffsets") or prefs.get("deadlineLeadMinutes") or [1440, 60]
                for lead in leads:
                    lead_int = max(0, int(lead))
                    if -1.0 <= (diff_min - lead_int) <= 2.0:
                        alerts.append({
                            "key": f"task:{t['id']}:m{lead_int}",
                            "kind": "deadline",
                            "title": f"📝 Nhắc hạn nộp: {t.get('title', 'Bài tập')}",
                            "body": f"Hạn: {str(t['deadline']).replace('T', ' ')} · Mức: {t.get('priority', 'medium')}",
                            "triggerAt": dl_dt.isoformat(),
                            "leadMinutes": lead_int,
                        })

        return alerts

    # ------------------------------------------------------------------
    # Automated FAP Integration State & Logs (User-Isolated, Zero Passwords)
    # ------------------------------------------------------------------
    def get_fap_status(self, user_id):
        row = self.sqlite.query_one("SELECT * FROM fap_connections WHERE user_id = ?", (user_id,))
        logs = self.list_fap_sync_logs(user_id, limit=15)
        if not row:
            return {
                "status": "disconnected",
                "student": {"rollNumber": "", "campus": "", "displayLabel": ""},
                "autoSyncEnabled": True,
                "autoSyncIntervalMin": 30,
                "conflictPolicy": "preserve_user_edits",
                "lastSyncAt": None,
                "lastError": "",
                "lastStats": {},
                "logs": logs,
            }
        return {
            "status": row.get("status") or "disconnected",
            "student": {
                "rollNumber": row.get("student_roll") or "",
                "campus": row.get("student_campus") or "",
                "displayLabel": row.get("student_label") or "",
            },
            "autoSyncEnabled": bool(row.get("auto_sync_enabled", 1)),
            "autoSyncIntervalMin": int(row.get("auto_sync_interval_min") or 30),
            "conflictPolicy": row.get("conflict_policy") or "preserve_user_edits",
            "lastSyncAt": row.get("last_sync_at"),
            "lastError": row.get("last_error") or "",
            "lastStats": _safe_json_loads(row.get("last_stats_json"), {}),
            "updatedAt": row.get("updated_at"),
            "logs": logs,
        }

    def update_fap_settings(self, user_id, auto_sync_enabled=True, auto_sync_interval_min=30, conflict_policy="preserve_user_edits"):
        now_str = utc_now_iso()
        cur = self.get_fap_status(user_id)
        interval = max(5, min(1440, int(auto_sync_interval_min or 30)))
        policy = conflict_policy if conflict_policy in ("preserve_user_edits", "prefer_fap") else "preserve_user_edits"
        self.sqlite.run(
            """
            INSERT INTO fap_connections (
                user_id, status, student_roll, student_campus, student_label,
                auto_sync_enabled, auto_sync_interval_min, conflict_policy,
                last_sync_at, last_error, last_stats_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                auto_sync_enabled = excluded.auto_sync_enabled,
                auto_sync_interval_min = excluded.auto_sync_interval_min,
                conflict_policy = excluded.conflict_policy,
                updated_at = excluded.updated_at
            """,
            (
                user_id,
                cur["status"],
                cur["student"]["rollNumber"],
                cur["student"]["campus"],
                cur["student"]["displayLabel"],
                1 if auto_sync_enabled else 0,
                interval,
                policy,
                cur["lastSyncAt"],
                cur["lastError"],
                json.dumps(cur["lastStats"], ensure_ascii=False),
                now_str,
            ),
        )
        return self.get_fap_status(user_id)

    def record_fap_sync_result(self, user_id, status, student=None, stats=None, trigger="manual", summary="", error_message="", duration_ms=0):
        now_str = utc_now_iso()
        cur = self.get_fap_status(user_id)
        st = student if isinstance(student, dict) else {}
        roll = st.get("rollNumber") or cur["student"]["rollNumber"]
        campus = st.get("campus") or cur["student"]["campus"]
        label = st.get("displayLabel") or cur["student"]["displayLabel"]
        stats_dict = stats if isinstance(stats, dict) else {}
        last_sync = now_str if status == "synced" else cur["lastSyncAt"]
        self.sqlite.run(
            """
            INSERT INTO fap_connections (
                user_id, status, student_roll, student_campus, student_label,
                auto_sync_enabled, auto_sync_interval_min, conflict_policy,
                last_sync_at, last_error, last_stats_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                status = excluded.status,
                student_roll = excluded.student_roll,
                student_campus = excluded.student_campus,
                student_label = excluded.student_label,
                last_sync_at = excluded.last_sync_at,
                last_error = excluded.last_error,
                last_stats_json = excluded.last_stats_json,
                updated_at = excluded.updated_at
            """,
            (
                user_id,
                status,
                roll,
                campus,
                label,
                1 if cur["autoSyncEnabled"] else 0,
                cur["autoSyncIntervalMin"],
                cur["conflictPolicy"],
                last_sync,
                str(error_message or "")[:300],
                json.dumps(stats_dict, ensure_ascii=False),
                now_str,
            ),
        )
        log_id = f"faplog_{generate_id(6)}"
        self.sqlite.run(
            """
            INSERT INTO fap_sync_logs (
                id, user_id, trigger_type, status, summary, stats_json, error_message, duration_ms, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                log_id,
                user_id,
                str(trigger or "manual")[:24],
                status,
                str(summary or "")[:300],
                json.dumps(stats_dict, ensure_ascii=False),
                str(error_message or "")[:300],
                int(duration_ms or 0),
                now_str,
            ),
        )
        return self.get_fap_status(user_id)

    def disconnect_fap(self, user_id):
        now_str = utc_now_iso()
        cur = self.get_fap_status(user_id)
        self.sqlite.run(
            """
            INSERT INTO fap_connections (
                user_id, status, student_roll, student_campus, student_label,
                auto_sync_enabled, auto_sync_interval_min, conflict_policy,
                last_sync_at, last_error, last_stats_json, updated_at
            ) VALUES (?, 'disconnected', '', '', '', ?, ?, ?, ?, '', '{}', ?)
            ON CONFLICT(user_id) DO UPDATE SET
                status = 'disconnected',
                student_roll = '',
                student_campus = '',
                student_label = '',
                last_error = '',
                updated_at = excluded.updated_at
            """,
            (
                user_id,
                1 if cur["autoSyncEnabled"] else 0,
                cur["autoSyncIntervalMin"],
                cur["conflictPolicy"],
                cur["lastSyncAt"],
                now_str,
            ),
        )
        log_id = f"faplog_{generate_id(6)}"
        self.sqlite.run(
            """
            INSERT INTO fap_sync_logs (id, user_id, trigger_type, status, summary, stats_json, error_message, duration_ms, created_at)
            VALUES (?, ?, 'manual', 'disconnected', 'Ngắt kết nối đồng bộ FAP (dữ liệu cá nhân được bảo toàn)', '{}', '', 0, ?)
            """,
            (log_id, user_id, now_str),
        )
        return self.get_fap_status(user_id)

    def list_fap_sync_logs(self, user_id, limit=30):
        rows = self.sqlite.query_all(
            "SELECT * FROM fap_sync_logs WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
            (user_id, max(1, min(100, int(limit or 30)))),
        )
        out = []
        for r in rows:
            out.append({
                "id": r["id"],
                "trigger": r.get("trigger_type") or "manual",
                "status": r.get("status") or "synced",
                "summary": r.get("summary") or "",
                "stats": _safe_json_loads(r.get("stats_json"), {}),
                "error": r.get("error_message") or "",
                "durationMs": int(r.get("duration_ms") or 0),
                "createdAt": r.get("created_at"),
            })
        return out
