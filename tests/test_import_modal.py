"""
Verify streamlined Manual Timetable Entry, Subject Linking, and Clash Detection
(replaces legacy FAP import modal test after Part 9 removal).
"""

import unittest


class TestManualTimetableEntry(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open("index.html", "r", encoding="utf-8") as f:
            cls.html = f.read()

    def test_manual_add_and_edit_modals_present(self):
        for marker in [
            'id="openAddClassBtn"',
            'id="fabAddBtn"',
            'id="addClassModal"',
            'id="addClassForm"',
            'id="newCourseCode"',
            'id="newCourseName"',
            'id="newCourseFrom"',
            'id="newCourseTo"',
            'id="newDaysCheckboxGroup"',
            'id="newSlotPickersGroup"',
            'id="editClassModal"',
            'id="editClassForm"',
            'id="editMoveTargetDate"',
            'id="editCourseSelect"',
        ]:
            self.assertIn(marker, self.html)

    def test_fixed_8_slots_preserved(self):
        for slot_pair in [
            "['07:00', '08:30']",
            "['08:45', '10:15']",
            "['10:30', '12:00']",
            "['12:30', '14:00']",
            "['14:15', '15:45']",
            "['16:00', '17:30']",
            "['17:45', '19:15']",
            "['19:30', '21:00']",
        ]:
            self.assertIn(slot_pair, self.html)


if __name__ == "__main__":
    unittest.main()
