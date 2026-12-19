(function () {
  'use strict';

  const pill = document.getElementById('extStatusPill');
  const studentEl = document.getElementById('extStudent');
  const lastSyncEl = document.getElementById('extLastSync');
  const countsEl = document.getElementById('extCounts');
  const errEl = document.getElementById('extErrorBox');
  const syncBtn = document.getElementById('extSyncNowBtn');

  const LABELS = {
    connected: 'Đã kết nối',
    syncing: 'Đang đồng bộ...',
    synced: 'Đã đồng bộ',
    failed: 'Đồng bộ lỗi',
    disconnected: 'Chưa kết nối'
  };

  function renderState(st) {
    if (!st) return;
    const status = st.status || 'disconnected';
    pill.textContent = LABELS[status] || status;
    pill.className = 'pill ' + status;
    const stu = st.student || {};
    studentEl.textContent = stu.displayLabel || stu.rollNumber || '--';
    lastSyncEl.textContent = st.lastSyncAt ? new Date(st.lastSyncAt).toLocaleString('vi-VN') : 'Chưa đồng bộ';
    const c = st.lastCounts || {};
    countsEl.textContent = `${c.sessions || 0} buổi · ${c.exams || 0} lịch thi`;
    if (st.lastError) {
      errEl.style.display = 'block';
      errEl.textContent = st.lastError;
    } else {
      errEl.style.display = 'none';
    }
    syncBtn.disabled = status === 'syncing';
  }

  chrome.runtime.sendMessage({ type: 'QLHT_FAP_PING' }, (res) => {
    if (res && res.state) renderState(res.state);
  });

  syncBtn.addEventListener('click', () => {
    renderState({ status: 'syncing' });
    chrome.runtime.sendMessage({ type: 'QLHT_FAP_TRIGGER_SYNC', trigger: 'manual' }, (res) => {
      if (res && res.state) renderState(res.state);
      else renderState({ status: 'failed', lastError: 'Không thể kết nối Service Worker của tiện ích.' });
    });
  });

  document.getElementById('extOpenFapBtn').addEventListener('click', () => {
    chrome.tabs.create({ url: 'https://fap.fpt.edu.vn/' });
  });
  document.getElementById('extOpenTkbBtn').addEventListener('click', () => {
    chrome.tabs.create({ url: 'https://tkb-taupe.vercel.app/' });
  });
})();
