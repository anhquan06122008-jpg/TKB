/* ==========================================================================
   QLHT FAP Auto-Sync Background Service Worker (Manifest V3)
   Uses ONLY the user's real authenticated browser session on fap.fpt.edu.vn.
   Strictly read-only. Zero passwords stored. Zero Cloudflare/bot bypass.
   ========================================================================== */

importScripts('fap_parser.js');

const FAP_WEEKLY_URL = 'https://fap.fpt.edu.vn/Report/ScheduleOfWeek.aspx';
const FAP_EXAMS_URL = 'https://fap.fpt.edu.vn/Exam/ScheduleExams.aspx';
const ALARM_NAME = 'qlht_fap_auto_sync';

async function getExtState() {
  const data = await chrome.storage.local.get(['fapState']);
  return data.fapState || {
    status: 'disconnected',
    student: { rollNumber: '', campus: '', displayLabel: '' },
    lastSyncAt: null,
    lastError: '',
    autoSyncEnabled: true,
    autoSyncIntervalMin: 30,
    lastCounts: { sessions: 0, exams: 0 },
    lastPayload: null
  };
}

async function saveExtState(patch) {
  const cur = await getExtState();
  const next = { ...cur, ...patch };
  await chrome.storage.local.set({ fapState: next });
  return next;
}

async function fetchFapText(url, options = {}) {
  const res = await fetch(url, {
    credentials: 'include',
    cache: 'no-store',
    ...options
  });
  const text = await res.text();
  return { status: res.status, ok: res.ok, url: res.url, text };
}

async function runAuthorizedFapSync(trigger = 'manual') {
  const t0 = Date.now();
  await saveExtState({ status: 'syncing', lastError: '' });

  try {
    // 1. Fetch current week schedule using user's existing authenticated browser cookies
    const weekRes = await fetchFapText(FAP_WEEKLY_URL);
    if (weekRes.status === 403 || weekRes.text.includes('cf-turnstile-response')) {
      const msg = 'FAP đang yêu cầu xác minh Cloudflare. Hãy mở fap.fpt.edu.vn trên trình duyệt để xác minh, sau đó bấm Đồng bộ lại.';
      const st = await saveExtState({ status: 'failed', lastError: msg });
      return { ok: false, reason: 'CLOUDFLARE_CHALLENGE', error: msg, state: st };
    }

    const parsedCur = self.QlhtFapParser.parseFapWeeklyHtml(weekRes.text);
    if (!parsedCur.ok) {
      const nextStatus = parsedCur.reason === 'NOT_AUTHENTICATED' ? 'disconnected' : 'failed';
      const st = await saveExtState({ status: nextStatus, lastError: parsedCur.error });
      return { ok: false, reason: parsedCur.reason, error: parsedCur.error, state: st };
    }

    const allSessions = [...parsedCur.sessions];
    const allDates = [...parsedCur.weekDates];
    let student = parsedCur.student || {};

    // 2. Automatically fetch up to 3 upcoming weeks via standard ASP.NET select postback (read-only)
    const pb = self.QlhtFapParser.extractUpcomingWeekPostbackOptions(weekRes.text, 4);
    if (pb.viewState && pb.selectName && pb.nextValues.length) {
      let curHtml = weekRes.text;
      for (const weekVal of pb.nextValues) {
        try {
          const curPb = self.QlhtFapParser.extractUpcomingWeekPostbackOptions(curHtml, 1);
          const form = new URLSearchParams();
          form.set('__EVENTTARGET', pb.selectName);
          form.set('__EVENTARGUMENT', '');
          form.set('__VIEWSTATE', curPb.viewState || pb.viewState);
          if (curPb.viewStateGen || pb.viewStateGen) form.set('__VIEWSTATEGENERATOR', curPb.viewStateGen || pb.viewStateGen);
          if (curPb.eventValidation || pb.eventValidation) form.set('__EVENTVALIDATION', curPb.eventValidation || pb.eventValidation);
          form.set(pb.selectName, weekVal);

          const nextRes = await fetchFapText(FAP_WEEKLY_URL, {
            method: 'POST',
            headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
            body: form.toString()
          });
          if (nextRes.ok) {
            curHtml = nextRes.text;
            const parsedNext = self.QlhtFapParser.parseFapWeeklyHtml(nextRes.text);
            if (parsedNext.ok) {
              allSessions.push(...parsedNext.sessions);
              allDates.push(...parsedNext.weekDates);
              if (!student.rollNumber && parsedNext.student && parsedNext.student.rollNumber) {
                student = parsedNext.student;
              }
            }
          }
        } catch (err) {
          // Non-fatal: continue with already-fetched weeks
        }
      }
    }

    // 3. Fetch Exam Schedule (read-only)
    let exams = [];
    try {
      const exRes = await fetchFapText(FAP_EXAMS_URL);
      if (exRes.ok) {
        const parsedEx = self.QlhtFapParser.parseFapExamsHtml(exRes.text);
        if (parsedEx.ok) exams = parsedEx.exams;
      }
    } catch (err) {
      // Non-fatal if exams page temporarily unavailable
    }

    // Deduplicate sessions by fapKey
    const uniqSessionsMap = new Map();
    for (const s of allSessions) uniqSessionsMap.set(s.fapKey, s);
    const dedupSessions = [...uniqSessionsMap.values()];
    const sortedDates = [...new Set(allDates)].sort();

    const payload = {
      trigger,
      fetchedAt: new Date().toISOString(),
      durationMs: Date.now() - t0,
      student,
      syncedWindow: {
        from: sortedDates[0] || '',
        to: sortedDates[sortedDates.length - 1] || ''
      },
      sessions: dedupSessions,
      exams
    };

    const nextState = await saveExtState({
      status: 'synced',
      student,
      lastSyncAt: payload.fetchedAt,
      lastError: '',
      lastCounts: { sessions: dedupSessions.length, exams: exams.length },
      lastPayload: payload
    });

    // Broadcast updated payload directly to all open QLHT TKB tabs
    await broadcastPayloadToTkbTabs(payload, nextState);
    return { ok: true, payload, state: nextState };
  } catch (err) {
    const msg = 'Lỗi kết nối tới fap.fpt.edu.vn: ' + (err && err.message ? err.message : String(err));
    const st = await saveExtState({ status: 'failed', lastError: msg });
    return { ok: false, reason: 'NETWORK_ERROR', error: msg, state: st };
  }
}

const TKB_TAB_PATTERNS = [
  'https://tkb-taupe.vercel.app/*',
  'https://anhquan06122008-jpg.github.io/*',
  'http://localhost/*',
  'http://127.0.0.1/*'
];

async function injectIntoExistingTabs() {
  if (!chrome.scripting || !chrome.scripting.executeScript) return;
  try {
    const tkbTabs = await chrome.tabs.query({ url: TKB_TAB_PATTERNS });
    for (const tab of tkbTabs) {
      if (!tab.id) continue;
      chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ['tkb_bridge.js'] }).catch(() => {});
    }
    const fapTabs = await chrome.tabs.query({ url: ['https://fap.fpt.edu.vn/*'] });
    for (const tab of fapTabs) {
      if (!tab.id) continue;
      chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ['fap_parser.js', 'fap_watcher.js'] }).catch(() => {});
    }
  } catch (e) {}
}

async function broadcastPayloadToTkbTabs(payload, state) {
  const tabs = await chrome.tabs.query({ url: TKB_TAB_PATTERNS });
  let delivered = 0;
  for (const tab of tabs) {
    try {
      chrome.tabs.sendMessage(tab.id, {
        type: 'QLHT_FAP_SYNC_PAYLOAD',
        payload,
        state: {
          status: state.status,
          student: state.student,
          lastSyncAt: state.lastSyncAt,
          lastError: state.lastError,
          lastCounts: state.lastCounts
        }
      });
      delivered++;
    } catch (e) {}
  }
  return delivered;
}

async function scheduleAutoSyncAlarm() {
  const st = await getExtState();
  await chrome.alarms.clear(ALARM_NAME);
  if (st.autoSyncEnabled) {
    chrome.alarms.create(ALARM_NAME, { periodInMinutes: Math.max(15, Number(st.autoSyncIntervalMin) || 30) });
  }
}

chrome.runtime.onInstalled.addListener(() => {
  scheduleAutoSyncAlarm();
  injectIntoExistingTabs();
});

chrome.runtime.onStartup.addListener(() => {
  scheduleAutoSyncAlarm();
  injectIntoExistingTabs();
});

chrome.alarms.onAlarm.addListener(alarm => {
  if (alarm && alarm.name === ALARM_NAME) {
    runAuthorizedFapSync('auto');
  }
});

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || !msg.type) return false;

  if (msg.type === 'QLHT_FAP_PING') {
    getExtState().then(async st => {
      const pendingPayload = st.pendingDelivery && st.lastPayload ? st.lastPayload : null;
      if (pendingPayload) {
        await saveExtState({ pendingDelivery: false });
      }
      sendResponse({
        ok: true,
        extensionVersion: '1.2.0',
        pendingPayload,
        state: {
          status: st.status,
          student: st.student,
          lastSyncAt: st.lastSyncAt,
          lastError: st.lastError,
          autoSyncEnabled: st.autoSyncEnabled,
          autoSyncIntervalMin: st.autoSyncIntervalMin,
          lastCounts: st.lastCounts
        }
      });
    });
    return true;
  }

  if (msg.type === 'QLHT_FAP_PAGE_CAPTURED' && msg.payload) {
    (async () => {
      const cur = await getExtState();
      const incoming = msg.payload;
      const mergedStudent = {
        ...(cur.student || {}),
        ...(incoming.student && incoming.student.rollNumber ? incoming.student : {})
      };
      const nextCounts = {
        sessions: msg.pageKind === 'weekly' ? (incoming.sessions || []).length : ((cur.lastCounts && cur.lastCounts.sessions) || 0),
        exams: msg.pageKind === 'exams' ? (incoming.exams || []).length : ((cur.lastCounts && cur.lastCounts.exams) || 0)
      };
      const nextState = await saveExtState({
        status: 'synced',
        student: mergedStudent,
        lastSyncAt: incoming.fetchedAt || new Date().toISOString(),
        lastError: '',
        lastCounts: nextCounts,
        lastPayload: incoming,
        pendingDelivery: true
      });
      const deliveredTabs = await broadcastPayloadToTkbTabs(incoming, nextState);
      if (deliveredTabs > 0) {
        await saveExtState({ pendingDelivery: false });
      }
      sendResponse({ ok: true, deliveredTabs, state: nextState });
    })();
    return true;
  }

  if (msg.type === 'QLHT_FAP_TRIGGER_SYNC') {
    runAuthorizedFapSync(msg.trigger || 'manual').then(res => sendResponse(res));
    return true;
  }

  if (msg.type === 'QLHT_FAP_UPDATE_SETTINGS') {
    saveExtState({
      autoSyncEnabled: Boolean(msg.autoSyncEnabled),
      autoSyncIntervalMin: Math.max(15, Number(msg.autoSyncIntervalMin) || 30)
    }).then(async st => {
      await scheduleAutoSyncAlarm();
      sendResponse({ ok: true, state: st });
    });
    return true;
  }

  if (msg.type === 'QLHT_FAP_DISCONNECT') {
    saveExtState({
      status: 'disconnected',
      student: { rollNumber: '', campus: '', displayLabel: '' },
      lastError: '',
      lastPayload: null
    }).then(st => sendResponse({ ok: true, state: st }));
    return true;
  }

  return false;
});
