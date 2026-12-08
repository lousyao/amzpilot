/* ============================ 内置浏览器 ============================ */

async function loadBrowser() {
  const bar = $('#browser-bar');
  bar.style.display = '';
  $('#statbar').style.display = 'none';
  $('#filterbar').style.display = 'none';
  await loadSiteOptions();

  const wrap = $('#browser-wrap');
  if (!wrap) {
    const el = document.createElement('div');
    el.id = 'browser-wrap';
    el.className = 'browser-wrap';
    el.innerHTML = '<iframe id="browser-frame" class="browser-frame" sandbox="allow-scripts allow-same-origin allow-forms allow-popups"></iframe>';
    $('#content').appendChild(el);
  }
  $('#browser-wrap').classList.add('show');
  $('#card-grid').style.display = 'none';
  $('#empty-state').classList.remove('show');

  try {
    const res = await api('/browser/state');
    const d = res.data || {};
    if (d.url) $('#browser-url').value = d.url;
    updateBrowserHint(d);
  } catch (e) {
    /* 后端未启动浏览器时静默 */
  }
}

function updateBrowserHint(d) {
  const hint = $('#browser-hint');
  if (!hint) return;
  const c = d.category_hint || {};
  if (c.path) {
    hint.textContent = `当前类目：${c.category_name || c.path}（${c.node_id || ''}）`;
  } else {
    hint.textContent = d.title ? d.title.slice(0, 60) : '';
  }
}

/** 站点国家菜单：加载各国站点 + 展开/收起面板。 */
let SITE_LIST = [];

async function loadSiteOptions() {
  try {
    const res = await api('/sites');
    SITE_LIST = res.data || [];
    renderSiteMenu();
  } catch (e) { /* 忽略 */ }
}

function renderSiteMenu() {
  const panel = $('#site-menu-panel');
  const label = $('#site-current');
  if (!panel) return;

  const enabled = SITE_LIST.filter((s) => s.enabled);
  const disabled = SITE_LIST.filter((s) => !s.enabled);
  const current = SITE_LIST.find((s) => s.key === state.siteKey) || enabled[0];
  if (current) {
    state.siteKey = current.key;
    if (label) label.textContent = '🌐 ' + current.name;
  }

  const item = (s) => `<div class="site-menu-item${s.enabled ? '' : ' disabled'}"
      data-site="${esc(s.key)}"${s.enabled ? '' : ' data-off="1"'}>
      <span>${esc(s.name)}</span>
      <span class="${s.enabled ? 'tag-enable' : 'tag-off'}">${s.enabled ? '已启用' : '未启用'}</span>
    </div>`;

  panel.innerHTML =
    `<div class="site-menu-group">已启用</div>` +
    enabled.map(item).join('') +
    (disabled.length
      ? `<div class="site-menu-group">其他站点</div>` + disabled.map(item).join('')
      : '');
}

/** 切换菜单展开。 */
function toggleSiteMenu() {
  const panel = $('#site-menu-panel');
  if (panel) panel.classList.toggle('show');
}

/** 选中某个站点并打开它的榜单首页。 */
async function selectSite(key) {
  state.siteKey = key;
  $('#site-menu-panel')?.classList.remove('show');
  renderSiteMenu();
  await browserHome();
}

/** 打开所选站点的榜单首页。 */
async function browserHome() {
  const key = state.siteKey || 'us';
  try {
    const res = await api(`/sites/${key}/url?path=/gp/new-releases`);
    const url = (res.data || {}).url;
    if (!url) return;
    $('#browser-url').value = url;
    await browserGo();
  } catch (e) {
    toast('打开失败：' + e.message, 'error');
  }
}

async function browserGo() {
  const url = $('#browser-url').value.trim();
  if (!url) return;
  const btn = $('#browser-go');
  btn.disabled = true;
  btn.textContent = '加载中…';
  try {
    const res = await api('/browser/navigate', {
      method: 'POST',
      body: JSON.stringify({ url, wait: 0 }),
    });
    if (!res.success) {
      toast(res.message || '加载失败', 'error');
      return;
    }
    const d = res.data || {};
    if (d.final_url) $('#browser-url').value = d.final_url;
    updateBrowserHint(d);
    // 🔴 人机验证提示：亚马逊把风控挑战页重定向到 /checkpoint/continue。
    //    浏览商品用的是独立浏览器，在这里人工过完验证即可（登录态落盘）。
    if (d.captcha) {
      toast('亚马逊要求人机验证，请在本页完成验证；过后可点「同步登录态」让后台采集也用上', 'warn');
    }
    // 重新加载 iframe 以显示新页面
    const frame = document.getElementById('browser-frame');
    if (frame) frame.src = '/api/v1/browser/view?t=' + Date.now();
  } catch (e) {
    toast('加载失败：' + e.message, 'error');
  } finally {
    btn.disabled = false;
    btn.textContent = '打开';
  }
}

async function browserAddCategory() {
  try {
    const res = await api('/browser/category', {
      method: 'POST',
      body: JSON.stringify({ url: $('#browser-url').value.trim() }),
    });
    toast(res.message || '已添加', res.data && res.data.existed ? 'warn' : 'success');
    // 刷新类目下拉
    await loadCategoryOptions();
  } catch (e) {
    toast(e.message || '添加失败', 'error');
  }
}

/** 把当前浏览页面的商品数据采集入库。
 *
 *  🔴 2026-12-08 新架构：浏览商品与后台采集是两个独立浏览器实例（不共享 cookie），
 *     通过【数据库】互通 —— 浏览时把实时数据（价格/库存/评分）收进库，
 *     榜单页展示的销量等历史指标再从库里算出来。
 */
async function browserCollect() {
  const btn = $('#browser-collect');
  const url = $('#browser-url').value.trim();
  if (!url) { toast('请先打开要采集的页面', 'warn'); return; }
  btn.disabled = true;
  btn.textContent = '采集中…';
  try {
    const res = await api('/browser/collect', {
      method: 'POST',
      body: JSON.stringify({ url, wait: 0 }),
    });
    const d = res.data || {};
    if (!res.success) {
      toast(res.message || '采集失败', d.kind === 'captcha' ? 'warn' : 'error');
      return;
    }
    const kindText = d.kind === 'product' ? '商品详情' : '榜单条目';
    toast(`已采集${kindText} ${d.saved} 条入库`, 'success');
    // 刷新榜单，让新的历史指标生效
    if (state.view === 'ranking') await loadRankings?.();
  } catch (e) {
    toast(e.message || '采集失败', 'error');
  } finally {
    btn.disabled = false;
    btn.textContent = '采集入库';
  }
}

/** 把本浏览器的登录态同步给后台采集实例。
 *
 *  🔴 两个浏览器实例刻意不共享 cookie（人工浏览不干扰无人值守采集），
 *     但亚马逊的人机验证是账号/IP 级的 —— 人工过完验证后可以显式同步。
 */
async function browserSyncLogin() {
  const btn = $('#browser-sync');
  btn.disabled = true;
  btn.textContent = '同步中…';
  try {
    const res = await api('/browser/sync-login', { method: 'POST' });
    toast(res.message || '同步完成', res.success ? 'success' : 'error');
  } catch (e) {
    toast(e.message || '同步失败', 'error');
  } finally {
    btn.disabled = false;
    btn.textContent = '同步登录态';
  }
}

async function loadCategoryOptions() {
  try {
    const res = await api('/categories');
    const cats = res.data || [];
    const sel = $('#f-category');
    const cur = sel.value;
    sel.innerHTML = '<option value="">全部类目</option>';
    cats.forEach((c) => {
      const opt = document.createElement('option');
      opt.value = c.id;
      opt.textContent = c.name || c.id;
      sel.appendChild(opt);
    });
    sel.value = cur;
  } catch (e) { /* 忽略 */ }
}

/* ============================ 仪表盘 ============================ */

/** 仪表盘占位：等基础功能齐了再实现统计。 */
async function loadDashboard() {
  const grid = $('#card-grid');
  grid.style.display = '';
  const toolbar = $('#watch-toolbar');
  if (toolbar) toolbar.style.display = 'none';
  $('#empty-state').classList.remove('show');

  grid.innerHTML = `<div class="dash-placeholder">
    <div class="ph-icon">▤</div>
    <div class="ph-title">仪表盘</div>
    <div class="ph-desc">
      这里将汇总选品数据总览：榜单监控进度、选品库状态分布、<br>
      各类目机会分��、优选命中趋势等。<br>
      <span style="color:var(--text-muted)">基础功能就位后再实现。</span>
    </div>
  </div>`;
}

/* ============================ 选品库 ============================ */

async function loadWatchlist() {
  showLoading(true);
  try {
    const status = $('#watch-status') ? $('#watch-status').value : '';
    const source = $('#watch-source') ? $('#watch-source').value : '';
    const keyword = $('#watch-keyword') ? $('#watch-keyword').value.trim() : '';
    const params = new URLSearchParams();
    if (status) params.set('status', status);
    if (source) params.set('source', source);
    if (keyword) params.set('keyword', keyword);

    const res = await api('/watchlist?' + params.toString());
    const items = res.data || [];
    const stats = res.stats || {};
    renderWatchlist(items, stats);
  } catch (e) {
    toast('加载选品库失败：' + e.message, 'error');
  } finally {
    showLoading(false);
  }
}

function renderWatchlist(items, stats) {
  const grid = $('#card-grid');
  grid.style.display = '';

  const toolbar = $('#watch-toolbar');
  if (toolbar) {
    toolbar.style.display = '';
    const st = $('#watch-stats');
    if (st) {
      st.textContent =
        `共 ${stats.total || 0} 条　新建 ${stats.new || 0}　跟踪中 ${stats.tracking || 0}` +
        `　已入选 ${stats.shortlisted || 0}　已排除 ${stats.rejected || 0}`;
    }
  }

  if (!items.length) {
    grid.innerHTML = `<div class="empty show" style="grid-column:1/-1">
      <div class="empty-icon">★</div>
      <div class="empty-title">选品库还是空的</div>
      <div class="empty-desc">在榜单卡片上点「添加自选」，或在「内置浏览器」里浏览时添加</div>
    </div>`;
    return;
  }

  const statusOptions = [
    ['', '全部状态'], ['new', '新建'], ['tracking', '跟踪中'],
    ['shortlisted', '已入选'], ['rejected', '已排除'],
  ];

  grid.innerHTML = `<div class="watch-grid" style="grid-column:1/-1">${items.map((it) => `
    <div class="watch-card">
      ${it.image_url
        ? `<img src="${esc(it.image_url)}" alt="" loading="lazy"
             onerror="this.style.visibility='hidden'">`
        : '<div style="width:68px;height:68px;background:#fff;border-radius:6px;flex-shrink:0"></div>'}
      <div class="watch-main">
        <div class="watch-title" title="${esc(it.title)}">${esc(it.title || '（无标题）')}</div>
        <div class="watch-meta">
          <span class="status-tag status-${esc(it.status)}">${esc(it.status_label)}</span>
          <span>${esc(it.source_label)}</span>
          ${it.price ? `<span>$${Number(it.price).toFixed(2)}</span>` : ''}
          ${it.rating ? `<span>★${Number(it.rating).toFixed(1)}</span>` : ''}
          ${it.asin ? `<span class="asin-text">${esc(it.asin)}</span>` : ''}
        </div>
        ${it.category_name ? `<div class="asin-text">${esc(it.category_name)}</div>` : ''}
        ${it.comment ? `<div class="asin-text" style="color:var(--text-secondary)">备注：${esc(it.comment)}</div>` : ''}
        <div class="watch-actions">
          ${statusOptions.slice(1).map(([v, label]) =>
            `<button class="btn btn-sm ${it.status === v ? 'btn-watch' : ''}"
               onclick="setWatchStatus(${it.id}, '${v}')">${label}</button>`
          ).join('')}
          ${it.asin ? `<a class="btn btn-sm btn-ghost" target="_blank"
             href="https://www.amazon.com/dp/${esc(it.asin)}">打开</a>` : ''}
          <button class="btn btn-sm btn-ghost" onclick="removeWatch(${it.id})">删除</button>
        </div>
      </div>
    </div>`).join('')}</div>`;
}

async function setWatchStatus(id, status) {
  try {
    const res = await api(`/watchlist/${id}`, {
      method: 'PUT',
      body: JSON.stringify({ status }),
    });
    toast(res.message || '已更新', 'success');
    loadWatchlist();
  } catch (e) {
    toast(e.message || '更新失败', 'error');
  }
}

async function removeWatch(id) {
  if (!confirm('确认从选品库移除？')) return;
  try {
    const res = await api(`/watchlist/${id}`, { method: 'DELETE' });
    toast(res.message || '已删除', 'success');
    loadWatchlist();
  } catch (e) {
    toast(e.message || '删除失败', 'error');
  }
}

/** 把商品加入选品库（卡片与详情抽屉共用）。

  入参是按钮元素 —— 商品信息从 state.items 里按 data-watch-asin 查找，
  避免把 JSON 塞进 HTML 属性导致引号配对失败。
*/
async function addToWatchlist(btn) {
  const asin = btn && btn.dataset ? btn.dataset.watchAsin : '';
  const item = (state.items || []).find((x) => x.asin === asin) || { asin };
  try {
    const res = await api('/watchlist', {
      method: 'POST',
      body: JSON.stringify({
        asin: item.asin || null,
        title: item.title || '',
        source: 'ranking',
        source_url: item.asin ? `https://www.amazon.com/dp/${item.asin}` : '',
        category_name: item.category_name || '',
        category_id: item.category_id || null,
        price: item.price ?? null,
        rating: item.rating ?? null,
        image_url: item.image_url || '',
      }),
    });
    toast(res.message || '已加入选品库', 'success');
    if (btn) {
      btn.textContent = '已添加 ✓';
      btn.classList.add('added');
      btn.disabled = true;
    }
  } catch (e) {
    if (String(e.message).includes('已在选品库')) {
      toast('该商品已在选品库中', 'warn');
      if (btn) {
        btn.textContent = '已添加 ✓';
        btn.classList.add('added');
        btn.disabled = true;
      }
    } else {
      toast(e.message || '添加失败', 'error');
    }
  }
}
