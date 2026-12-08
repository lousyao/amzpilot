/* ============================ 运行日志面板 ============================ */

const logState = {
  es: null,          // EventSource
  entries: [],       // 内存中的日志条目（上限与后端一致）
  max: 2000,
  connected: false,
};

/** 打开日志页。 */
async function loadLogs() {
  const grid = $('#card-grid');
  const toolbar = $('#log-toolbar');
  if (toolbar) toolbar.style.display = '';
  $('#filterbar').style.display = 'none';
  $('#statbar').style.display = 'none';
  $('#browser-bar').style.display = 'none';
  $('#watch-toolbar').style.display = 'none';
  $('#browser-wrap')?.classList.remove('show');
  grid.style.display = '';

  grid.innerHTML = `<div class="log-panel" id="log-panel">
    <div class="log-empty">正在连接日志流…</div>
  </div>`;

  // 拉历史
  try {
    const res = await api('/logging/recent?limit=300');
    logState.entries = (res.data || []).map(normalizeLog);
  } catch (e) {
    logState.entries = [];
  }
  renderLogs();

  // 订阅实时流
  connectLogStream();
}

/** 归一化日志条目。 */
function normalizeLog(e) {
  return {
    ts: e.ts || '',
    time: e.time || (e.ts ? String(e.ts).slice(11, 19) : ''),
    level: e.level || 'INFO',
    message: e.message || '',
    source: e.source || '',
  };
}

/** 建立 SSE 连接。 */
function connectLogStream() {
  disconnectLogStream();
  // 🔴 EventSource 不能自定义请求头，只能把令牌放在 URL 上
  //    （与成熟实现的做法一致：SSE 走独立的 token 校验）。
  const token = state.token || '';
  const es = new EventSource(`/api/v1/logging?limit=0${token ? '&token=' + encodeURIComponent(token) : ''}`);
  logState.es = es;

  es.onopen = () => {
    logState.connected = true;
    updateLogStatus();
  };
  es.onmessage = (ev) => {
    try {
      const entry = normalizeLog(JSON.parse(ev.data));
      logState.entries.push(entry);
      if (logState.entries.length > logState.max) {
        logState.entries.splice(0, logState.entries.length - logState.max);
      }
      renderLogs(true);
    } catch (e) { /* 忽略坏数据 */ }
  };
  es.onerror = () => {
    logState.connected = false;
    updateLogStatus();
    // EventSource 会自动重连，这里只更新状态
  };
}

/** 断开 SSE。 */
function disconnectLogStream() {
  if (logState.es) {
    try { logState.es.close(); } catch (e) { /* 忽略 */ }
    logState.es = null;
  }
  logState.connected = false;
  updateLogStatus();
}

/** 更新连接状态显示。 */
function updateLogStatus() {
  const el = $('#log-status');
  if (!el) return;
  el.textContent = logState.connected ? '● 实时连接中' : '○ 未连接';
  el.style.color = logState.connected ? 'var(--success)' : 'var(--text-muted)';
}

/** 渲染日志（按级别/关键字过滤）。 */
function renderLogs(appendOnly = false) {
  const panel = $('#log-panel');
  if (!panel) return;

  const level = $('#log-level-filter')?.value || '';
  const keyword = ($('#log-keyword')?.value || '').trim().toLowerCase();
  const follow = $('#log-follow')?.checked !== false;

  const filtered = logState.entries.filter((e) => {
    if (level && e.level !== level) return false;
    if (keyword && !e.message.toLowerCase().includes(keyword)) return false;
    return true;
  });

  if (!filtered.length) {
    panel.innerHTML = `<div class="log-empty">${
      logState.entries.length ? '没有匹配的日志' : '暂无日志'
    }</div>`;
    return;
  }

  const html = filtered
    .map((e) => `<div class="log-line lv-${esc(e.level.toLowerCase())}">
      <span class="lt">${esc(e.time)}</span>
      <span class="lv">${esc(e.level)}</span>
      <span class="lm">${esc(e.message)}</span>
    </div>`)
    .join('');

  if (appendOnly) {
    // 追加模式：只加新增的，避免全量重绘（长日志会卡）
    const existing = panel.querySelectorAll('.log-line');
    const delta = filtered.length - existing.length;
    if (delta > 0 && existing.length > 0) {
      const tmp = document.createElement('div');
      tmp.innerHTML = html;
      const all = tmp.children;
      for (let i = existing.length; i < all.length; i++) {
        panel.appendChild(all[i]);
      }
      while (panel.querySelectorAll('.log-line').length > logState.max) {
        panel.removeChild(panel.querySelector('.log-line'));
      }
    } else {
      panel.innerHTML = html;
    }
  } else {
    panel.innerHTML = html;
  }

  if (follow) {
    panel.scrollTop = panel.scrollHeight;
  }
}

/** 复制全部日志（当前过滤后的）。 */
function copyLogs() {
  const level = $('#log-level-filter')?.value || '';
  const keyword = ($('#log-keyword')?.value || '').trim().toLowerCase();
  const text = logState.entries
    .filter((e) => {
      if (level && e.level !== level) return false;
      if (keyword && !e.message.toLowerCase().includes(keyword)) return false;
      return true;
    })
    .map((e) => `[${e.time}] [${e.level}] ${e.message}`)
    .join('\n');

  if (!text) { toast('没有可复制的日志', 'warn'); return; }
  navigator.clipboard.writeText(text).then(
    () => toast(`已复制 ${logState.entries.length} 条日志`, 'success'),
    () => toast('复制失败，请手动选择', 'error')
  );
}

/** 清空日志。 */
async function clearLogs() {
  try {
    await api('/logging/clear', { method: 'POST' });
    logState.entries = [];
    renderLogs();
    toast('日志已清空', 'success');
  } catch (e) {
    toast('清空失败：' + e.message, 'error');
  }
}
