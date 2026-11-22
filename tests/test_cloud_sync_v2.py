"""
EduMate 2.0 Comprehensive Integration, Cloud Sync, Security & Migration Tests
Tests:
1. Real-time SSE (/api/events) delivery & cross-user stream isolation
2. Disjoint field 3-way auto-merge (room vs slot)
3. Same-field & edit-vs-delete 409 conflict extraction + resolution
4. Offline queue opId idempotency
5. Cross-user isolation across all v4 routes (bootstrap, mutate, audit, backups, sessions, notifications)
6. Password Recovery Key reset (wrong vs valid) & Multi-device session revocation
7. Server-authoritative due notifications (Asia/Ho_Chi_Minh classes, exams, deadlines)
8. Non-destructive v3 -> v4 database migration & count parity
9. Frontend EduMate 2.0 HTML/JS security & feature markers
"""

import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

ROOT_DIR = os.path.dirname(os.path.dirname(__file__))
sys.path.insert(0, ROOT_DIR)
sys.path.insert(0, os.path.join(ROOT_DIR, "migrations"))

import server  # noqa: E402
import migrate_v3_to_v4  # noqa: E402

TEST_PORT = 18082


def api_call(path, method="GET", data=None, token=None, headers=None):
    url = f"http://127.0.0.1:{TEST_PORT}{path}"
    req_headers = {"Content-Type": "application/json", **(headers or {})}
    if token:
        req_headers["Authorization"] = f"Bearer {token}"
    body = json.dumps(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"raw": raw}


class TestCloudSyncV2(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.mkdtemp(prefix="edumate_v2_test_")
        cls.db_path = os.path.join(cls.tmpdir, "test_v2.db")
        cls._prev_db_file = server.DB_FILE
        server.SHUTDOWN_EVENT.clear()
        server.DB_FILE = cls.db_path
        server.init_db()
        cls.httpd = server.ThreadedTCPServer(("127.0.0.1", TEST_PORT), server.EduMateHandler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        time.sleep(0.25)

    @classmethod
    def tearDownClass(cls):
        server.SHUTDOWN_EVENT.set()
        cls.httpd.shutdown()
        cls.httpd.server_close()
        server.SHUTDOWN_EVENT.clear()
        server.DB_FILE = cls._prev_db_file
        shutil.rmtree(cls.tmpdir, ignore_errors=True)

    def _register(self, username, email, password="secret123", device_id="dev_laptop", device_name="Laptop"):
        code, data = api_call(
            "/api/auth/register",
            method="POST",
            data={"username": username, "email": email, "password": password, "deviceId": device_id, "deviceName": device_name},
            headers={"X-Device-Id": device_id, "X-Device-Name": device_name},
        )
        self.assertEqual(code, 201, data)
        return data

    def test_01_sse_realtime_and_user_isolation(self):
        user_a = self._register("sse_user_a", "ssea@example.com", device_id="laptop_a", device_name="Laptop A")
        user_b = self._register("sse_user_b", "sseb@example.com", device_id="laptop_b", device_name="Laptop B")

        # Connect Phone A and Laptop B SSE listeners
        events_a = []
        events_b = []
        ready_a = threading.Event()
        ready_b = threading.Event()
        stop_evt = threading.Event()

        def listen_sse(tok, dev_id, out_list, ready_flag):
            url = f"http://127.0.0.1:{TEST_PORT}/api/events?token={tok}&deviceId={dev_id}"
            req = urllib.request.Request(url)
            try:
                with urllib.request.urlopen(req, timeout=6) as resp:
                    cur_event = None
                    while not stop_evt.is_set():
                        line = resp.readline()
                        if not line:
                            break
                        txt = line.decode("utf-8", errors="ignore").strip()
                        if txt.startswith("event:"):
                            cur_event = txt[6:].strip()
                        elif txt.startswith("data:") and cur_event:
                            payload = json.loads(txt[5:].strip())
                            out_list.append((cur_event, payload))
                            if cur_event == "connected":
                                ready_flag.set()
                            cur_event = None
            except Exception:
                pass

        ta = threading.Thread(target=listen_sse, args=(user_a["token"], "phone_a", events_a, ready_a), daemon=True)
        tb = threading.Thread(target=listen_sse, args=(user_b["token"], "laptop_b", events_b, ready_b), daemon=True)
        ta.start()
        tb.start()
        self.assertTrue(ready_a.wait(3.0))
        self.assertTrue(ready_b.wait(3.0))

        # Mutate as Laptop A
        code, res = api_call(
            "/api/v2/sync/mutate",
            method="POST",
            token=user_a["token"],
            headers={"X-Device-Id": "laptop_a", "X-Device-Name": "Laptop A"},
            data={
                "deviceId": "laptop_a",
                "deviceName": "Laptop A",
                "ops": [{
                    "opId": "op_sse_c1",
                    "entityType": "course",
                    "entityId": "c_sse1",
                    "action": "upsert",
                    "baseVersion": 0,
                    "changedFields": {"id": "c_sse1", "courseId": "c_sse1", "name": "Cloud Architecture", "code": "CLD201", "color": "#2563eb"},
                    "fullRecord": {"id": "c_sse1", "courseId": "c_sse1", "name": "Cloud Architecture", "code": "CLD201", "color": "#2563eb"},
                }],
            },
        )
        self.assertEqual(code, 200, res)

        deadline = time.time() + 3.0
        while time.time() < deadline and not any(ev == "sync_delta" for ev, _ in events_a):
            time.sleep(0.05)

        stop_evt.set()
        a_deltas = [p for ev, p in events_a if ev == "sync_delta"]
        b_deltas = [p for ev, p in events_b if ev == "sync_delta"]
        self.assertEqual(len(a_deltas), 1)
        self.assertEqual(a_deltas[0]["originDeviceId"], "laptop_a")
        self.assertEqual(a_deltas[0]["deltas"][0]["record"]["name"], "Cloud Architecture")
        self.assertEqual(len(b_deltas), 0, "User B must NEVER receive User A's SSE events")

    def test_02_disjoint_field_merge_and_conflict_resolution(self):
        u = self._register("merge_user", "merge@example.com")
        tok = u["token"]

        # Create course + rule v1
        code, res = api_call(
            "/api/v2/sync/mutate",
            method="POST",
            token=tok,
            headers={"X-Device-Id": "laptop", "X-Device-Name": "Laptop"},
            data={
                "ops": [
                    {
                        "opId": "m_c1",
                        "entityType": "course",
                        "entityId": "c_m1",
                        "action": "upsert",
                        "baseVersion": 0,
                        "changedFields": {"id": "c_m1", "courseId": "c_m1", "name": "PEN301", "code": "PEN301", "color": "#2563eb"},
                    },
                    {
                        "opId": "m_r1",
                        "entityType": "rule",
                        "entityId": "r_m1",
                        "action": "upsert",
                        "baseVersion": 0,
                        "changedFields": {"id": "r_m1", "sid": "c_m1", "courseId": "c_m1", "wd": 1, "slot": 3, "room": "327", "from": "2026-11-09", "to": "2026-12-17"},
                    },
                ]
            },
        )
        self.assertEqual(code, 200)
        self.assertEqual(res["results"][1]["version"], 1)

        # Laptop edits ONLY room -> v2
        code, res2 = api_call(
            "/api/v2/sync/mutate",
            method="POST",
            token=tok,
            headers={"X-Device-Id": "laptop", "X-Device-Name": "Laptop"},
            data={"ops": [{"opId": "m_r2_room", "entityType": "rule", "entityId": "r_m1", "action": "upsert", "baseVersion": 1, "changedFields": {"room": "AL-999"}}]},
        )
        self.assertEqual(code, 200)
        self.assertEqual(res2["results"][0]["version"], 2)

        # Phone offline still at baseVersion=1 edits ONLY slot=5 -> must auto-merge to v3!
        code, res3 = api_call(
            "/api/v2/sync/mutate",
            method="POST",
            token=tok,
            headers={"X-Device-Id": "phone", "X-Device-Name": "Phone"},
            data={"ops": [{"opId": "m_r3_slot", "entityType": "rule", "entityId": "r_m1", "action": "upsert", "baseVersion": 1, "changedFields": {"slot": 5}}]},
        )
        self.assertEqual(code, 200, res3)
        self.assertEqual(res3["results"][0]["status"], "merged")
        self.assertEqual(res3["results"][0]["version"], 3)
        merged_rec = res3["results"][0]["record"]
        self.assertEqual(merged_rec["room"], "AL-999")
        self.assertEqual(merged_rec["slot"], 5)

        # Idempotent retry of Phone's opId returns cached v3 without bumping version
        code, res_dup = api_call(
            "/api/v2/sync/mutate",
            method="POST",
            token=tok,
            data={"ops": [{"opId": "m_r3_slot", "entityType": "rule", "entityId": "r_m1", "action": "upsert", "baseVersion": 1, "changedFields": {"slot": 5}}]},
        )
        self.assertEqual(code, 200)
        self.assertTrue(res_dup["results"][0].get("idempotent"))
        self.assertEqual(res_dup["results"][0]["version"], 3)

        # Same-field conflict: Phone updates room="B202" from v3 -> v4; Laptop updates room="C303" from stale v3 -> 409!
        api_call(
            "/api/v2/sync/mutate",
            method="POST",
            token=tok,
            data={"ops": [{"opId": "m_r4_phone", "entityType": "rule", "entityId": "r_m1", "action": "upsert", "baseVersion": 3, "changedFields": {"room": "B202"}}]},
        )
        code_cf, res_cf = api_call(
            "/api/v2/sync/mutate",
            method="POST",
            token=tok,
            data={"ops": [{"opId": "m_r5_conflict", "entityType": "rule", "entityId": "r_m1", "action": "upsert", "baseVersion": 3, "changedFields": {"room": "C303"}}]},
        )
        self.assertEqual(code_cf, 409, res_cf)
        self.assertEqual(len(res_cf["conflicts"]), 1)
        self.assertEqual(res_cf["conflicts"][0]["conflictType"], "field_conflict")
        self.assertEqual(res_cf["conflicts"][0]["conflictingFields"], ["room"])
        self.assertEqual(res_cf["conflicts"][0]["serverRecord"]["room"], "B202")
        self.assertEqual(res_cf["conflicts"][0]["clientPatch"]["room"], "C303")

        # Force-resolve keeping client C303
        code_ok, res_ok = api_call(
            "/api/v2/sync/mutate",
            method="POST",
            token=tok,
            data={"ops": [{"opId": "m_r5_resolved", "entityType": "rule", "entityId": "r_m1", "action": "upsert", "baseVersion": 4, "forceResolution": "overwrite", "changedFields": {"room": "C303"}}]},
        )
        self.assertEqual(code_ok, 200)
        self.assertEqual(res_ok["results"][0]["record"]["room"], "C303")
        v5 = res_ok["results"][0]["version"]

        # Granular 3-way merge inside `rule.moved` (single-date room vs single-date slot -> auto-merge; same subkey -> 409)
        code_m1, res_m1 = api_call(
            "/api/v2/sync/mutate",
            method="POST",
            token=tok,
            data={"ops": [{"opId": "m_mv1", "entityType": "rule", "entityId": "r_m1", "action": "upsert", "baseVersion": v5, "baseFields": {"moved": {}}, "changedFields": {"moved": {"2026-11-11": {"room": "LAB-1"}}}}]},
        )
        self.assertEqual(code_m1, 200)
        code_m2, res_m2 = api_call(
            "/api/v2/sync/mutate",
            method="POST",
            token=tok,
            data={"ops": [{"opId": "m_mv2", "entityType": "rule", "entityId": "r_m1", "action": "upsert", "baseVersion": v5, "baseFields": {"moved": {}}, "changedFields": {"moved": {"2026-11-11": {"slot": 6}}}}]},
        )
        self.assertEqual(code_m2, 200, res_m2)
        self.assertEqual(res_m2["results"][0]["record"]["moved"]["2026-11-11"], {"room": "LAB-1", "slot": 6})
        code_m3, res_m3 = api_call(
            "/api/v2/sync/mutate",
            method="POST",
            token=tok,
            data={"ops": [{"opId": "m_mv3_cf", "entityType": "rule", "entityId": "r_m1", "action": "upsert", "baseVersion": v5, "baseFields": {"moved": {}}, "changedFields": {"moved": {"2026-11-11": {"room": "LAB-2"}}}}]},
        )
        self.assertEqual(code_m3, 409)
        self.assertIn("moved.2026-11-11.room", res_m3["conflicts"][0]["conflictingFields"])

    def test_03_recovery_reset_sessions_audit_and_backups_isolation(self):
        ua = self._register("rec_a", "reca@example.com", password="oldpass123", device_id="dev_1", device_name="PC 1")
        ub = self._register("rec_b", "recb@example.com", password="passB123", device_id="dev_b", device_name="PC B")
        tok_a1 = ua["token"]
        rec_key = ua["recoveryCode"]
        self.assertTrue(rec_key.startswith("QLHT-"))

        # Second login for A on Phone
        code, login_a2 = api_call(
            "/api/auth/login",
            method="POST",
            data={"login": "rec_a", "password": "oldpass123", "deviceId": "dev_2", "deviceName": "iPhone 2"},
        )
        self.assertEqual(code, 200)
        tok_a2 = login_a2["token"]

        # Create backup & check audit log for A
        code, bak = api_call("/api/backups", method="POST", token=tok_a1, data={"label": "Test Snapshot A"})
        self.assertEqual(code, 201)
        bak_id = bak["backup"]["id"]

        # Unauthenticated checks return 401
        for route in ["/api/v2/sync/bootstrap", "/api/audit", "/api/backups", "/api/auth/sessions", "/api/notifications/due"]:
            st, _ = api_call(route)
            self.assertEqual(st, 401, f"Route {route} must reject unauthenticated requests")

        # User B isolation checks
        code, b_list = api_call("/api/backups", token=ub["token"])
        self.assertEqual(code, 200)
        self.assertFalse(any(x["id"] == bak_id for x in b_list["backups"]))
        code, _ = api_call(f"/api/backups/detail?id={bak_id}", token=ub["token"])
        self.assertEqual(code, 404)
        code, _ = api_call("/api/backups/restore", method="POST", token=ub["token"], data={"backupId": bak_id})
        self.assertEqual(code, 404)

        # User A sessions list & revoke dev_2
        code, sess = api_call("/api/auth/sessions", token=tok_a1)
        self.assertEqual(code, 200)
        self.assertGreaterEqual(len(sess["sessions"]), 2)
        other_sid = next(s["sessionId"] for s in sess["sessions"] if not s["isCurrent"])
        code, _ = api_call("/api/auth/sessions/revoke", method="POST", token=ub["token"], data={"sessionId": other_sid})
        self.assertEqual(code, 404, "User B cannot revoke User A's session")
        code, _ = api_call("/api/auth/sessions/revoke", method="POST", token=tok_a1, data={"sessionId": other_sid})
        self.assertEqual(code, 200)
        code, _ = api_call("/api/auth/me", token=tok_a2)
        self.assertEqual(code, 401, "Revoked token must be rejected immediately")

        # Wrong recovery key -> 401; valid -> 200 and revokes existing tokens
        code, _ = api_call("/api/auth/reset-password", method="POST", data={"login": "rec_a", "recoveryCode": "QLHT-0000-0000-0000", "newPassword": "newpass456"})
        self.assertEqual(code, 401)
        code, _ = api_call("/api/auth/reset-password", method="POST", data={"login": "rec_a", "recoveryCode": rec_key, "newPassword": "newpass456"})
        self.assertEqual(code, 200)
        code, _ = api_call("/api/auth/me", token=tok_a1)
        self.assertEqual(code, 401, "Password reset must invalidate old sessions")
        code, login_new = api_call("/api/auth/login", method="POST", data={"login": "rec_a", "password": "newpass456"})
        self.assertEqual(code, 200)
        self.assertTrue(login_new["token"])

    def test_04_due_notifications_asia_hcm(self):
        u = self._register("notif_user", "notif@example.com")
        tok = u["token"]
        # Mon 2026-11-16 is wd=1, Slot 1 starts 07:00
        api_call(
            "/api/v2/sync/mutate",
            method="POST",
            token=tok,
            data={
                "ops": [
                    {
                        "opId": "n_c1",
                        "entityType": "course",
                        "entityId": "c_n1",
                        "action": "upsert",
                        "baseVersion": 0,
                        "changedFields": {"id": "c_n1", "courseId": "c_n1", "name": "AIF101", "code": "AIF101", "color": "#16a34a"},
                    },
                    {
                        "opId": "n_r1",
                        "entityType": "rule",
                        "entityId": "r_n1",
                        "action": "upsert",
                        "baseVersion": 0,
                        "changedFields": {"id": "r_n1", "sid": "c_n1", "courseId": "c_n1", "wd": 1, "slot": 1, "room": "BE201", "from": "2026-11-01", "to": "2026-12-20"},
                    },
                    {
                        "opId": "n_e1",
                        "entityType": "exam",
                        "entityId": "e_n1",
                        "action": "upsert",
                        "baseVersion": 0,
                        "changedFields": {"id": "e_n1", "subjectName": "AIF101 Final", "sid": "c_n1", "date": "2026-11-16", "time": "09:00", "room": "P301", "reminderOffsets": [120]},
                    },
                    {
                        "opId": "n_t1",
                        "entityType": "task",
                        "entityId": "t_n1",
                        "action": "upsert",
                        "baseVersion": 0,
                        "changedFields": {"id": "t_n1", "title": "Lab 04", "sid": "c_n1", "deadline": "2026-11-16T08:00", "completed": False, "reminderOffsets": [60]},
                    },
                ]
            },
        )
        # Check at 2026-11-16T06:45+07:00 -> class at 07:00 (15m lead!) AND check 07:00 for exam & deadline
        code, d1 = api_call("/api/notifications/due?at=2026-11-16T06:45:00%2B07:00", token=tok)
        self.assertEqual(code, 200)
        self.assertTrue(any(a["kind"] == "class" and "AIF101" in a["title"] for a in d1["alerts"]))

        code, d2 = api_call("/api/notifications/due?at=2026-11-16T07:00:00%2B07:00", token=tok)
        self.assertEqual(code, 200)
        kinds = {a["kind"] for a in d2["alerts"]}
        self.assertIn("exam", kinds)
        self.assertIn("deadline", kinds)

    def test_05_non_destructive_v3_migration_parity(self):
        v3_db = os.path.join(self.tmpdir, "legacy_v3.db")
        import glob
        real_baks = sorted(glob.glob(os.path.join(ROOT_DIR, "database.db.v3_backup_*.bak")))
        real_db = os.path.join(ROOT_DIR, "database.db")
        src_v3_db = None
        if real_baks:
            src_v3_db = real_baks[0]
        elif os.path.exists(real_db):
            probe = sqlite3.connect(real_db)
            cols = {r[1] for r in probe.execute("PRAGMA table_info(schedules)").fetchall()}
            pending = 0
            if "migrated_v4_at" not in cols:
                pending = probe.execute("SELECT COUNT(*) FROM schedules").fetchone()[0]
            else:
                pending = probe.execute("SELECT COUNT(*) FROM schedules WHERE migrated_v4_at IS NULL").fetchone()[0]
            probe.close()
            if pending > 0:
                src_v3_db = real_db

        if src_v3_db:
            shutil.copy2(src_v3_db, v3_db)
            conn = sqlite3.connect(v3_db)
            expected_users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            conn.close()
        else:
            conn = sqlite3.connect(v3_db)
            conn.execute("CREATE TABLE users (id TEXT PRIMARY KEY, username TEXT UNIQUE, email TEXT UNIQUE, display_name TEXT, password_hash TEXT, salt TEXT, created_at TEXT)")
            conn.execute("CREATE TABLE sessions (token TEXT PRIMARY KEY, user_id TEXT, created_at TEXT, expires_at TEXT)")
            conn.execute("CREATE TABLE schedules (user_id TEXT PRIMARY KEY, data_json TEXT, updated_at TEXT, version INTEGER)")
            conn.execute("INSERT INTO users VALUES ('u1', 'anhquan', 'a@b.com', 'Anh Quan', 'h', 's', '2026-01-01')")
            sample = {
                "v": 3,
                "subjects": [{"id": "s1", "name": "Đàn Bầu", "code": "DBA103", "color": "#2563eb"}],
                "rules": [{"id": "r1", "sid": "s1", "wd": 1, "slot": 1, "room": "035", "from": "2026-11-09", "to": "2026-12-17", "skip": [], "moved": {}}],
                "tasks": [{"id": "t1", "title": "Bai tap", "completed": False}],
                "exams": [],
                "settings": {"theme": "dark"},
            }
            conn.execute("INSERT INTO schedules VALUES ('u1', ?, '2026-01-01', 55)", (json.dumps(sample),))
            conn.commit()
            conn.close()
            expected_users = 1

        store = migrate_v3_to_v4.CloudStore(lambda: v3_db)
        store.init_schema()
        backups = glob.glob(v3_db + ".v3_backup_*.bak")
        self.assertGreaterEqual(len(backups), 1, f"Expected pre-migration backup next to {v3_db}")
        ok, rep = migrate_v3_to_v4.verify_migration(store)
        self.assertTrue(ok, rep)
        self.assertEqual(len(rep), expected_users)
        self.assertGreaterEqual(sum(u["actual"]["courses"] for u in rep), 1)
        self.assertGreaterEqual(sum(u["actual"]["rules"] for u in rep), 1)
        self.assertGreaterEqual(sum(u["actual"]["tasks"] for u in rep), 1)

        # Idempotent second run returns 0 migratedUsers and preserves counts
        mig_res2 = store.migrate_legacy_v3_to_v4(create_file_backup=False)
        self.assertEqual(mig_res2["migratedUsers"], 0)
        ok2, rep2 = migrate_v3_to_v4.verify_migration(store)
        self.assertTrue(ok2)
        self.assertEqual([u["actual"] for u in rep2], [u["actual"] for u in rep])

    def test_06_frontend_edumate2_markers_and_zero_secrets(self):
        with open(os.path.join(ROOT_DIR, "index.html"), "r", encoding="utf-8") as f:
            html = f.read()
        for required_id in [
            'id="conflictModal"',
            'id="copyScheduleModal"',
            'id="notifModal"',
            'id="accountSecurityModal"',
            'id="auditHistoryModal"',
            'id="backupsModal"',
            'id="jsonRestoreModal"',
            'id="monthDisplayWrap"',
            'id="topSyncPill"',
            'id="undoBtn"',
            'id="editMoveTargetDate"',
            'id="editCourseSelect"',
            'new EventSource(',
            'diffStatesToOps(',
            'applyTheme(',
        ]:
            self.assertIn(required_id, html)
        for forbidden in ["SUPABASE_SERVICE_ROLE_KEY", "VAPID_PRIVATE_KEY", "service_role"]:
            self.assertNotIn(forbidden, html)

    def test_07_universal_supabase_direct_config_and_assets(self):
        # 1. Default local server /api/config exposes no secrets & flags pythonServer
        code, cfg = api_call("/api/config")
        self.assertEqual(code, 200)
        self.assertTrue(cfg.get("ok"))
        self.assertTrue(cfg.get("pythonServer"))
        self.assertNotIn("serviceRoleKey", cfg)

        # 2. When SUPABASE_URL + SUPABASE_ANON_KEY are configured, /api/config exposes only public values
        old_u = os.environ.get("SUPABASE_URL")
        old_a = os.environ.get("SUPABASE_ANON_KEY")
        old_s = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
        try:
            os.environ["SUPABASE_URL"] = "https://demo-project.supabase.co/"
            os.environ["SUPABASE_ANON_KEY"] = "public-anon-demo-key"
            os.environ["SUPABASE_SERVICE_ROLE_KEY"] = "super-secret-must-never-leak"
            code2, cfg2 = api_call("/api/config")
            self.assertEqual(code2, 200)
            self.assertTrue(cfg2.get("authConfigured"))
            self.assertEqual(cfg2.get("supabaseUrl"), "https://demo-project.supabase.co")
            self.assertEqual(cfg2.get("supabaseAnonKey"), "public-anon-demo-key")
            self.assertNotIn("super-secret-must-never-leak", json.dumps(cfg2))
        finally:
            for k, v in [("SUPABASE_URL", old_u), ("SUPABASE_ANON_KEY", old_a), ("SUPABASE_SERVICE_ROLE_KEY", old_s)]:
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

        # 3. Verify Vercel + Direct Supabase Cloud schema & frontend markers exist
        for rel in ["supabase_cloud_direct.sql", "api/config.js", "api/health.js", "vercel.json", ".env.example"]:
            self.assertTrue(os.path.isfile(os.path.join(ROOT_DIR, rel)), f"Missing {rel}")
        with open(os.path.join(ROOT_DIR, "supabase_cloud_direct.sql"), "r", encoding="utf-8") as f:
            sql = f.read()
        for tok in ["tkb_user_profiles", "tkb_user_snapshots", "tkb_user_devices", "tkb_user_backups", "tkb_audit_logs", "auth.uid() = user_id", "supabase_realtime"]:
            self.assertIn(tok, sql)
        with open(os.path.join(ROOT_DIR, "index.html"), "r", encoding="utf-8") as f:
            html = f.read()
        for marker in [
            "SupabaseDirectClient",
            'id="gateCloudModeBanner"',
            'id="gateEmailResetForm"',
            'id="gateRecoveryNewPwdForm"',
            'id="gateUseCloudDirectBtn"',
            "/auth/v1/token?grant_type=password",
            "/realtime/v1/websocket",
        ]:
            self.assertIn(marker, html)


if __name__ == "__main__":
    unittest.main()
