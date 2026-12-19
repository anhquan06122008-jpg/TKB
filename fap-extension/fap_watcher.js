/* ==========================================================================
   QLHT FAP Auto-Watcher (Content Script on fap.fpt.edu.vn)
   Automatically detects timetable / exam tables already rendered in the user's
   authenticated browser tab (Chrome / Edge / Cốc Cốc) and relays them directly
   to QLHT TKB — zero Ctrl+A/C/V, zero clipboard overwrite, zero extra requests.
   ========================================================================== */

(function () {
  'use strict';

  if (!window.QlhtFapParser) return;

  function showSubtleFapToast(message, isError = false) {
    try {
      const existing = document.getElementById('qlht-fap-watcher-toast');
      if (existing) existing.remove();

      const el = document.createElement('div');
      el.id = 'qlht-fap-watcher-toast';
      el.setAttribute('role', 'status');
      el.style.cssText = [
        'position:fixed',
        'right:18px',
        'bottom:18px',
        'z-index:2147483640',
        'display:flex',
        'align-items:center',
        'gap:9px',
        'padding:10px 14px',
        'border-radius:10px',
        'background:#121620',
        'color:#f3f5f8',
        'border:1px solid ' + (isError ? 'rgba(239,68,68,0.55)' : 'rgba(59,130,246,0.45)'),
        'box-shadow:0 12px 28px rgba(0,0,0,0.38)',
        'font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif',
        'font-size:12.5px',
        'font-weight:600',
        'line-height:1.35',
        'cursor:pointer',
        'opacity:0',
        'transform:translateY(8px)',
        'transition:opacity 0.2s ease, transform 0.2s ease'
      ].join(';');

      const dot = document.createElement('span');
      dot.style.cssText = [
        'width:8px',
        'height:8px',
        'border-radius:9999px',
        'flex-shrink:0',
        'background:' + (isError ? '#ef4444' : '#10b981')
      ].join(';');

      const txt = document.createElement('span');
      txt.textContent = message;

      el.appendChild(dot);
      el.appendChild(txt);
      el.title = 'Bấm để đóng thông báo';
      el.addEventListener('click', () => el.remove());

      document.body.appendChild(el);
      requestAnimationFrame(() => {
        el.style.opacity = '1';
        el.style.transform = 'translateY(0)';
      });

      setTimeout(() => {
        if (!el.parentNode) return;
        el.style.opacity = '0';
        el.style.transform = 'translateY(8px)';
        setTimeout(() => { if (el.parentNode) el.remove(); }, 220);
      }, 4600);
    } catch (e) {}
  }

  function captureRenderedFapPage() {
    const path = (window.location.pathname || '').toLowerCase();
    const html = document.documentElement ? document.documentElement.outerHTML : '';
    if (!html) return;

    // 1. Weekly Timetable page (Report/ScheduleOfWeek.aspx)
    if (path.includes('scheduleofweek')) {
      const parsed = window.QlhtFapParser.parseFapWeeklyHtml(html);
      if (!parsed.ok || (!parsed.weekDates.length && !parsed.sessions.length)) return;

      const sortedDates = [...new Set(parsed.weekDates)].sort();
      const payload = {
        trigger: 'auto_watcher',
        fetchedAt: new Date().toISOString(),
        durationMs: 0,
        student: parsed.student || {},
        syncedWindow: {
          from: sortedDates[0] || '',
          to: sortedDates[sortedDates.length - 1] || ''
        },
        sessions: parsed.sessions || [],
        exams: []
      };

      chrome.runtime.sendMessage({
        type: 'QLHT_FAP_PAGE_CAPTURED',
        pageKind: 'weekly',
        payload
      }, (res) => {
        if (chrome.runtime.lastError || !res || !res.ok) return;
        const n = payload.sessions.length;
        const winTxt = payload.syncedWindow.from && payload.syncedWindow.to
          ? ` (${payload.syncedWindow.from.slice(5).split('-').reverse().join('/')}–${payload.syncedWindow.to.slice(5).split('-').reverse().join('/')})`
          : '';
        const delivered = res.deliveredTabs > 0 ? 'đã đẩy thẳng sang tab TKB' : 'đã lưu sẵn, sẽ tự nạp khi mở TKB';
        showSubtleFapToast(`QLHT Auto-Sync: Bắt được ${n} buổi học${winTxt} · ${delivered}`);
      });
      return;
    }

    // 2. Exam Schedule page (Exam/ScheduleExams.aspx)
    if (path.includes('scheduleexams')) {
      const parsed = window.QlhtFapParser.parseFapExamsHtml(html);
      if (!parsed.ok || !parsed.exams.length) return;

      const payload = {
        trigger: 'auto_watcher',
        fetchedAt: new Date().toISOString(),
        durationMs: 0,
        student: {},
        syncedWindow: { from: '', to: '' },
        sessions: [],
        exams: parsed.exams
      };

      chrome.runtime.sendMessage({
        type: 'QLHT_FAP_PAGE_CAPTURED',
        pageKind: 'exams',
        payload
      }, (res) => {
        if (chrome.runtime.lastError || !res || !res.ok) return;
        const delivered = res.deliveredTabs > 0 ? 'đã cập nhật sang tab TKB' : 'sẽ tự nạp khi mở TKB';
        showSubtleFapToast(`QLHT Auto-Sync: Bắt được ${payload.exams.length} lịch thi · ${delivered}`);
      });
    }
  }

  // Run once the rendered FAP table is settled
  if (document.readyState === 'complete') {
    setTimeout(captureRenderedFapPage, 350);
  } else {
    window.addEventListener('load', () => setTimeout(captureRenderedFapPage, 350), { once: true });
  }
})();
