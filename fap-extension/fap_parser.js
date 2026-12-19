/* ==========================================================================
   QLHT FAP Connector — Deterministic HTML Parser (ScheduleOfWeek & ScheduleExams)
   Pure read-only parser; strips HTML/scripts; zero credential handling.
   ========================================================================== */

(function (global) {
  'use strict';

  function sanitizeText(val, maxLen = 160) {
    return String(val || '')
      .replace(/<[^>]+>/g, ' ')
      .replace(/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/g, '')
      .replace(/\s+/g, ' ')
      .trim()
      .slice(0, maxLen);
  }

  function pad2(n) {
    return String(n).padStart(2, '0');
  }

  function normalizeIsoDate(raw, fallbackYear) {
    const s = sanitizeText(raw, 32);
    if (!s) return '';
    let m = s.match(/^(\d{4})-(\d{2})-(\d{2})$/);
    if (m) return `${m[1]}-${m[2]}-${m[3]}`;
    m = s.match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})$/);
    if (m) return `${m[3]}-${pad2(m[2])}-${pad2(m[1])}`;
    m = s.match(/^(\d{1,2})\/(\d{1,2})$/);
    if (m) return `${fallbackYear || new Date().getFullYear()}-${pad2(m[2])}-${pad2(m[1])}`;
    return '';
  }

  function isCloudflareOrLoginHtml(html) {
    if (!html || typeof html !== 'string') return { blocked: true, reason: 'EMPTY_HTML', message: 'Không nhận được nội dung từ FAP.' };
    if (html.includes('cf-turnstile-response') || html.includes('Performing security verification')) {
      return {
        blocked: true,
        reason: 'CLOUDFLARE_CHALLENGE',
        message: 'FAP đang yêu cầu xác minh bảo mật Cloudflare. Vui lòng mở tab fap.fpt.edu.vn và xác minh trên trình duyệt.'
      };
    }
    if (html.includes('Default.aspx') && (html.includes('ctl00_mainContent_btnLogin') || html.includes('Sign in with Google') || html.includes('Login with FEID'))) {
      return {
        blocked: true,
        reason: 'NOT_AUTHENTICATED',
        message: 'Phiên đăng nhập FAP đã hết hạn hoặc chưa đăng nhập. Vui lòng đăng nhập tại fap.fpt.edu.vn.'
      };
    }
    return { blocked: false };
  }

  function parseHtmlToTablesRegexFallback(html) {
    // Service Worker has no DOMParser, so parse tables cleanly via structured regex
    const tables = [];
    const tblRe = /<table\b[^>]*>([\s\S]*?)<\/table>/gi;
    let tm;
    while ((tm = tblRe.exec(html)) !== null) {
      const rows = [];
      const trRe = /<tr\b[^>]*>([\s\S]*?)<\/tr>/gi;
      let rm;
      while ((rm = trRe.exec(tm[1])) !== null) {
        const cells = [];
        const cellRe = /<(?:td|th)\b[^>]*>([\s\S]*?)<\/(?:td|th)>/gi;
        let cm;
        while ((cm = cellRe.exec(rm[1])) !== null) {
          const inner = cm[1];
          const links = [];
          const hrefRe = /href=["'](https?:\/\/[^"']+)["']/gi;
          let hm;
          while ((hm = hrefRe.exec(inner)) !== null) links.push(hm[1]);
          const plain = inner
            .replace(/<br\s*\/?>/gi, '\n')
            .replace(/<\/p>/gi, '\n')
            .replace(/<[^>]+>/g, ' ')
            .replace(/&nbsp;/gi, ' ')
            .replace(/&amp;/gi, '&')
            .replace(/&lt;/gi, '<')
            .replace(/&gt;/gi, '>')
            .split('\n')
            .map(l => l.replace(/\s+/g, ' ').trim())
            .filter(Boolean)
            .join('\n');
          cells.push({ text: plain, links });
        }
        if (cells.length) rows.push(cells);
      }
      if (rows.length) tables.push(rows);
    }
    return tables;
  }

  function extractSelectedYear(html) {
    const m = html.match(/<select[^>]*year[^>]*>[\s\S]*?<option[^>]*selected[^>]*value=["']?(20\d{2})["']?/i);
    return m ? Number(m[1]) : new Date().getFullYear();
  }

  function extractSafeStudentMeta(html) {
    const plain = sanitizeText(html, 50000);
    const rollMatch = plain.match(/\b([A-Z]{2}\d{6})\b/);
    const campusMatch = plain.match(/(FU-(?:Hòa Lạc|Hồ Chí Minh|Đà Nẵng|Cần Thơ|Quy Nhơn|HL|HCM|DN|CT|QN))/i);
    return {
      rollNumber: rollMatch ? rollMatch[1].toUpperCase() : '',
      campus: campusMatch ? sanitizeText(campusMatch[1], 48) : '',
      displayLabel: rollMatch ? `${rollMatch[1].toUpperCase()}${campusMatch ? ' · ' + campusMatch[1] : ''}` : ''
    };
  }

  function parseFapWeeklyHtml(html, fallbackYear) {
    const gate = isCloudflareOrLoginHtml(html);
    if (gate.blocked) {
      return { ok: false, reason: gate.reason, error: gate.message, sessions: [], weekDates: [], student: {} };
    }
    const year = fallbackYear || extractSelectedYear(html);
    const student = extractSafeStudentMeta(html);
    const tables = parseHtmlToTablesRegexFallback(html);
    const sessions = [];
    let weekDates = [];

    for (const rows of tables) {
      if (rows.length < 3) continue;
      let dateRowIdx = -1;
      let detected = [];
      for (let i = 0; i < Math.min(4, rows.length); i++) {
        const hits = [];
        for (const c of rows[i]) {
          const dm = c.text.match(/\b(\d{1,2}\/\d{1,2}(?:\/\d{4})?)\b/);
          if (dm) {
            const iso = normalizeIsoDate(dm[1], year);
            if (iso) hits.push(iso);
          }
        }
        if (hits.length >= 5) {
          dateRowIdx = i;
          detected = hits.slice(0, 7);
          break;
        }
      }
      if (dateRowIdx < 0) continue;
      weekDates = detected;

      for (let r = dateRowIdx + 1; r < rows.length; r++) {
        const row = rows[r];
        if (row.length < 2) continue;
        const sm = row[0].text.match(/Slot\s*(\d)/i);
        if (!sm) continue;
        const slot = Number(sm[1]);
        if (slot < 1 || slot > 8) continue;

        for (let ci = 0; ci < detected.length; ci++) {
          const cell = row[ci + 1];
          if (!cell || !cell.text || cell.text === '-' || cell.text === '—') continue;
          const codeM = cell.text.match(/\b([A-Z]{2,5}\d{3}[A-Z]?)\b/);
          if (!codeM) continue;
          const code = codeM[1].toUpperCase();
          const roomM = cell.text.match(/\bat\s+([^\n()]+)/i);
          const room = roomM ? sanitizeText(roomM[1], 60) : '';
          const lower = cell.text.toLowerCase();
          let attendance = 'not_yet';
          if (lower.includes('(attended)') || lower.includes('present')) attendance = 'attended';
          else if (lower.includes('(absent)')) attendance = 'absent';
          const timeM = cell.text.match(/\((\d{1,2}:\d{2})\s*[-–]\s*(\d{1,2}:\d{2})\)/);
          const meetUrl = (cell.links || []).find(u => /meet\.google\.com|edunext\.fpt\.edu\.vn|zoom\.us|teams\.microsoft\.com/i.test(u)) || '';

          sessions.push({
            fapKey: `fap:${code}:${detected[ci]}:s${slot}`,
            code,
            name: code,
            date: detected[ci],
            slot,
            room,
            lecturer: '',
            attendance,
            startTime: timeM ? timeM[1].padStart(5, '0') : '',
            endTime: timeM ? timeM[2].padStart(5, '0') : '',
            meetUrl: meetUrl.slice(0, 200)
          });
        }
      }
    }

    return { ok: true, sessions, weekDates, student };
  }

  function parseFapExamsHtml(html, fallbackYear) {
    const gate = isCloudflareOrLoginHtml(html);
    if (gate.blocked) return { ok: false, reason: gate.reason, error: gate.message, exams: [] };
    const year = fallbackYear || extractSelectedYear(html);
    const tables = parseHtmlToTablesRegexFallback(html);
    const exams = [];

    for (const rows of tables) {
      if (rows.length < 2) continue;
      const headers = rows[0].map(c => c.text.toLowerCase());
      const joined = headers.join(' ');
      if (!joined.includes('subject') || !joined.includes('date')) continue;

      const idxOf = (...keys) => headers.findIndex(h => keys.some(k => h.includes(k)));
      const iCode = idxOf('subject code', 'code');
      const iName = idxOf('subject name', 'subject');
      const iDate = idxOf('date');
      const iRoom = idxOf('room');
      const iTime = idxOf('time');
      const iForm = idxOf('exam form', 'form', 'type');

      for (let r = 1; r < rows.length; r++) {
        const row = rows[r];
        if (row.length < 3) continue;
        const code = iCode >= 0 && row[iCode] ? sanitizeText(row[iCode].text, 24).toUpperCase() : '';
        const name = iName >= 0 && row[iName] ? sanitizeText(row[iName].text, 120) : code;
        const isoDate = iDate >= 0 && row[iDate] ? normalizeIsoDate(row[iDate].text, year) : '';
        if (!isoDate || (!code && !name)) continue;
        const room = iRoom >= 0 && row[iRoom] ? sanitizeText(row[iRoom].text, 60) : '';
        const rawTime = iTime >= 0 && row[iTime] ? sanitizeText(row[iTime].text, 40) : '08:00';
        const tm = rawTime.match(/(\d{1,2}:\d{2})/);
        const startTime = tm ? tm[1].padStart(5, '0') : '08:00';
        const seat = iForm >= 0 && row[iForm] ? sanitizeText(row[iForm].text, 60) : '';
        exams.push({
          fapExamKey: `fap_exam:${code || name}:${isoDate}:${startTime}`,
          code,
          subjectName: code && !name.includes(code) ? `${name} (${code})` : (name || code),
          date: isoDate,
          time: startTime,
          room,
          seat,
          notes: rawTime ? `Đồng bộ từ FAP (${rawTime})` : 'Đồng bộ từ FAP',
          durationMin: 90
        });
      }
    }
    return { ok: true, exams };
  }

  function extractUpcomingWeekPostbackOptions(html, maxWeeks = 4) {
    const vs = (html.match(/id="__VIEWSTATE"[^>]*value="([^"]*)"/i) || [])[1] || '';
    const vsg = (html.match(/id="__VIEWSTATEGENERATOR"[^>]*value="([^"]*)"/i) || [])[1] || '';
    const ev = (html.match(/id="__EVENTVALIDATION"[^>]*value="([^"]*)"/i) || [])[1] || '';
    const weekSelectM = html.match(/<select[^>]*name=["']([^"']*drpSelectWeek[^"']*)["'][^>]*>([\s\S]*?)<\/select>/i);
    if (!vs || !weekSelectM) return { viewState: vs, viewStateGen: vsg, eventValidation: ev, selectName: '', nextValues: [] };

    const selectName = weekSelectM[1];
    const optRe = /<option([^>]*)value=["']([^"']+)["'][^>]*>/gi;
    const allOpts = [];
    let selectedIdx = -1;
    let om;
    while ((om = optRe.exec(weekSelectM[2])) !== null) {
      const isSel = /\bselected\b/i.test(om[1]);
      if (isSel) selectedIdx = allOpts.length;
      allOpts.push(om[2]);
    }
    const nextValues = [];
    if (selectedIdx >= 0) {
      for (let i = selectedIdx + 1; i < Math.min(allOpts.length, selectedIdx + maxWeeks); i++) {
        nextValues.push(allOpts[i]);
      }
    }
    return { viewState: vs, viewStateGen: vsg, eventValidation: ev, selectName, nextValues };
  }

  global.QlhtFapParser = {
    parseFapWeeklyHtml,
    parseFapExamsHtml,
    extractUpcomingWeekPostbackOptions,
    isCloudflareOrLoginHtml
  };
})(typeof self !== 'undefined' ? self : window);
