"""
Comprehensive Automated Tests for:
  - Branch A: Professional UI/UX Redesign (Zero Functional Loss & Design System Compliance)
  - Branch B: Automated FAP Integration (Parser, Validator, Conflict-Safe Merge,
              CloudStore/API endpoints, User Isolation, Companion Extension Security)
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
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import fap_integration
import server


SAMPLE_FAP_WEEKLY_HTML = """
<!DOCTYPE html>
<html>
<head><title>FAP - Schedule of week</title></head>
<body>
  <span id="ctl00_lblLogIn">Nguyen Anh Quan (HE190123) - FU-HCM</span>
  <select id="ctl00_mainContent_drpSelectWeek">
    <option value="46">09/11 to 15/11</option>
    <option selected="selected" value="47">16/11 to 22/11</option>
  </select>
  <select id="ctl00_mainContent_drpYear">
    <option selected="selected" value="2026">2026</option>
  </select>
  <table>
    <thead>
      <tr>
        <th>YEAR</th><th>MON</th><th>TUE</th><th>WED</th><th>THU</th><th>FRI</th><th>SAT</th><th>SUN</th>
      </tr>
      <tr>
        <th></th><th>16/11</th><th>17/11</th><th>18/11</th><th>19/11</th><th>20/11</th><th>21/11</th><th>22/11</th>
      </tr>
    </thead>
    <tbody>
      <tr>
        <td>Slot 1</td>
        <td>
          <a href="#">PRN212</a> at DE-C204
          <a href="https://meet.google.com/abc-defg-hij">Meet URL</a>
          (<font color="green">attended</font>) (7:00-9:15)
        </td>
        <td>-</td>
        <td>
          <a href="#">SWP391</a> at AL-R301
          (<font color="red">absent</font>) (7:00-8:30)
        </td>
        <td>-</td><td>-</td><td>-</td><td>-</td>
      </tr>
      <tr>
        <td>Slot 3</td>
        <td>-</td>
        <td>
          <a href="#">PEN301</a> at 327
          (<font color="black">not yet</font>) (10:30-12:00)
        </td>
        <td>-</td><td>-</td><td>-</td><td>-</td><td>-</td>
      </tr>
    </tbody>
  </table>
</body>
</html>
"""

SAMPLE_FAP_EXAMS_HTML = """
<!DOCTYPE html>
<html>
<body>
  <table>
    <thead>
      <tr>
        <th>No</th><th>SubjectCode</th><th>SubjectName</th><th>Date</th><th>RoomNo</th><th>Time</th><th>ExamForm</th><th>Exam</th>
      </tr>
    </thead>
    <tbody>
      <tr>
        <td>1</td>
        <td>PRN212</td>
        <td>Basis Cross-Platform Application Programming With .NET</td>
        <td>20/12/2026</td>
        <td>DE-C204</td>
        <td>09:30-11:00</td>
        <td>FE</td>
        <td>Final Exam</td>
      </tr>
    </tbody>
  </table>
</body>
</html>
"""

SAMPLE_CLOUDFLARE_HTML = """
<!DOCTYPE html>
<html>
<head><title>Just a moment...</title></head>
<body>
  <div class="cf-turnstile" data-sitekey="0x4AAAA">Checking your browser</div>
</body>
</html>
"""

TEST_PORT = 18089


class TestFapParserAndMerge(unittest.TestCase):
    def test_detect_cloudflare_challenge(self):
        self.assertTrue(fap_integration.is_cloudflare_challenge(SAMPLE_CLOUDFLARE_HTML))
        self.assertFalse(fap_integration.is_cloudflare_challenge(SAMPLE_FAP_WEEKLY_HTML))

    def test_parse_weekly_html(self):
        parsed = fap_integration.parse_fap_weekly_html(SAMPLE_FAP_WEEKLY_HTML, fallback_year=2026)
        self.assertEqual(parsed["student"]["rollNumber"], "HE190123")
        self.assertEqual(parsed["student"]["campus"], "FU-HCM")
        self.assertEqual(parsed["weekDates"][0], "2026-11-16")
        self.assertEqual(parsed["weekDates"][-1], "2026-11-22")
        self.assertEqual(len(parsed["sessions"]), 3)

        by_code = {s["code"]: s for s in parsed["sessions"]}
        self.assertIn("PRN212", by_code)
        self.assertEqual(by_code["PRN212"]["date"], "2026-11-16")
        self.assertEqual(by_code["PRN212"]["slot"], 1)
        self.assertEqual(by_code["PRN212"]["room"], "DE-C204")
        self.assertEqual(by_code["PRN212"]["attendance"], "attended")
        self.assertEqual(by_code["PRN212"]["meetUrl"], "https://meet.google.com/abc-defg-hij")

        self.assertEqual(by_code["SWP391"]["attendance"], "absent")
        self.assertEqual(by_code["SWP391"]["date"], "2026-11-18")
        self.assertEqual(by_code["PEN301"]["slot"], 3)
        self.assertEqual(by_code["PEN301"]["attendance"], "not_yet")

    def test_parse_exams_html(self):
        parsed = fap_integration.parse_fap_exams_html(SAMPLE_FAP_EXAMS_HTML, fallback_year=2026)
        exams = parsed["exams"]
        self.assertEqual(len(exams), 1)
        ex = exams[0]
        self.assertEqual(ex["code"], "PRN212")
        self.assertEqual(ex["date"], "2026-12-20")
        self.assertEqual(ex["time"], "09:30")
        self.assertEqual(ex["room"], "DE-C204")

    def test_conflict_safe_idempotent_merge(self):
        existing_snapshot = {
            "subjects": [
                {
                    "id": "sub_personal_1",
                    "courseId": "sub_personal_1",
                    "name": "Tiếng Trung Cá Nhân",
                    "code": "CHINESE",
                    "color": "#EA580C",
                },
                {
                    "id": "sub_pen",
                    "courseId": "sub_pen",
                    "name": "Tiếng Anh",
                    "code": "PEN301",
                    "color": "#2563EB",
                },
            ],
            "rules": [
                {
                    "id": "rule_personal_1",
                    "sid": "sub_personal_1",
                    "courseId": "sub_personal_1",
                    "wd": 1,
                    "slot": 2,
                    "room": "Nhà Mợ Út",
                    "from": "2026-11-01",
                    "to": "2026-12-31",
                    "skip": [],
                    "moved": {},
                }
            ],
            "tasks": [],
            "exams": [],
            "settings": {"theme": "dark"},
        }

        parsed_week = fap_integration.parse_fap_weekly_html(SAMPLE_FAP_WEEKLY_HTML, fallback_year=2026)
        parsed_exams = fap_integration.parse_fap_exams_html(SAMPLE_FAP_EXAMS_HTML, fallback_year=2026)
        payload, err = fap_integration.validate_fap_payload({
            "student": parsed_week["student"],
            "sessions": parsed_week["sessions"],
            "exams": parsed_exams["exams"],
            "syncedWindow": {"from": "2026-11-16", "to": "2026-11-22"},
        })
        self.assertIsNone(err)
        self.assertIsNotNone(payload)

        # 1st sync
        merged1, stats1 = fap_integration.merge_fap_sync_into_snapshot(
            existing_snapshot, payload, conflict_policy="preserve_user_edits"
        )
        self.assertEqual(stats1["sessionsAdded"], 3)
        self.assertEqual(stats1["examsAdded"], 1)
        # Personal course & rule completely untouched
        self.assertTrue(any(s["id"] == "sub_personal_1" and s["color"] == "#EA580C" for s in merged1["subjects"]))
        self.assertTrue(any(r["id"] == "rule_personal_1" and r["room"] == "Nhà Mợ Út" for r in merged1["rules"]))
        # Existing PEN301 course keeps its user-chosen color (#2563EB) & Vietnamese name
        pen_sub = next(s for s in merged1["subjects"] if s["code"] == "PEN301")
        self.assertEqual(pen_sub["color"], "#2563EB")
        self.assertEqual(pen_sub["name"], "Tiếng Anh")

        # Simulate user editing room on synced PRN212 session
        prn_rule = next(r for r in merged1["rules"] if r.get("source") == "fap" and r.get("room") == "DE-C204")
        prn_rule["room"] = "Phòng tự đổi 999"
        prn_rule["userEditedFields"] = ["room"]

        # 2nd sync (idempotency + conflict protection)
        merged2, stats2 = fap_integration.merge_fap_sync_into_snapshot(
            merged1, payload, conflict_policy="preserve_user_edits"
        )
        self.assertEqual(stats2["sessionsAdded"], 0)
        self.assertEqual(stats2["examsAdded"], 0)
        self.assertEqual(len(merged2["rules"]), len(merged1["rules"]))
        prn_after = next(r for r in merged2["rules"] if r["id"] == prn_rule["id"])
        self.assertEqual(prn_after["room"], "Phòng tự đổi 999")
        self.assertGreaterEqual(stats2["conflictsPreserved"], 1)

        # 3rd sync where SWP391 was dropped from FAP schedule inside synced window
        reduced_payload = dict(payload)
        reduced_payload["sessions"] = [s for s in payload["sessions"] if s["code"] != "SWP391"]
        merged3, stats3 = fap_integration.merge_fap_sync_into_snapshot(
            merged2, reduced_payload, conflict_policy="preserve_user_edits"
        )
        self.assertEqual(stats3["sessionsRemoved"], 1)
        # Personal rule STILL untouched
        self.assertTrue(any(r["id"] == "rule_personal_1" for r in merged3["rules"]))


class TestFapServerApiAndIsolation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.mkdtemp(prefix="qlht_fap_test_")
        cls.db_path = os.path.join(cls.tmpdir, "test_fap_qlht.db")
        cls._prev_db_file = server.DB_FILE
        server.SHUTDOWN_EVENT.clear()
        server.DB_FILE = cls.db_path
        server.init_db()

        cls.httpd = server.ThreadedTCPServer(("127.0.0.1", TEST_PORT), server.EduMateHandler)
        cls.base_url = f"http://127.0.0.1:{TEST_PORT}"
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        time.sleep(0.2)

    @classmethod
    def tearDownClass(cls):
        server.SHUTDOWN_EVENT.set()
        cls.httpd.shutdown()
        cls.httpd.server_close()
        server.SHUTDOWN_EVENT.clear()
        server.DB_FILE = cls._prev_db_file
        server.init_db()
        shutil.rmtree(cls.tmpdir, ignore_errors=True)

    def _req(self, method, path, body=None, token=None):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8"))

    def test_fap_endpoints_and_user_isolation(self):
        # Register User A and User B
        s_a, reg_a = self._req("POST", "/api/auth/register", {
            "username": "fap_user_a",
            "email": "fap_user_a@fpt.edu.vn",
            "password": "Password123!",
            "displayName": "User A",
        })
        self.assertIn(s_a, (200, 201))
        tok_a = reg_a["token"]

        s_b, reg_b = self._req("POST", "/api/auth/register", {
            "username": "fap_user_b",
            "email": "fap_user_b@fpt.edu.vn",
            "password": "Password123!",
            "displayName": "User B",
        })
        self.assertIn(s_b, (200, 201))
        tok_b = reg_b["token"]

        # Unauthenticated status fails with 401
        st_unauth, _ = self._req("GET", "/api/fap/status")
        self.assertEqual(st_unauth, 401)

        # User A initial status is disconnected
        st, data_a = self._req("GET", "/api/fap/status", token=tok_a)
        self.assertEqual(st, 200)
        self.assertEqual(data_a["fap"]["status"], "disconnected")

        # Cloudflare HTML triggers 422 error and failed log (never pretends synced)
        st_cf, cf_res = self._req("POST", "/api/fap/sync", {
            "weeklyHtmls": [SAMPLE_CLOUDFLARE_HTML],
            "trigger": "manual",
        }, token=tok_a)
        self.assertEqual(st_cf, 422)
        self.assertFalse(cf_res.get("success", True))
        self.assertEqual(cf_res["fap"]["status"], "failed")

        # User A real HTML sync succeeds
        st_sync, sync_res = self._req("POST", "/api/fap/sync", {
            "weeklyHtmls": [SAMPLE_FAP_WEEKLY_HTML],
            "examsHtml": SAMPLE_FAP_EXAMS_HTML,
            "year": 2026,
            "trigger": "extension_manual",
        }, token=tok_a)
        self.assertEqual(st_sync, 200)
        self.assertTrue(sync_res["success"])
        self.assertEqual(sync_res["stats"]["sessionsAdded"], 3)
        self.assertEqual(sync_res["fap"]["status"], "synced")
        self.assertEqual(sync_res["fap"]["student"]["rollNumber"], "HE190123")

        # User A logs contain both failed CF attempt and succeeded sync
        st_logs, logs_a = self._req("GET", "/api/fap/logs", token=tok_a)
        self.assertEqual(st_logs, 200)
        self.assertGreaterEqual(len(logs_a["logs"]), 2)

        # User B MUST remain completely isolated (disconnected, 0 logs)
        st_b, data_b = self._req("GET", "/api/fap/status", token=tok_b)
        self.assertEqual(st_b, 200)
        self.assertEqual(data_b["fap"]["status"], "disconnected")
        st_logs_b, logs_b = self._req("GET", "/api/fap/logs", token=tok_b)
        self.assertEqual(st_logs_b, 200)
        self.assertEqual(len(logs_b["logs"]), 0)

        # Disconnect User A keeps already synced schedule data intact
        st_disc, disc_res = self._req("POST", "/api/fap/disconnect", {}, token=tok_a)
        self.assertEqual(st_disc, 200)
        self.assertEqual(disc_res["fap"]["status"], "disconnected")

        # Verify no password or cookie columns exist in fap_connections
        conn = sqlite3.connect(self.db_path)
        cols = [row[1] for row in conn.execute("PRAGMA table_info(fap_connections)").fetchall()]
        conn.close()
        for forbidden in ("password", "cookie", "token", "secret"):
            self.assertFalse(any(forbidden in c.lower() for c in cols), f"Forbidden column found: {cols}")


class TestExtensionAndRedesignIntegrity(unittest.TestCase):
    def test_fap_extension_files_and_security(self):
        required_files = [
            "fap-extension/manifest.json",
            "fap-extension/fap_parser.js",
            "fap-extension/fap_watcher.js",
            "fap-extension/background.js",
            "fap-extension/tkb_bridge.js",
            "fap-extension/popup.html",
            "fap-extension/popup.js",
            "fap-extension/README.md",
        ]
        for path in required_files:
            self.assertTrue(os.path.exists(path), f"Missing extension file: {path}")

        with open("fap-extension/manifest.json", "r", encoding="utf-8") as f:
            manifest = json.load(f)
        self.assertEqual(manifest.get("manifest_version"), 3)
        self.assertIn("https://fap.fpt.edu.vn/*", manifest.get("host_permissions", []))
        self.assertNotIn("<all_urls>", manifest.get("host_permissions", []))

        # Ensure zero hardcoded secrets/passwords in extension JS
        for path in required_files:
            if path.endswith(".js"):
                with open(path, "r", encoding="utf-8") as f:
                    src = f.read()
                self.assertNotIn("Anhquan2008", src)
                self.assertNotIn("service_role", src)

    def test_redesign_design_system_and_zero_functional_loss(self):
        self.assertTrue(os.path.exists("DESIGN_SYSTEM.md"))
        with open("index.html", "r", encoding="utf-8") as f:
            html = f.read()

        # Three-layer design tokens & Be Vietnam Pro typography
        self.assertIn("Be Vietnam Pro", html)
        self.assertIn("--bg-main: #090a0f;", html)
        self.assertIn("--primary: #3b82f6;", html)

        # FAP Integration Hub view & FapSyncManager client engine
        self.assertIn('id="fapSyncView"', html)
        self.assertIn('id="btnSideFapSync"', html)
        self.assertIn("const FapSyncManager =", html)
        self.assertIn("QLHT_FAP_EXTENSION", html)
        self.assertIn("QLHT_TKB_APP", html)
        self.assertIn('id="fapQuickPasteInput"', html)
        self.assertIn('id="fapQuickPasteSyncBtn"', html)
        self.assertIn("parseClipboardToFapPayload", html)

        # Desktop FAB hidden by default (shown only on mobile <=900px) to fix Sunday Slot 5 overlap
        self.assertIn(".fab-btn {", html)
        self.assertIn(".fab-btn { display: flex; }", html)

        # Legacy features 100% preserved
        for legacy_id in [
            'id="addClassModal"',
            'id="editClassModal"',
            'id="subjectModal"',
            'id="colorPickerModal"',
            'id="deleteCourseModal"',
            'id="copyScheduleModal"',
            'id="dragDropScopeModal"',
            'id="authGateScreen"',
            'id="modeTimeFptBtn"',
            'id="modeTimeCustomBtn"',
            'id="modeExistingCourseBtn"',
            'id="modeNewCourseBtn"',
            'id="scheduleBodyScroll"',
            'data-mode="grid"',
            'data-mode="agenda"',
            'data-mode="day"',
            'data-mode="month"',
            'id="pomoStartBtn"',
            'id="phoneSyncModal"',
        ]:
            self.assertIn(legacy_id, html, f"Missing preserved legacy element: {legacy_id}")


if __name__ == "__main__":
    unittest.main()
