"""
QLHT — Automated FAP Integration Engine (Pure Python Standard Library)

Architecture:
    CONNECT -> AUTHENTICATE (User's Authorized Browser Session) -> FETCH (Read-Only)
    -> PARSE -> VALIDATE -> CONFLICT-SAFE DIFF & MERGE -> SYNC -> DISPLAY

Security Guarantees:
- Strictly READ-ONLY against https://fap.fpt.edu.vn/
- Never accepts, stores, or logs FAP passwords or session cookies
- Sanitizes all parsed text (strips HTML tags & control chars) before persistence
- Separates FAP-managed records (`source == "fap"`, stable `fapKey`) from user-created
  records (`source != "fap"`) so personal schedules, custom time rules, colors, and
  notes are NEVER overwritten or deleted.
"""

from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
import hashlib
import re

FPT_DEFAULT_SLOTS = [
    ("07:00", "08:30"),
    ("08:45", "10:15"),
    ("10:30", "12:00"),
    ("12:30", "14:00"),
    ("14:15", "15:45"),
    ("16:00", "17:30"),
    ("17:45", "19:15"),
    ("19:30", "21:00"),
]

FAP_PALETTE = [
    "#2563eb", "#0d9488", "#d97706", "#dc2626", "#7c3aed",
    "#0284c7", "#059669", "#ea580c", "#db2777", "#4f46e5",
    "#0891b2", "#16a34a", "#be123c", "#9333ea", "#c2410c",
]


def utc_now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def sanitize_text(val, max_len=160):
    if val is None:
        return ""
    text = re.sub(r"<[^>]+>", " ", str(val))
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_len]


def _normalize_iso_date(raw_date, fallback_year=None):
    s = sanitize_text(raw_date, 32)
    if not s:
        return ""
    m_iso = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", s)
    if m_iso:
        try:
            date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
            return s
        except ValueError:
            return ""
    m_dmy = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", s)
    if m_dmy:
        d, mo, y = int(m_dmy.group(1)), int(m_dmy.group(2)), int(m_dmy.group(3))
        try:
            return date(y, mo, d).isoformat()
        except ValueError:
            return ""
    m_dm = re.match(r"^(\d{1,2})/(\d{1,2})$", s)
    if m_dm:
        d, mo = int(m_dm.group(1)), int(m_dm.group(2))
        y = int(fallback_year or datetime.now(timezone.utc).year)
        try:
            return date(y, mo, d).isoformat()
        except ValueError:
            return ""
    return ""


def _weekday_1_to_7(iso_date):
    dt = date.fromisoformat(iso_date)
    return dt.weekday() + 1  # Mon=1 .. Sun=7


class _SimpleTableParser(HTMLParser):
    """Lightweight stdlib HTML table extractor (tracks rows, cells, and anchor hrefs)."""

    def __init__(self):
        super().__init__()
        self.tables = []
        self._table_stack = []
        self._in_tr = False
        self._in_cell = False
        self._current_row = None
        self._current_cell_parts = []
        self._current_cell_links = []
        self._all_text_parts = []
        self._selected_year = None
        self._in_year_select = False
        self._in_selected_option = False

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        attr_map = dict(attrs)
        if t == "select":
            sel_id = (attr_map.get("id") or attr_map.get("name") or "").lower()
            if "year" in sel_id:
                self._in_year_select = True
        elif t == "option" and self._in_year_select:
            if "selected" in attr_map:
                self._in_selected_option = True
                val = (attr_map.get("value") or "").strip()
                if re.match(r"^20\d{2}$", val):
                    self._selected_year = int(val)
        elif t == "table":
            tbl = []
            self._table_stack.append(tbl)
            self.tables.append(tbl)
        elif t == "tr" and self._table_stack:
            self._in_tr = True
            self._current_row = []
        elif t in ("td", "th") and self._in_tr:
            self._in_cell = True
            self._current_cell_parts = []
            self._current_cell_links = []
        elif t == "br" and self._in_cell:
            self._current_cell_parts.append("\n")
        elif t == "a" and self._in_cell:
            href = (attr_map.get("href") or "").strip()
            if href and (href.startswith("http://") or href.startswith("https://")):
                self._current_cell_links.append(href)

    def handle_endtag(self, tag):
        t = tag.lower()
        if t == "select":
            self._in_year_select = False
            self._in_selected_option = False
        elif t == "option":
            self._in_selected_option = False
        elif t in ("td", "th") and self._in_cell:
            raw_text = "".join(self._current_cell_parts)
            lines = [re.sub(r"\s+", " ", ln).strip() for ln in raw_text.splitlines()]
            lines = [ln for ln in lines if ln]
            if self._current_row is not None:
                self._current_row.append({
                    "text": "\n".join(lines),
                    "lines": lines,
                    "links": list(self._current_cell_links),
                })
            self._in_cell = False
            self._current_cell_parts = []
            self._current_cell_links = []
        elif t == "tr" and self._in_tr:
            if self._table_stack and self._current_row is not None:
                self._table_stack[-1].append(self._current_row)
            self._in_tr = False
            self._current_row = None
        elif t == "table" and self._table_stack:
            self._table_stack.pop()

    def handle_data(self, data):
        if self._in_selected_option and self._selected_year is None:
            m = re.search(r"(20\d{2})", data)
            if m:
                self._selected_year = int(m.group(1))
        if self._in_cell:
            self._current_cell_parts.append(data)
        self._all_text_parts.append(data)


def _extract_safe_student_meta(full_text):
    """Extract only safe non-sensitive display identifiers (roll number / campus)."""
    roll = ""
    m_roll = re.search(r"\b([A-Z]{2}\d{6})\b", full_text)
    if m_roll:
        roll = m_roll.group(1)
    campus = ""
    m_campus = re.search(r"(FU-(?:Hòa Lạc|Hồ Chí Minh|Đà Nẵng|Cần Thơ|Quy Nhơn|HL|HCM|DN|CT|QN))", full_text, re.I)
    if m_campus:
        campus = sanitize_text(m_campus.group(1), 40)
    return {"rollNumber": roll, "campus": campus}


def _parse_fap_cell_session(cell, iso_date, slot_num):
    text = cell.get("text", "").strip()
    if not text or text in ("-", "—", "N/A"):
        return None

    # Typical FAP cell format:
    #   PEN301-
    #   at 327 (attended)
    #   (10:30-12:00)
    # or:
    #   AIF101 - View Materials
    #   at Hall A
    #   (Not yet)
    code_match = re.search(r"\b([A-Z]{2,5}\d{3}[A-Z]?)\b", text)
    if not code_match:
        return None
    code = code_match.group(1).upper()

    room = ""
    m_room = re.search(r"\bat\s+([^\n\(\)]+)", text, re.I)
    if m_room:
        room = sanitize_text(m_room.group(1), 60)

    attendance = "not_yet"
    lower = text.lower()
    if "(attended)" in lower or "present" in lower:
        attendance = "attended"
    elif "(absent)" in lower:
        attendance = "absent"

    start_time = ""
    end_time = ""
    m_time = re.search(r"\((\d{1,2}:\d{2})\s*[-–]\s*(\d{1,2}:\d{2})\)", text)
    if m_time:
        start_time = m_time.group(1).zfill(5)
        end_time = m_time.group(2).zfill(5)

    lecturer = ""
    m_lec = re.search(r"(?:Lecturer|GV|Instructor)\s*:\s*([^\n\(\)]+)", text, re.I)
    if m_lec:
        lecturer = sanitize_text(m_lec.group(1), 60)

    meet_url = ""
    for href in cell.get("links") or []:
        if any(dom in href.lower() for dom in ("meet.google.com", "edunext.fpt.edu.vn", "zoom.us", "teams.microsoft.com")):
            meet_url = href[:200]
            break

    fap_key = f"fap:{code}:{iso_date}:s{slot_num}"
    return {
        "fapKey": fap_key,
        "code": code,
        "name": code,
        "date": iso_date,
        "slot": slot_num,
        "room": room,
        "lecturer": lecturer,
        "attendance": attendance,
        "startTime": start_time,
        "endTime": end_time,
        "meetUrl": meet_url,
    }


def is_cloudflare_challenge(html_text):
    """Return True if HTML is a Cloudflare Turnstile / security challenge page."""
    if not html_text or not isinstance(html_text, str):
        return False
    low = html_text.lower()
    return any(marker in low for marker in (
        "cf-turnstile",
        "cf-turnstile-response",
        "performing security verification",
        "<title>just a moment...</title>",
    ))


def parse_fap_weekly_html(html_text, fallback_year=None):
    """
    Parse real HTML from https://fap.fpt.edu.vn/Report/ScheduleOfWeek.aspx.
    Returns: {"sessions": [...], "weekDates": [...], "student": {...}, "warnings": [...]}
    """
    if not html_text or not isinstance(html_text, str):
        return {"sessions": [], "weekDates": [], "student": {}, "warnings": ["HTML trống."]}

    if is_cloudflare_challenge(html_text):
        return {
            "sessions": [],
            "weekDates": [],
            "student": {},
            "warnings": ["FAP đang yêu cầu xác minh bảo mật Cloudflare. Vui lòng mở FAP trên trình duyệt và xác minh trước."],
        }

    parser = _SimpleTableParser()
    parser.feed(html_text)
    full_text = " ".join(parser._all_text_parts)
    year = int(fallback_year or parser._selected_year or datetime.now(timezone.utc).year)
    student = _extract_safe_student_meta(full_text)

    sessions = []
    week_dates = []
    warnings = []

    for tbl in parser.tables:
        if len(tbl) < 3:
            continue
        # Locate date header row containing 7 dd/mm cells (Mon..Sun)
        date_row_idx = -1
        detected_dates = []
        for idx, row in enumerate(tbl[:4]):
            dm_hits = []
            for cell in row:
                m = re.search(r"\b(\d{1,2}/\d{1,2}(?:/\d{4})?)\b", cell["text"])
                if m:
                    iso = _normalize_iso_date(m.group(1), fallback_year=year)
                    if iso:
                        dm_hits.append(iso)
            if len(dm_hits) >= 5:
                date_row_idx = idx
                detected_dates = dm_hits[:7]
                break

        if date_row_idx < 0 or not detected_dates:
            continue

        week_dates = detected_dates
        for row in tbl[date_row_idx + 1:]:
            if len(row) < 2:
                continue
            first_txt = row[0]["text"]
            m_slot = re.search(r"Slot\s*(\d)", first_txt, re.I)
            if not m_slot:
                continue
            slot_num = int(m_slot.group(1))
            if not (1 <= slot_num <= 8):
                continue
            for col_i, iso_d in enumerate(detected_dates):
                cell_idx = col_i + 1
                if cell_idx >= len(row):
                    break
                parsed_sess = _parse_fap_cell_session(row[cell_idx], iso_d, slot_num)
                if parsed_sess:
                    sessions.append(parsed_sess)

    if not week_dates:
        warnings.append("Không tìm thấy bảng lịch học tuần hợp lệ trong HTML FAP.")

    return {
        "sessions": sessions,
        "weekDates": week_dates,
        "student": student,
        "warnings": warnings,
    }


def parse_fap_exams_html(html_text, fallback_year=None):
    """
    Parse real HTML from https://fap.fpt.edu.vn/Exam/ScheduleExams.aspx.
    Returns: {"exams": [...], "warnings": [...]}
    """
    if not html_text or not isinstance(html_text, str):
        return {"exams": [], "warnings": []}

    parser = _SimpleTableParser()
    parser.feed(html_text)
    year = int(fallback_year or parser._selected_year or datetime.now(timezone.utc).year)
    exams = []

    for tbl in parser.tables:
        if len(tbl) < 2:
            continue
        header_row = [c["text"].lower() for c in tbl[0]]
        joined_h = " ".join(header_row)
        if not ("subject" in joined_h and "date" in joined_h):
            continue

        def _col_idx(*keywords):
            for i, h in enumerate(header_row):
                if any(k in h for k in keywords):
                    return i
            return -1

        i_code = _col_idx("subject code", "code")
        i_name = _col_idx("subject name", "subject")
        i_date = _col_idx("date")
        i_room = _col_idx("room")
        i_time = _col_idx("time")
        i_form = _col_idx("exam form", "form", "type")

        for row in tbl[1:]:
            if len(row) < 3:
                continue
            code = sanitize_text(row[i_code]["text"], 24).upper() if 0 <= i_code < len(row) else ""
            name = sanitize_text(row[i_name]["text"], 120) if 0 <= i_name < len(row) else code
            raw_d = row[i_date]["text"] if 0 <= i_date < len(row) else ""
            iso_d = _normalize_iso_date(raw_d, fallback_year=year)
            if not iso_d or (not code and not name):
                continue
            room = sanitize_text(row[i_room]["text"], 60) if 0 <= i_room < len(row) else ""
            raw_t = sanitize_text(row[i_time]["text"], 40) if 0 <= i_time < len(row) else "08:00"
            m_t = re.search(r"(\d{1,2}:\d{2})", raw_t)
            start_t = m_t.group(1).zfill(5) if m_t else "08:00"
            exam_form = sanitize_text(row[i_form]["text"], 60) if 0 <= i_form < len(row) else ""
            fap_exam_key = f"fap_exam:{code or name}:{iso_d}:{start_t}"
            exams.append({
                "fapExamKey": fap_exam_key,
                "code": code,
                "subjectName": f"{name} ({code})" if code and code not in name else (name or code),
                "date": iso_d,
                "time": start_t,
                "room": room,
                "seat": exam_form,
                "notes": f"Đồng bộ từ FAP ({raw_t})" if raw_t else "Đồng bộ từ FAP",
                "durationMin": 90,
            })

    return {"exams": exams, "warnings": []}


def validate_fap_payload(payload):
    """
    Validate and sanitize a structured FAP sync payload coming from the
    Authorized Browser Extension or HTML parser.
    """
    if not isinstance(payload, dict):
        return None, "Payload đồng bộ FAP phải là đối tượng JSON hợp lệ."

    raw_sessions = payload.get("sessions")
    raw_exams = payload.get("exams")
    if raw_sessions is None:
        raw_sessions = []
    if raw_exams is None:
        raw_exams = []
    if not isinstance(raw_sessions, list) or not isinstance(raw_exams, list):
        return None, "Danh sách buổi học hoặc lịch thi FAP không đúng định dạng."

    valid_sessions = []
    seen_skeys = set()
    for item in raw_sessions:
        if not isinstance(item, dict):
            continue
        code = sanitize_text(item.get("code"), 24).upper()
        name = sanitize_text(item.get("name") or code, 100)
        iso_d = _normalize_iso_date(item.get("date"))
        try:
            slot = int(item.get("slot") or 0)
        except (TypeError, ValueError):
            slot = 0
        if not code or not iso_d or not (1 <= slot <= 8):
            continue
        fap_key = sanitize_text(item.get("fapKey") or f"fap:{code}:{iso_d}:s{slot}", 120)
        if fap_key in seen_skeys:
            continue
        seen_skeys.add(fap_key)
        att = sanitize_text(item.get("attendance") or "not_yet", 20).lower()
        if att not in ("attended", "absent", "not_yet"):
            att = "not_yet"
        valid_sessions.append({
            "fapKey": fap_key,
            "code": code,
            "name": name or code,
            "date": iso_d,
            "slot": slot,
            "room": sanitize_text(item.get("room"), 60),
            "lecturer": sanitize_text(item.get("lecturer"), 60),
            "attendance": att,
            "meetUrl": sanitize_text(item.get("meetUrl"), 200),
            "startTime": sanitize_text(item.get("startTime"), 10),
            "endTime": sanitize_text(item.get("endTime"), 10),
        })

    valid_exams = []
    seen_ekeys = set()
    for ex in raw_exams:
        if not isinstance(ex, dict):
            continue
        subj_name = sanitize_text(ex.get("subjectName") or ex.get("code"), 120)
        iso_d = _normalize_iso_date(ex.get("date"))
        raw_t = sanitize_text(ex.get("time") or "08:00", 16)
        m_t = re.search(r"(\d{1,2}:\d{2})", raw_t)
        ex_time = m_t.group(1).zfill(5) if m_t else "08:00"
        if not subj_name or not iso_d:
            continue
        ekey = sanitize_text(ex.get("fapExamKey") or f"fap_exam:{subj_name}:{iso_d}:{ex_time}", 120)
        if ekey in seen_ekeys:
            continue
        seen_ekeys.add(ekey)
        valid_exams.append({
            "fapExamKey": ekey,
            "code": sanitize_text(ex.get("code"), 24).upper(),
            "subjectName": subj_name,
            "date": iso_d,
            "time": ex_time,
            "room": sanitize_text(ex.get("room"), 60),
            "seat": sanitize_text(ex.get("seat"), 60),
            "notes": sanitize_text(ex.get("notes"), 180),
            "durationMin": max(15, min(360, int(ex.get("durationMin") or 90))),
        })

    raw_student = payload.get("student") if isinstance(payload.get("student"), dict) else {}
    safe_student = {
        "rollNumber": sanitize_text(raw_student.get("rollNumber"), 32).upper(),
        "campus": sanitize_text(raw_student.get("campus"), 48),
        "displayLabel": sanitize_text(raw_student.get("displayLabel"), 80),
    }

    synced_dates = sorted({s["date"] for s in valid_sessions})
    raw_window = payload.get("syncedWindow") if isinstance(payload.get("syncedWindow"), dict) else {}
    window_from = _normalize_iso_date(raw_window.get("from")) or (synced_dates[0] if synced_dates else "")
    window_to = _normalize_iso_date(raw_window.get("to")) or (synced_dates[-1] if synced_dates else "")

    return {
        "sessions": valid_sessions,
        "exams": valid_exams,
        "student": safe_student,
        "syncedWindow": {"from": window_from, "to": window_to},
        "trigger": sanitize_text(payload.get("trigger") or "manual", 24),
    }, None


def _stable_id(prefix, key_str):
    digest = hashlib.sha256(key_str.encode("utf-8")).hexdigest()[:10]
    return f"{prefix}_{digest}"


def _pick_distinct_color(existing_subjects):
    used = {str(s.get("color") or "").lower() for s in existing_subjects}
    for c in FAP_PALETTE:
        if c.lower() not in used:
            return c
    return FAP_PALETTE[len(existing_subjects) % len(FAP_PALETTE)]


def merge_fap_sync_into_snapshot(snapshot, validated_payload, conflict_policy="preserve_user_edits"):
    """
    Conflict-safe, idempotent merge of validated FAP sessions & exams into a TKB snapshot.

    Guarantees:
    1. All user-created subjects/rules/exams (source != 'fap') are NEVER modified or deleted.
    2. Re-syncing identical FAP data is 100% idempotent (0 duplicates, 0 churn).
    3. When a user manually customized a FAP-synced record and `conflict_policy == 'preserve_user_edits'`,
       their custom color/notes/room override is preserved and counted under `conflictsPreserved`.
    4. FAP sessions dropped within the synced date window are removed cleanly.
    """
    now_str = utc_now_iso()
    snap = snapshot if isinstance(snapshot, dict) else {}
    subjects = [dict(s) for s in (snap.get("subjects") or []) if isinstance(s, dict)]
    rules = [dict(r) for r in (snap.get("rules") or []) if isinstance(r, dict)]
    tasks = [dict(t) for t in (snap.get("tasks") or []) if isinstance(t, dict)]
    exams = [dict(e) for e in (snap.get("exams") or []) if isinstance(e, dict)]
    settings = dict(snap.get("settings") or {})

    stats = {
        "coursesAdded": 0,
        "sessionsAdded": 0,
        "sessionsUpdated": 0,
        "sessionsRemoved": 0,
        "sessionsUnchanged": 0,
        "examsAdded": 0,
        "examsUpdated": 0,
        "conflictsPreserved": 0,
    }

    # Index existing subjects by uppercase code (prefer FAP-tagged match first, then existing user course)
    def find_or_create_subject(code, name, lecturer):
        code_u = code.upper()
        for s in subjects:
            if str(s.get("code") or "").upper() == code_u and s.get("source") == "fap":
                return s
        for s in subjects:
            if str(s.get("code") or "").upper() == code_u:
                return s
        cid = _stable_id("fapc", code_u)
        new_subj = {
            "id": cid,
            "courseId": cid,
            "name": name or code_u,
            "code": code_u,
            "color": _pick_distinct_color(subjects),
            "lecturer": lecturer or "",
            "source": "fap",
            "fapSyncedAt": now_str,
        }
        subjects.append(new_subj)
        stats["coursesAdded"] += 1
        return new_subj

    # Map existing FAP rules by fapKey
    existing_fap_rules = {
        r.get("fapKey"): r
        for r in rules
        if r.get("source") == "fap" and r.get("fapKey")
    }
    incoming_keys = set()

    for sess in validated_payload["sessions"]:
        fap_key = sess["fapKey"]
        incoming_keys.add(fap_key)
        sub = find_or_create_subject(sess["code"], sess["name"], sess["lecturer"])
        iso_d = sess["date"]
        wd = _weekday_1_to_7(iso_d)
        slot = sess["slot"]

        existing = existing_fap_rules.get(fap_key)
        if existing:
            user_edited = set(existing.get("userEditedFields") or [])
            changed = False
            if existing.get("room", "") != sess["room"]:
                if conflict_policy == "preserve_user_edits" and "room" in user_edited:
                    stats["conflictsPreserved"] += 1
                else:
                    existing["room"] = sess["room"]
                    changed = True
            if sess["lecturer"] and existing.get("lecturer", "") != sess["lecturer"]:
                if conflict_policy == "preserve_user_edits" and "lecturer" in user_edited:
                    stats["conflictsPreserved"] += 1
                else:
                    existing["lecturer"] = sess["lecturer"]
                    changed = True
            if existing.get("fapAttendance", "") != sess["attendance"]:
                existing["fapAttendance"] = sess["attendance"]
                changed = True
            if sess["meetUrl"] and existing.get("fapMeetUrl", "") != sess["meetUrl"]:
                existing["fapMeetUrl"] = sess["meetUrl"]
                changed = True
            existing["fapSyncedAt"] = now_str
            if changed:
                stats["sessionsUpdated"] += 1
            else:
                stats["sessionsUnchanged"] += 1
        else:
            # Avoid duplicating an existing user-created rule at the exact same course+date+slot
            already_covered_by_user = False
            for r in rules:
                if r.get("source") == "fap":
                    continue
                if r.get("sid") == sub["id"] and int(r.get("wd") or 0) == wd and int(r.get("slot") or 0) == slot:
                    r_from = r.get("from") or ""
                    r_to = r.get("to") or ""
                    if (not r_from or r_from <= iso_d) and (not r_to or r_to >= iso_d):
                        already_covered_by_user = True
                        break
            if already_covered_by_user:
                stats["conflictsPreserved"] += 1
                continue

            new_rule = {
                "id": _stable_id("fapr", fap_key),
                "sid": sub["id"],
                "courseId": sub.get("courseId") or sub["id"],
                "wd": wd,
                "slot": slot,
                "room": sess["room"],
                "lecturer": sess["lecturer"],
                "notes": "",
                "from": iso_d,
                "to": iso_d,
                "skip": [],
                "moved": {},
                "src": "fap-auto",
                "source": "fap",
                "fapKey": fap_key,
                "fapAttendance": sess["attendance"],
                "fapMeetUrl": sess["meetUrl"],
                "fapSyncedAt": now_str,
            }
            rules.append(new_rule)
            stats["sessionsAdded"] += 1

    # Remove stale FAP rules inside the synced date window that no longer exist on FAP
    win = validated_payload.get("syncedWindow") or {}
    w_from = win.get("from") or ""
    w_to = win.get("to") or ""
    if w_from and w_to:
        kept_rules = []
        for r in rules:
            if (
                r.get("source") == "fap"
                and r.get("fapKey")
                and r.get("from")
                and r.get("from") == r.get("to")
                and w_from <= r["from"] <= w_to
                and r["fapKey"] not in incoming_keys
            ):
                stats["sessionsRemoved"] += 1
                continue
            kept_rules.append(r)
        rules = kept_rules

    # Merge FAP Exams cleanly without touching user-created exams
    existing_fap_exams = {
        e.get("fapExamKey"): e
        for e in exams
        if e.get("source") == "fap" and e.get("fapExamKey")
    }
    for ex in validated_payload["exams"]:
        ekey = ex["fapExamKey"]
        cur = existing_fap_exams.get(ekey)
        if cur:
            changed = False
            for fld in ("subjectName", "date", "time", "room", "seat", "notes"):
                if cur.get(fld, "") != ex.get(fld, ""):
                    cur[fld] = ex.get(fld, "")
                    changed = True
            cur["fapSyncedAt"] = now_str
            if changed:
                stats["examsUpdated"] += 1
        else:
            exams.append({
                "id": _stable_id("fape", ekey),
                "subjectName": ex["subjectName"],
                "sid": "",
                "courseId": "",
                "date": ex["date"],
                "time": ex["time"],
                "durationMin": ex["durationMin"],
                "room": ex["room"],
                "seat": ex["seat"],
                "notes": ex["notes"],
                "reminderOffsets": [1440, 120, 30],
                "source": "fap",
                "fapExamKey": ekey,
                "fapSyncedAt": now_str,
            })
            stats["examsAdded"] += 1

    merged_snap = {
        **snap,
        "v": max(4, int(snap.get("v") or 4)),
        "subjects": subjects,
        "rules": rules,
        "tasks": tasks,
        "exams": exams,
        "personalEvents": snap.get("personalEvents") if isinstance(snap.get("personalEvents"), list) else [],
        "settings": settings,
    }
    return merged_snap, stats
