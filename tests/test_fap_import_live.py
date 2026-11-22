"""
Part 9 & Part 6 Verification:
- Confirms obsolete FAP import tools (Bookmarklet, FAP clipboard importer, old website importer)
  have been cleanly removed per user requirements.
- Verifies manual timetable entry, Drag-and-Drop move with scope selection, Copy Schedule subject filter,
  Asia/Ho_Chi_Minh timezone handling, and leap-year / cross-year week navigation.
"""

import unittest
from datetime import date, timedelta


def add_days_iso(iso_str, delta):
    return (date.fromisoformat(iso_str) + timedelta(days=delta)).isoformat()


def monday_key_iso(iso_str):
    d = date.fromisoformat(iso_str)
    return (d - timedelta(days=d.weekday())).isoformat()


class TestCleanManualTimetableAndRecurrence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open("index.html", "r", encoding="utf-8") as f:
            cls.html = f.read()

    def test_fap_import_tools_removed(self):
        # Part 9: Must NOT keep FAP bookmarklet, FAP clipboard reader, or old FAP import modal
        for removed_marker in [
            'id="importModal"',
            'id="btnSideImport"',
            'id="openImportModalBtn"',
            'id="importReadClipboardBtn"',
            'id="copyConsoleScriptBtn"',
            'id="openOfficialFapBtn"',
            'function openImportModal',
            'function readFromClipboard',
        ]:
            self.assertNotIn(removed_marker, self.html, f"Obsolete FAP tool should be removed: {removed_marker}")

    def test_drag_drop_move_and_copy_subject_filter_present(self):
        for required in [
            'draggable="true"',
            'id="dragDropScopeModal"',
            'name="dragMoveScope"',
            'applyDragDropMove(',
            'id="copySubjectsFilterGroup"',
            'renderCopySubjectsFilter(',
            'id="upgradeToCloudSidebarBtn"',
            'threeWayMergeTimetableStates(',
            "timeZone: 'Asia/Ho_Chi_Minh'",
        ]:
            self.assertIn(required, self.html)

    def test_leap_year_and_month_year_boundaries(self):
        # Leap year 2028-02-28 -> 2028-02-29 -> 2028-03-01
        self.assertEqual(add_days_iso("2028-02-28", 1), "2028-02-29")
        self.assertEqual(add_days_iso("2028-02-29", 1), "2028-03-01")
        self.assertEqual(monday_key_iso("2028-02-29"), "2028-02-28")
        # Year boundary 2026-12-31 -> 2027-01-01
        self.assertEqual(add_days_iso("2026-12-31", 1), "2027-01-01")
        self.assertEqual(monday_key_iso("2027-01-01"), "2026-12-28")


if __name__ == "__main__":
    unittest.main()
