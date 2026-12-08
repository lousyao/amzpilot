/* ==========================================================================
   AmzPilot 选品库 —— 前端逻辑（原生 JS，无构建依赖）
   ========================================================================== */
'use strict';

const API = '/api/v1';

const state = {
  view: 'rankings',
  items: [],
  categories: [],
  rules: {},
  stats: {},
  raw: [],          // 未筛选前的原始列表
  running: false,
  pollTimer: null,
};

/* ============================ 工具 ============================ */

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

async function api(path, options = {}) {
  const res = await fetch(API + path, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  });
  // 🔴 401 = 登录过期 → 直接跳登录页，不弹错误提示
  if (res.status === 401) {
    location.href = '/login';
    throw new Error('登录已过期');
  }
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json()).detail || (await res.json()).message || detail; }
    catch (e) { /* 非 JSON 响应 */ }
    throw new Error(detail);
  }
  const data = await res.json().catch(() => ({ success: true }));
  if (data && data.success === false && data.message) {
    throw new Error(data.message);
  }
  return data;
}

function fmtNum(v) {
  if (v === null || v === undefined || v === '') return '—';
  const n = Number(v);
  if (isNaN(n)) return String(v);
  if (n >= 10000) return (n / 1000).toFixed(1) + 'k';
  if (n >= 1000) return (n / 1000).toFixed(2) + 'k';
  return n.toLocaleString('en-US', { maximumFractionDigits: 2 });
}

function fmtPrice(v) {
  if (v === null || v === undefined) return '—';
  return '$' + Number(v).toFixed(2);
}

function fmtTime(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (isNaN(d)) return String(iso);
  return d.toLocaleString('zh-CN', { hour12: false }).replace(/\//g, '-');
}

function esc(str) {
  return String(str === null || str === undefined ? '' : str)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function toast(msg, type = 'info') {
  const el = document.createElement('div');
  el.className = 'toast ' + type;
  el.textContent = msg;
  $('#toast-wrap').appendChild(el);
  setTimeout(() => {
    el.style.opacity = '0';
    el.style.transition = 'opacity .3s';
    setTimeout(() => el.remove(), 300);
  }, 3200);
}

function trendLabel(t) {
  return { rising: '上升', falling: '下降', stable: '稳定', new: '新上榜' }[t] || '';
}

/* ============================ 视图路由 ============================ */

const VIEWS = {
  rankings: { title: 'New Releases 榜单', desc: 'Amazon 美国站新品榜实时采集', filter: true },
  shortlist: { title: '优选清单', desc: '按筛选规则打分排序后的候选产品', filter: false },
  trends: { title: '走势分析', desc: '排名 / 价格 / 销量历史变化', filter: false },
  categories: { title: '采集类目', desc: '需要实时抓取的 New Releases 子类', filter: false },
  rules: { title: '筛选规则', desc: '配置硬性门槛与加权评分维度', filter: false },
  system: { title: '系统参数', desc: '抓取节奏、风控与调度设置', filter: false },
  runs: { title: '运行记录', desc: '历次采集任务的结果与统计', filter: false },
  dashboard: { title: '仪表盘', desc: '选品数据总览（建设中）', filter: false },
  browser: { title: '浏览商品', desc: '直接浏览亚马逊页面，可把榜单页加入采集', filter: false },
  watchlist: { title: '选品库', desc: '自选商品的跟踪与管理', filter: false },
  account: { title: '我的账户', desc: '账户信息与密码修改', filter: false },
  users: { title: '用户管理', desc: '本地用户账号管理（仅管理员）', filter: false },
};

function switchView(view) {
  state.view = view;
  $$('.nav-item').forEach((el) => el.classList.toggle('active', el.dataset.view === view));
  const meta = VIEWS[view] || VIEWS.rankings;
  $('#page-title').textContent = meta.title;
  $('#page-desc').textContent = meta.desc;
  $('#filterbar').style.display = meta.filter ? '' : 'none';
  $('#statbar').style.display = meta.filter ? '' : 'none';

  // 内置浏览器 / 选品库 的专用区块
  const browserBar = $('#browser-bar');
  const watchBar = $('#watch-toolbar');
  const browserWrap = $('#browser-wrap');
  if (browserBar) browserBar.style.display = view === 'browser' ? '' : 'none';
  if (watchBar) watchBar.style.display = view === 'watchlist' ? '' : 'none';
  if (browserWrap) browserWrap.classList.toggle('show', view === 'browser');
  if (view !== 'browser') {
    $('#card-grid').style.display = '';
    $('#empty-state').classList.remove('show');
  }

  loadView();
}

async function loadView() {
  const v = state.view;
  if (v === 'rankings' || v === 'shortlist') await loadRankings();
  else if (v === 'categories') await loadCategories();
  else if (v === 'rules') await loadRulesForm();
  else if (v === 'system') await loadSystemForm();
  else if (v === 'runs') await loadRuns();
  else if (v === 'trends') await loadTrends();
  else if (v === 'account') await loadAccount();
  else if (v === 'users') await loadUsers();
  else if (v === 'browser') await loadBrowser();
  else if (v === 'watchlist') await loadWatchlist();
  else if (v === 'dashboard') await loadDashboard();
  else if (v === 'logs') await loadLogs();
  else if (typeof disconnectLogStream === 'function') disconnectLogStream();
}

/* ============================ 榜单 ============================ */

async function loadRankings() {
  showLoading(true);
  try {
    const catId = $('#f-category').value;
    // 优选走 /select（带规则打分），榜单走 /rankings
    const path = state.view === 'shortlist'
      ? `/select?category_id=${encodeURIComponent(catId)}&limit=500`
      : `/rankings?category_id=${encodeURIComponent(catId)}&limit=500`;
    const res = await api(path);
    const payload = res.data || res;
    const data = payload.items ? payload : { items: payload };
    state.raw = data.items || [];
    if (data.stats) {
      state.stats = data.stats;
      $('#s-scanned').textContent = data.stats.total_scanned ?? '—';
      $('#s-passed').textContent = data.stats.passed ?? '—';
      $('#s-rejected').textContent = data.stats.rejected ?? '—';
    } else {
      $('#s-scanned').textContent = state.raw.length;
      $('#s-passed').textContent = '—';
      $('#s-rejected').textContent = '—';
    }
    applyFilters();
  } catch (e) {
    toast('加载失败：' + e.message, 'error');
  } finally {
    showLoading(false);
  }
}

/* ============================ 筛选与排序 ============================ */

function applyFilters() {
  const minPrice = parseFloat($('#f-price-min').value);
  const maxPrice = parseFloat($('#f-price-max').value);
  const minRating = parseFloat($('#f-rating').value);
  const minSales = parseFloat($('#f-sales').value);
  const maxDays = parseFloat($('#f-days').value);
  const trend = $('#f-trend').value;
  const search = $('#f-search').value.trim().toLowerCase();
  const sort = $('#f-sort').value;

  let list = state.raw.filter((it) => {
    if (!isNaN(minPrice) && (it.price === null || it.price < minPrice)) return false;
    if (!isNaN(maxPrice) && (it.price === null || it.price > maxPrice)) return false;
    if (!isNaN(minRating) && (it.rating === null || it.rating < minRating)) return false;
    if (!isNaN(minSales) && (it.sales_30d === null || it.sales_30d < minSales)) return false;
    if (!isNaN(maxDays) && maxDays > 0) {
      const d = it.listed_days;
      if (d !== null && d !== undefined && d > maxDays) return false;
    }
    if (trend && (it.trend || 'stable') !== trend) return false;
    if (search) {
      const hay = `${it.title || ''} ${it.brand || ''} ${it.asin || ''}`.toLowerCase();
      if (!hay.includes(search)) return false;
    }
    return true;
  });

  const cmp = {
    score: (a, b) => (b.score ?? -1) - (a.score ?? -1),
    rank: (a, b) => (a.rank ?? 1e6) - (b.rank ?? 1e6),
    sales: (a, b) => (b.sales_30d ?? -1) - (a.sales_30d ?? -1),
    price_asc: (a, b) => (a.price ?? 1e9) - (b.price ?? 1e9),
    price_desc: (a, b) => (b.price ?? -1) - (a.price ?? -1),
    rating: (a, b) => (b.rating ?? -1) - (a.rating ?? -1),
    listed_days: (a, b) => (a.listed_days ?? 1e6) - (b.listed_days ?? 1e6),
  }[sort] || ((a, b) => (a.rank ?? 1e6) - (b.rank ?? 1e6));

  list.sort(cmp);
  state.items = list;
  $('#s-shown').textContent = list.length;
  $('#s-note').textContent = list.length < state.raw.length
    ? `已从 ${state.raw.length} 条中筛出 ${list.length} 条`
    : '';
  renderCards();
}

/* ============================ 渲染卡片 ============================ */

function renderCards() {
  const grid = $('#card-grid');
  const empty = $('#empty-state');

  if (!state.items.length) {
    grid.innerHTML = '';
    empty.classList.add('show');
    $('#empty-title').textContent = state.raw.length ? '没有符合条件的产品' : '暂无数据';
    $('#empty-desc').textContent = state.raw.length
      ? '试试放宽筛选条件'
      : '点击右上角「立即采集」抓取 Amazon New Releases 榜单';
    return;
  }
  empty.classList.remove('show');

  grid.innerHTML = state.items.map((it) => {
    const trend = it.trend || (state.view === 'shortlist' ? '' : 'stable');
    // 🔴 销量来源有三档（2026-12-08）：
    //    plugin    —— 卖家精灵插件的真实销量
    //    estimated —— 无插件时按【评论数增速】从数据库历史反推的估算值
    //    none      —— 历史数据还不够（至少要有两次不同时间的采样）
    const hasSales = it.sales_30d !== null && it.sales_30d !== undefined;
    const src2 = it.sales_source || 'none';
    const sales = hasSales ? fmtNum(it.sales_30d) : '待积累';
    const salesLabel = src2 === 'plugin'
      ? '近30天销量'
      : (src2 === 'estimated' ? '近30天销量（估算）' : '销量（待积累历史）');
    const img = it.image_url
      ? `<img src="${esc(it.image_url)}" alt="${esc(it.title)}" loading="lazy"
            onerror="this.parentElement.innerHTML='<span style=\'color:#999;font-size:11px\'>无图</span>'">`
      : '<span style="color:#999;font-size:11px">无图</span>';

    const bi = [];
    if (it.rating !== null && it.rating !== undefined) {
      bi.push(`<span class="bi"><span class="bi-star">★</span>${Number(it.rating).toFixed(1)}</span>`);
    }
    if (it.reviews !== null && it.reviews !== undefined) {
      bi.push(`<span class="bi"><span class="bi-dot">·</span>${fmtNum(it.reviews)}评</span>`);
    }
    if (it.listed_days !== null && it.listed_days !== undefined) {
      bi.push(`<span class="bi"><span class="bi-dot">·</span>${it.listed_days}天</span>`);
    }
    if (it.fba_fee !== null && it.fba_fee !== undefined) {
      bi.push(`<span class="bi"><span class="bi-dot">·</span>FBA ${fmtPrice(it.fba_fee)}</span>`);
    }
    if (it.gross_margin !== null && it.gross_margin !== undefined) {
      bi.push(`<span class="bi"><span class="bi-dot">·</span>毛利 ${Number(it.gross_margin).toFixed(0)}%</span>`);
    }
    if (!bi.length) {
      bi.push(`<span class="bi" style="color:var(--text-muted)">—</span>`);
    }

    return `
    <div class="card" onclick="openDetail('${esc(it.asin)}')">
      <div class="card-top">
        <span class="rank-badge">#${it.rank ?? '—'}</span>
        ${trend ? `<span class="trend-badge ${esc(trend)}">${trendLabel(trend)}</span>` : ''}
      </div>
      <div class="card-img">${img}</div>
      <div class="card-body">
        <div class="card-title" title="${esc(it.title)}">${esc(it.title || '（无标题）')}</div>
        <div class="key-facts">
          <div class="kf">
            <span class="kf-label">${salesLabel}</span>
            <span class="kf-value sales${hasSales ? '' : ' muted'}">${sales}</span>
          </div>
          <div class="kf">
            <span class="kf-label">单价</span>
            <span class="kf-value price">${fmtPrice(it.price)}</span>
          </div>
        </div>
        <div class="base-info">${bi.join('')}</div>
        <div class="card-foot">
          ${it.score !== null && it.score !== undefined
            ? `<span class="score-chip"><span class="lbl">优选分</span>${Number(it.score).toFixed(1)}</span>`
            : `<span class="asin-text">${esc(it.brand || it.category_name || '')}</span>`}
          <button class="btn btn-sm btn-watch" data-watch-asin="${esc(it.asin)}"
                  onclick="event.stopPropagation();addToWatchlist(this)">添加自选</button>
          <span class="asin-text">${esc(it.asin)}</span>
        </div>
      </div>
    </div>`;
  }).join('');
}

/* ============================ 详情抽屉 ============================ */

async function openDetail(asin) {
  const item = state.items.find((x) => x.asin === asin);
  if (!item) return;
  $('#drawer-title').textContent = item.title ? item.title.slice(0, 40) : '商品详情';
  $('#drawer-body').innerHTML = '<div class="loading show"><div class="spinner"></div></div>';
  $('#drawer-mask').classList.add('show');
  $('#drawer').classList.add('show');

  let trend = null;
  try { trend = (await api(`/trend/${asin}`)).data; } catch (e) { /* 趋势可选 */ }

  const kv = [];
  const add = (label, value, cls = '') => {
    if (value === null || value === undefined || value === '') return;
    kv.push(`<div class="kv"><div class="kv-label">${label}</div><div class="kv-value ${cls}">${value}</div></div>`);
  };
  // 🔴 销量来源标注（2026-12-08）：真实 / 估算 / 待积累
  const _src = item.sales_source || 'none';
  const _salesTag = _src === 'plugin' ? '' : (_src === 'estimated' ? '（估算）' : '（待积累）');
  add('近30天销量' + _salesTag, fmtNum(item.sales_30d), 'sales');
  add('单价', fmtPrice(item.price), 'price');
  add('划线价', fmtPrice(item.list_price));
  add('评分', item.rating !== null ? `★ ${Number(item.rating).toFixed(1)}` : null);
  add('评论数', fmtNum(item.reviews));
  // ---- 浏览采集的实时字段（2026-12-08 新增）----
  add('库存状态', item.availability);
  add('剩余库存', item.stock !== null && item.stock !== undefined
    ? (item.stock > 0 ? `${item.stock} 件` : (item.stock === 0 ? '无货' : '有货'))
    : null);
  add('历史采样次数', item.appearances ? `${item.appearances} 次` : null);
  add('库存变化', item.stock_delta ? `${item.stock_delta > 0 ? '+' : ''}${item.stock_delta}` : null);
  add('首次上架', item.date_first_available);
  add('上架天数', item.listed_days !== null ? `${item.listed_days} 天` : null);
  add('FBA 费用', item.fba_fee !== null ? fmtPrice(item.fba_fee) : null);
  add('毛利率', item.gross_margin !== null ? Number(item.gross_margin).toFixed(1) + '%' : null);
  add('类目排名', item.bsr !== null ? `#${fmtNum(item.bsr)}` : null);
  add('销售额(30天)', item.revenue_30d !== null ? fmtPrice(item.revenue_30d) : null);
  add('变体数', item.variants);
  add('自然搜索词', item.organic_terms);
  add('上架日期', item.street_date);
  add('品牌', item.brand);
  add('卖家', item.seller);
  add('所属类目', item.category_name);

  // 打分明细
  let scoreHtml = '';
  if (item.score_detail && item.score_detail.dimensions) {
    const dims = item.score_detail.dimensions;
    const maxW = Math.max(...dims.map((d) => d.weight || 0), 1);
    scoreHtml = `<div class="section-title">优选打分明细（总分 ${Number(item.score).toFixed(1)}）</div>` +
      dims.map((d) => `
        <div class="score-bar-row">
          <span class="score-bar-label">${esc(d.label)}</span>
          <span class="score-bar-track">
            <span class="score-bar-fill" style="width:${((d.weight / maxW) * 100).toFixed(1)}%"></span>
          </span>
          <span class="score-bar-val">${d.weight ? d.weight.toFixed(1) : '—'}</span>
        </div>`).join('') +
      `<div class="form-hint" style="margin-top:8px">权重来自「筛选规则」配置，可按你的偏好调整</div>`;
  }

  // 趋势
  let trendHtml = '';
  if (trend && trend.points && trend.points.length > 1) {
    const pts = trend.points;
    const ranks = pts.map((p) => p.rank).filter((r) => r !== null);
    const minR = Math.min(...ranks), maxR = Math.max(...ranks);
    const span = Math.max(1, maxR - minR);
    const path = pts.map((p, i) => {
      if (p.rank === null) return '';
      const x = (i / (pts.length - 1)) * 100;
      const y = 92 - ((p.rank - minR) / span) * 76;
      return `${i === 0 ? 'M' : 'L'}${x.toFixed(1)},${y.toFixed(1)}`;
    }).filter(Boolean).join(' ');
    const dots = pts.map((p, i) => {
      if (p.rank === null) return '';
      const x = (i / (pts.length - 1)) * 100;
      const y = 92 - ((p.rank - minR) / span) * 76;
      return `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="1.8" fill="#ff9900"/>`;
    }).join('');
    const delta = trend.rank_delta || 0;
    const dir = delta > 0 ? '上升' : delta < 0 ? '下降' : '持平';
    trendHtml = `
      <div class="section-title">排名走势（共 ${pts.length} 次快照 · 较上次${dir} ${Math.abs(delta)} 位）</div>
      <svg class="trend-chart" viewBox="0 0 100 100" preserveAspectRatio="none">
        <path d="${path}" fill="none" stroke="#ff9900" stroke-width="1.6" vector-effect="non-scaling-stroke"/>
        ${dots}
      </svg>
      <div class="form-hint">纵轴为榜单名次（越靠上名次越前），横轴为抓取时间先后</div>`;
  }

  $('#drawer-body').innerHTML = `
    <div class="detail-img">
      ${item.image_url ? `<img src="${esc(item.image_url)}" alt="">` : ''}
    </div>
    <div class="detail-title">${esc(item.title)}</div>
    <div class="kv-grid">${kv.join('')}</div>
    ${scoreHtml}
    ${trendHtml}
    <div class="section-title">链接</div>
    <div class="form-actions" style="justify-content:flex-start;margin-top:0">
      <button class="btn btn-sm btn-watch" data-watch-asin="${esc(item.asin)}"
              onclick="addToWatchlist(this)">添加自选</button>
      <a class="btn btn-sm" href="https://www.amazon.com/dp/${esc(item.asin)}" target="_blank" rel="noopener">
        在 Amazon 打开 ↗
      </a>
    </div>`;
}

/* ============================ 类目管理 ============================ */

async function loadCategories() {
  showLoading(true);
  try {
    const res = await api('/categories');
    state.categories = res.data || res;
    renderCategories();
  } catch (e) {
    toast('加载类目失败：' + e.message, 'error');
  } finally { showLoading(false); }
}

function renderCategories() {
  const grid = $('#card-grid');
  if (!state.categories.length) {
    grid.innerHTML = `<div class="empty show"><div class="empty-icon">☰</div>
      <div class="empty-title">还没有采集类目</div>
      <div class="empty-desc">添加 New Releases 子类后，调度器会按周期自动抓取</div></div>`;
    return;
  }
  grid.innerHTML = `<div class="table-wrap" style="grid-column:1/-1"><table class="data">
    <thead><tr><th>类目</th><th>路径</th><th>状态</th><th>操作</th></tr></thead>
    <tbody>${state.categories.map((c) => `
      <tr>
        <td><strong>${esc(c.name || c.id)}</strong><div class="asin-text">${esc(c.id)}</div></td>
        <td class="asin-text">${esc(c.path || '—')}</td>
        <td><span class="tag ${c.enabled ? 'ok' : 'idle'}">${c.enabled ? '启用' : '停用'}</span></td>
        <td>
          <button class="btn btn-sm" onclick="toggleCat('${esc(c.id)}')">${c.enabled ? '停用' : '启用'}</button>
          <button class="btn btn-sm btn-ghost" onclick="delCat('${esc(c.id)}')">删除</button>
        </td>
      </tr>`).join('')}</tbody></table></div>
    <div style="grid-column:1/-1;margin-top:14px">
      <button class="btn btn-primary" onclick="showAddCategory()">+ 添加类目</button>
      <div class="form-hint" style="margin-top:8px">
        添加方式：打开 amazon.com 的 New Releases 子类页，复制地址栏 URL 粘贴进来即可。
      </div>
    </div>`;
}

async function toggleCat(id) {
  try {
    await api(`/categories/${encodeURIComponent(id)}/toggle`, { method: 'PATCH' });
    toast('已更新类目状态', 'success');
    loadCategories();
  } catch (e) { toast('操作失败：' + e.message, 'error'); }
}

async function delCat(id) {
  if (!confirm('确认删除该类目？已抓取的数据会保留。')) return;
  try {
    await api(`/categories/${encodeURIComponent(id)}`, { method: 'DELETE' });
    toast('已删除', 'success');
    loadCategories();
  } catch (e) { toast('删除失败：' + e.message, 'error'); }
}

function showAddCategory() {
  openModal('添加采集类目', `
    <div class="form-row">
      <label>New Releases 榜单 URL</label>
      <input id="nc-url" placeholder="https://www.amazon.com/gp/new-releases/lawn-garden/361425011/...">
      <div class="form-hint">从亚马逊 New Releases 页面地址栏复制，形如 /gp/new-releases/&lt;路径&gt;/&lt;nodeid&gt;</div>
    </div>
    <div class="form-row">
      <label>类目名称（可选）</label>
      <input id="nc-name" placeholder="留空则自动从页面提取">
    </div>
    <div class="form-actions">
      <button class="btn" onclick="closeModal()">取消</button>
      <button class="btn btn-primary" onclick="addCategory()">保存</button>
    </div>`);
}

async function addCategory() {
  const url = $('#nc-url').value.trim();
  const name = $('#nc-name').value.trim();
  if (!url) { toast('请填写 URL', 'warn'); return; }
  const m = url.match(/\/gp\/new-releases\/([^?#/]+)/);
  const path = m ? m[1] : '';
  const id = path.replace(/[^a-zA-Z0-9]+/g, '-').replace(/^-|-$/g, '') || ('cat-' + Date.now());
  try {
    await api('/categories', {
      method: 'POST',
      body: JSON.stringify({ id, name, path, url, enabled: true }),
    });
    toast('已添加类目', 'success');
    closeModal();
    loadCategories();
  } catch (e) { toast('添加失败：' + e.message, 'error'); }
}

/* ============================ 规则配置 ============================ */

async function loadRulesForm() {
  showLoading(true);
  try {
    const res = await api('/rules');
    const r = res.data || res;
    state.rules = r;
    $('#card-grid').innerHTML = `
      <div style="grid-column:1/-1">
        <div class="form-grid">
          <div class="form-row"><label>价格下限 ($)</label><input id="r-min_price" type="number" step="0.5" value="${r.min_price ?? 0}"></div>
          <div class="form-row"><label>价格上限 ($)</label><input id="r-max_price" type="number" step="0.5" value="${r.max_price ?? 0}"></div>
          <div class="form-row"><label>最低评分</label><input id="r-min_rating" type="number" step="0.1" value="${r.min_rating ?? 0}"></div>
          <div class="form-row"><label>最低评论数</label><input id="r-min_reviews" type="number" value="${r.min_reviews ?? 0}"></div>
          <div class="form-row"><label>上架天数上限</label><input id="r-max_days_since_listed" type="number" value="${r.max_days_since_listed ?? 0}"></div>
          <div class="form-row"><label>上榜排名上限</label><input id="r-max_rank" type="number" value="${r.max_rank ?? 0}"></div>
        </div>
        <div class="form-row">
          <label>排除关键词（逗号分隔，命中即剔除）</label>
          <input id="r-exclude_keywords" value="${esc((r.exclude_keywords || []).join(', '))}">
        </div>
        <div class="form-row">
          <label>趋势加分上限（排名上升/新上榜额外加分）</label>
          <input id="r-trend_bonus_max" type="number" step="1" value="${r.trend_bonus_max ?? 0}">
        </div>
        <div class="form-row">
          <label>最少有效维度（数据不足时对总分打折）</label>
          <input id="r-min_score_dimensions" type="number" step="1" value="${r.min_score_dimensions ?? 0}">
          <div class="form-hint">
            未安装卖家精灵插件时，原生只有 排名/价格/评分/评论数 四个维度，建议设 2。<br>
            设 0 表示不限制。缺失的维度不参与打分，也不把权重摊给其他维度 ——
            数据越少的商品得分越保守，不会靠单一维度虚高。
          </div>
        </div>
        <div class="section-title">评分维度权重（数值越大越看重）</div>
        <div class="form-grid">
          ${['rank:榜单排名', 'sales:近30天销量', 'rating:商品评分', 'reviews:评论数',
             'listed_days:上架时间(越新越好)', 'fba_fee:FBA费用(越低越好)']
            .map((s) => {
              const [k, label] = s.split(':');
              return `<div class="form-row"><label>${label}</label>
                <input id="w-${k}" type="number" step="1" value="${(r.weights || {})[k] ?? 0}"></div>`;
            }).join('')}
        </div>
        <div class="form-hint">总权重无需等于 100，程序会自动归一化。得分 = 各维度加权得分归一化后 × 100 + 趋势加分</div>
        <div class="form-actions">
          <button class="btn btn-primary" onclick="saveRules()">保存规则</button>
        </div>
      </div>`;
  } catch (e) {
    toast('加载规则失败：' + e.message, 'error');
  } finally { showLoading(false); }
}

async function saveRules() {
  const weights = {};
  ['rank', 'sales', 'rating', 'reviews', 'listed_days', 'fba_fee'].forEach((k) => {
    weights[k] = parseFloat($(`#w-${k}`).value) || 0;
  });
  const payload = {
    min_price: parseFloat($('#r-min_price').value) || 0,
    max_price: parseFloat($('#r-max_price').value) || 0,
    min_rating: parseFloat($('#r-min_rating').value) || 0,
    min_reviews: parseInt($('#r-min_reviews').value, 10) || 0,
    max_days_since_listed: parseInt($('#r-max_days_since_listed').value, 10) || 0,
    max_rank: parseInt($('#r-max_rank').value, 10) || 0,
    exclude_keywords: $('#r-exclude_keywords').value.split(',').map((s) => s.trim()).filter(Boolean),
    trend_bonus_max: parseFloat($('#r-trend_bonus_max').value) || 0,
    min_score_dimensions: parseInt($('#r-min_score_dimensions').value, 10) || 0,
    weights,
  };
  try {
    await api('/rules', { method: 'PUT', body: JSON.stringify(payload) });
    toast('规则已保存', 'success');
    if (state.view === 'shortlist' || state.view === 'rankings') loadRankings();
  } catch (e) { toast('保存失败：' + e.message, 'error'); }
}

/* ============================ 系统参数 ============================ */

async function loadSystemForm() {
  showLoading(true);
  try {
    const res = await api('/system');
    const s = res.data || res;
    const modes = [
      ['headless', '内置无头浏览器（默认，不依赖外部浏览器）'],
      ['cdp', '接管本机 Chrome（仅开发调试，需 9222 端口）'],
    ];
    $('#card-grid').innerHTML = `
      <div style="grid-column:1/-1">
        <div class="section-title">浏览器模式</div>
        <div class="form-row">
          <select id="s-browser_mode">
            ${modes.map(([v, t]) => `<option value="${v}"${s.browser_mode === v ? ' selected' : ''}>${t}</option>`).join('')}
          </select>
          <div class="form-hint">
            <b>内置无头浏览器（默认）</b>：随程序分发 Chromium 内核，不依赖设备上是否装了
            Chrome，可直接分发到任何 Windows 设备。<br>
            <b>接管本机 Chrome</b>：仅开发调试用，能复用真实登录态、指纹更友好，
            但要求本机装了 Chrome 且以 <code>--remote-debugging-port=9222</code> 启动。<br>
            <b>浏览商品与后台采集共用同一个浏览器会话</b>，在浏览商品页手动通过人机验证后，
            后台采集会立即复用该登录态继续工作。<br>
            <b>必须设置美国邮编</b>，否则亚马逊会按出口 IP 落到中国站，价格变成人民币。
          </div>
        </div>
        <div class="form-grid">
          <div class="form-row"><label>反代端口（访问入口）</label><input id="s-listen_proxy_port" type="number" value="${s.listen_proxy_port || 3555}">
            <div class="form-hint">浏览器访问这个端口；改动需重启生效</div></div>
          <div class="form-row"><label>API 端口（后端）</label><input id="s-listen_api_port" type="number" value="${s.listen_api_port || 3556}">
            <div class="form-hint">内部后端端口，只被反代访问</div></div>
          <div class="form-row"><label>美国配送邮编</label><input id="s-us_zipcode" value="${esc(s.us_zipcode || '10001')}">
            <div class="form-hint">亚马逊按此邮编决定站点与币种</div></div>
          <div class="form-row"><label>代理类型</label>
            <select id="s-proxy_type">
              <option value="system"${s.proxy_type === 'system' ? ' selected' : ''}>跟随 Windows 系统代理</option>
              <option value="http"${s.proxy_type === 'http' ? ' selected' : ''}>手动 http 代理</option>
              <option value=""${!s.proxy_type ? ' selected' : ''}>关闭</option>
            </select>
            <div class="form-hint">git 不读系统代理，程序会自动写入 git 全局配置</div></div>
          <div class="form-row"><label>代理主机</label><input id="s-proxy_host" value="${esc(s.proxy_host || '')}"
            placeholder="仅手动模式填写，勿带协议头"></div>
          <div class="form-row"><label>代理端口</label><input id="s-proxy_port" type="number" value="${s.proxy_port || 0}"></div>
          <div class="form-row"><label>Chrome 调试端口</label><input id="s-cdp_port" type="number" value="${s.cdp_port}">
            <div class="form-hint">需以 --remote-debugging-port 启动 Chrome</div></div>
          <div class="form-row"><label>Chrome 主机</label><input id="s-cdp_host" value="${esc(s.cdp_host)}"></div>
          <div class="form-row"><label>系统 Chrome 路径（可选）</label><input id="s-chrome_path" value="${esc(s.chrome_path || '')}"
            placeholder="留空则用自带 Chromium"></div>
          <div class="form-row"><label>导航后硬等待（秒）</label><input id="s-nav_hard_wait" type="number" value="${s.nav_hard_wait}">
            <div class="form-hint">越大越安全，建议 ≥ 20</div></div>
          <div class="form-row"><label>类目间隔（秒）</label><input id="s-category_gap_seconds" type="number" value="${s.category_gap_seconds}"></div>
          <div class="form-row"><label>同类目最小间隔（分钟）</label><input id="s-min_same_category_gap_minutes" type="number" value="${s.min_same_category_gap_minutes}"></div>
          <div class="form-row"><label>每日请求预算</label><input id="s-daily_request_budget" type="number" value="${s.daily_request_budget}"></div>
          <div class="form-row"><label>验证码熔断冷却（分钟）</label><input id="s-captcha_cooldown_minutes" type="number" value="${s.captcha_cooldown_minutes}"></div>
          <div class="form-row"><label>调度周期（分钟）</label><input id="s-schedule_interval_minutes" type="number" value="${s.schedule_interval_minutes}"></div>
          <div class="form-row"><label>单轮最多抓取类目数</label><input id="s-max_categories_per_run" type="number" value="${s.max_categories_per_run}"></div>
        </div>
        <div class="form-actions">
          <button class="btn btn-primary" onclick="saveSystem()">保存参数</button>
        </div>
        <div class="section-title">说明</div>
        <div class="form-hint" style="line-height:1.9">
          · 抓取通过浏览器自动化完成，复用真实登录态与指纹，比裸 HTTP 请求安全。<br>
          · 命中验证码会自动熔断冷却，不会继续加压，避免账号被风控。<br>
          · 每日请求预算是硬上限，超出即停止抓取，次日自动恢复。<br>
          · <b>数据来源</b>：ASIN / 排名 / 标题 / 价格 / 评分 / 评论数 / 图片 来自亚马逊榜单页原生结构；
            销量 / 销售额 / FBA费用 / 上架日期 / 品牌 / 卖家 来自「卖家精灵」浏览器扩展 —— 未安装扩展时这些字段为空，不影响基础榜单功能。
        </div>
      </div>`;
  } catch (e) {
    toast('加载参数失败：' + e.message, 'error');
  } finally { showLoading(false); }
}

async function saveSystem() {
  const intKeys = ['cdp_port', 'nav_hard_wait', 'category_gap_seconds',
    'min_same_category_gap_minutes', 'daily_request_budget',
    'captcha_cooldown_minutes', 'schedule_interval_minutes', 'max_categories_per_run'];
  const payload = {
    browser_mode: $('#s-browser_mode').value,
    cdp_host: $('#s-cdp_host').value.trim(),
    chrome_path: $('#s-chrome_path').value.trim(),
    us_zipcode: $('#s-us_zipcode').value.trim(),
    proxy_type: $('#s-proxy_type').value,
    proxy_host: $('#s-proxy_host').value.trim(),
    proxy_port: parseInt($('#s-proxy_port').value, 10) || 0,
    listen_proxy_port: parseInt($('#s-listen_proxy_port').value, 10) || 3555,
    listen_api_port: parseInt($('#s-listen_api_port').value, 10) || 3556,
  };
  intKeys.forEach((k) => { payload[k] = parseInt($(`#s-${k}`).value, 10) || 0; });
  try {
    await api('/system', { method: 'PUT', body: JSON.stringify(payload) });
    toast('系统参数已保存', 'success');
  } catch (e) { toast('保存失败：' + e.message, 'error'); }
}

/* ============================ 运行记录 ============================ */

async function loadRuns() {
  showLoading(true);
  try {
    const res = await api('/runs?limit=50');
    const runs = res.data || res;
    $('#card-grid').innerHTML = `
      <div class="table-wrap" style="grid-column:1/-1"><table class="data">
        <thead><tr><th>开始时间</th><th>来源</th><th>状态</th><th>类目</th><th>商品数</th><th>说明</th></tr></thead>
        <tbody>${(runs || []).map((r) => {
          const cls = { success: 'ok', failed: 'fail', running: 'warn', skipped: 'idle' }[r.status] || 'idle';
          return `<tr>
            <td>${fmtTime(r.started_at)}</td>
            <td>${r.trigger === 'manual' ? '手动' : '定时'}</td>
            <td><span class="tag ${cls}">${r.status}</span></td>
            <td>${r.categories_ok}/${r.categories_total}</td>
            <td>${r.items_total}</td>
            <td style="color:var(--text-secondary)">${esc(r.message || '')}</td>
          </tr>`;
        }).join('')}</tbody></table></div>`;
  } catch (e) {
    toast('加载运行记录失败：' + e.message, 'error');
  } finally { showLoading(false); }
}

/* ============================ 走势页 ============================ */

async function loadTrends() {
  showLoading(true);
  try {
    const res = await api('/rankings?limit=100');
    const items = res.data || res;
    const withPoints = items.filter((i) => i.sales_30d !== null);
    $('#card-grid').innerHTML = `
      <div style="grid-column:1/-1">
        <div class="section-title">销量 TOP 20（近30天）</div>
        <div class="table-wrap"><table class="data">
          <thead><tr><th>#</th><th>ASIN</th><th>标题</th><th>排名</th><th>销量</th><th>单价</th><th>上架</th></tr></thead>
          <tbody>${withPoints.slice(0, 20).map((i) => `
            <tr>
              <td>${i.rank ?? '—'}</td>
              <td class="asin-text">${esc(i.asin)}</td>
              <td title="${esc(i.title)}" style="max-width:420px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(i.title)}</td>
              <td>${i.rank ?? '—'}</td>
              <td style="color:var(--success);font-weight:600">${fmtNum(i.sales_30d)}</td>
              <td style="color:var(--primary)">${fmtPrice(i.price)}</td>
              <td>${i.listed_days ?? '—'}天</td>
            </tr>`).join('')}</tbody></table></div>
        <div class="form-hint" style="margin-top:10px">
          走势需要多次抓取积累快照后才会出现趋势线。调度器按周期自动采集，也可点击「立即采集」手动积累。
        </div>
      </div>`;
  } catch (e) {
    toast('加载走势失败：' + e.message, 'error');
  } finally { showLoading(false); }
}

/* ============================ 账户 ============================ */

async function loadAccount() {
  showLoading(true);
  try {
    const res = await api('/auth/me');
    const u = res.data || {};
    const warn = u.is_default_password
      ? `<div class="login-msg err" style="display:block;margin:0 0 14px">
           当前仍在使用初始密码，请立即修改。</div>`
      : '';
    $('#card-grid').innerHTML = `
      <div style="grid-column:1/-1;max-width:560px">
        ${warn}
        <div class="section-title">账户信息</div>
        <div class="kv-grid" style="margin-bottom:18px">
          <div class="kv"><div class="kv-label">用户名</div><div class="kv-value">${esc(u.name || '—')}</div></div>
          <div class="kv"><div class="kv-label">角色</div><div class="kv-value">${u.is_superuser ? '管理员' : '普通用户'}</div></div>
          <div class="kv"><div class="kv-label">状态</div><div class="kv-value">${u.is_active ? '启用' : '停用'}</div></div>
          <div class="kv"><div class="kv-label">最后登录</div><div class="kv-value" style="font-size:12.5px">${u.last_login_at ? fmtTime(u.last_login_at) : '—'}</div></div>
        </div>
        <div class="section-title">修改密码</div>
        <div class="form-row"><label>原密码</label><input id="pw-old" type="password" autocomplete="current-password"></div>
        <div class="form-row"><label>新密码</label><input id="pw-new" type="password" autocomplete="new-password">
          <div class="form-hint">6-50 位，需包含字母、数字、特殊字符中的至少两类</div></div>
        <div class="form-row"><label>确认新密码</label><input id="pw-new2" type="password" autocomplete="new-password"></div>
        <div class="form-actions">
          <button class="btn btn-primary" onclick="submitPassword()">保存新密码</button>
        </div>
      </div>`;
  } catch (e) {
    toast('加载账户信息失败：' + e.message, 'error');
  } finally { showLoading(false); }
}

async function submitPassword() {
  const oldPw = $('#pw-old').value;
  const newPw = $('#pw-new').value;
  const newPw2 = $('#pw-new2').value;
  if (!oldPw || !newPw) { toast('请填写完整', 'warn'); return; }
  if (newPw !== newPw2) { toast('两次输入的新密码不一致', 'warn'); return; }
  try {
    const res = await api('/auth/password', {
      method: 'POST',
      body: JSON.stringify({ old_password: oldPw, new_password: newPw }),
    });
    toast(res.message || '密码已修改', 'success');
    loadAccount();
  } catch (e) {
    toast(e.message || '修改失败', 'error');
  }
}

async function loadUsers() {
  showLoading(true);
  try {
    const res = await api('/users');
    const users = res.data || [];
    $('#card-grid').innerHTML = `
      <div style="grid-column:1/-1">
        <div class="table-wrap"><table class="data">
          <thead><tr><th>用户名</th><th>角色</th><th>状态</th><th>默认密码</th><th>最后登录</th><th>操作</th></tr></thead>
          <tbody>${users.map((u) => `
            <tr>
              <td><strong>${esc(u.name)}</strong>${u.email ? `<div class="asin-text">${esc(u.email)}</div>` : ''}</td>
              <td><span class="tag ${u.is_superuser ? 'info' : 'idle'}">${u.is_superuser ? '管理员' : '普通用户'}</span></td>
              <td><span class="tag ${u.is_active ? 'ok' : 'fail'}">${u.is_active ? '启用' : '停用'}</span></td>
              <td>${u.is_default_password ? '<span class="tag warn">是</span>' : '—'}</td>
              <td style="font-size:12px">${u.last_login_at ? fmtTime(u.last_login_at) : '—'}</td>
              <td>
                <button class="btn btn-sm" onclick="toggleUser('${esc(u.name)}', ${!u.is_active})">${u.is_active ? '停用' : '启用'}</button>
                <button class="btn btn-sm btn-ghost" onclick="removeUser('${esc(u.name)}')">删除</button>
              </td>
            </tr>`).join('')}</tbody>
        </table></div>
        <div class="form-actions">
          <button class="btn btn-primary" onclick="showAddUser()">+ 添加用户</button>
        </div>
      </div>`;
  } catch (e) {
    toast('加载用户列表失败：' + e.message, 'error');
  } finally { showLoading(false); }
}

function showAddUser() {
  openModal('添加用户', `
    <div class="form-row"><label>用户名</label><input id="nu-name"></div>
    <div class="form-row"><label>密码</label><input id="nu-password" type="password">
      <div class="form-hint">6-50 位，需包含字母、数字、特殊字符中的至少两类</div></div>
    <div class="form-row"><label>邮箱（可选）</label><input id="nu-email"></div>
    <div class="form-row"><label style="display:flex;align-items:center;gap:7px;cursor:pointer">
      <input type="checkbox" id="nu-super" style="width:auto"> 设为管理员</label></div>
    <div class="form-actions">
      <button class="btn" onclick="closeModal()">取消</button>
      <button class="btn btn-primary" onclick="addUser()">创建</button>
    </div>`);
}

async function addUser() {
  const name = $('#nu-name').value.trim();
  const password = $('#nu-password').value;
  if (!name || !password) { toast('请填写用户名和密码', 'warn'); return; }
  try {
    const res = await api('/users', {
      method: 'POST',
      body: JSON.stringify({
        name, password,
        email: $('#nu-email').value.trim() || null,
        is_superuser: $('#nu-super').checked,
      }),
    });
    toast(res.message || '已创建', 'success');
    closeModal();
    loadUsers();
  } catch (e) { toast(e.message || '创建失败', 'error'); }
}

async function toggleUser(name, active) {
  try {
    await api(`/users/${encodeURIComponent(name)}`, {
      method: 'PUT',
      body: JSON.stringify({ is_active: active }),
    });
    toast('已更新', 'success');
    loadUsers();
  } catch (e) { toast(e.message || '操作失败', 'error'); }
}

async function removeUser(name) {
  if (!confirm(`确认删除用户「${name}」？`)) return;
  try {
    const res = await api(`/users/${encodeURIComponent(name)}`, { method: 'DELETE' });
    toast(res.message || '已删除', 'success');
    loadUsers();
  } catch (e) { toast(e.message || '删除失败', 'error'); }
}

async function doLogout() {
  try { await api('/auth/logout', { method: 'POST' }); } catch (e) { /* 忽略 */ }
  location.href = '/login';
}

/* ============================ 更新 ============================ */

async function checkUpdate() {
  const btn = $('#btn-update');
  btn.disabled = true;
  const original = btn.textContent;
  btn.textContent = '检查中…';
  try {
    const res = await api('/update/check');
    const info = res.data || {};
    if (!info.has_update) {
      toast(`已是最新版本（v${info.current_version || '—'}）`, 'success');
    } else {
      const confirmed = confirm(
        `发现新版本 v${info.latest_version}\n\n${info.notes ? info.notes.slice(0, 400) : ''}\n\n` +
        `是否立即下载？（约 ${(info.asset_size / 1024 / 1024).toFixed(1)} MB，下载后重启程序生效）`
      );
      if (confirmed) {
        toast('正在下载新版本，请稍候…', 'info');
        const applied = await api('/update/apply', { method: 'POST' });
        if (applied.success) {
          toast(applied.message || '下载完成，重启后生效', 'success');
        } else {
          toast(applied.message || '更新失败', 'error');
        }
      }
    }
  } catch (e) {
    toast('检查更新失败：' + e.message, 'error');
  } finally {
    btn.disabled = false;
    btn.textContent = original;
  }
}

/* ============================ 人机验证处理 ============================ */

/** 显示/隐藏人机验证提示条。 */
function updateChallengeBar(ch) {
  const bar = $('#challenge-bar');
  if (!bar) return;
  if (ch && ch.pending) {
    const cat = ch.category ? `（${ch.category}）` : '';
    $('#challenge-text').textContent =
      `后台采集遇到亚马逊人机验证${cat}。请在「浏览商品」页手动通过验证，` +
      `通过后后台采集会复用同一登录态继续工作。`;
    bar.style.display = '';
  } else {
    bar.style.display = 'none';
  }
}

/** 跳到浏览商品页处理验证。 */
function goHandleChallenge() {
  const ch = state.challenge || {};
  switchView('browser');
  setTimeout(() => {
    if (ch.url) {
      $('#browser-url').value = ch.url;
      browserGo();
    }
  }, 400);
}

/* ============================ 状态轮询 ============================ */

async function refreshStatus() {
  try {
    const res = await api('/status');
    const s = res.data || res;
    state.challenge = s.challenge || {};
    updateChallengeBar(state.challenge);
    const g = s.guard || {};
    $('#guard-used').textContent = `${g.daily_used ?? 0} / ${g.daily_budget ?? 0}`;
    const ratio = g.daily_budget ? (g.daily_used / g.daily_budget) : 0;
    const fill = $('#guard-fill');
    fill.style.width = Math.min(100, ratio * 100) + '%';
    fill.className = 'guard-fill' + (ratio > 0.9 ? ' danger' : ratio > 0.6 ? ' warn' : '');

    const gs = $('#guard-state');
    if (g.in_cooldown) {
      gs.textContent = '风控冷却中';
      gs.classList.add('cooldown');
    } else {
      gs.textContent = s.last_error ? ('异常：' + s.last_error.slice(0, 40)) : '状态正常';
      gs.classList.remove('cooldown');
    }

    const chip = $('#run-chip');
    chip.classList.toggle('running', !!s.running);
    chip.classList.toggle('error', !!s.last_error && !s.running);
    $('#run-text').textContent = s.running ? '采集中…'
      : (s.last_run_at ? '上次 ' + new Date(s.last_run_at).toLocaleTimeString('zh-CN', { hour12: false }) : '就绪');

    if (state.view === 'runs') loadRuns();
  } catch (e) { /* 状态接口失败不打扰用户 */ }
}

/* ============================ 事件绑定 ============================ */

function showLoading(on) {
  $('#loading').classList.toggle('show', !!on);
  if (on) $('#empty-state').classList.remove('show');
}

function openModal(title, html) {
  $('#modal-title').textContent = title;
  $('#modal-body').innerHTML = html;
  $('#modal-mask').classList.add('show');
}

function closeModal() { $('#modal-mask').classList.remove('show'); }

function init() {
  $$('.nav-item').forEach((el) => {
    el.addEventListener('click', () => switchView(el.dataset.view));
  });

  $('#btn-run').addEventListener('click', async () => {
    const btn = $('#btn-run');
    btn.disabled = true;
    btn.innerHTML = '<span class="btn-icon">⟳</span>启动中…';
    try {
      await api('/run', { method: 'POST', body: JSON.stringify({}) });
      toast('采集任务已启动，预计需要 1-3 分钟', 'success');
      state.pollTimer = setInterval(refreshStatus, 3000);
      setTimeout(() => { clearInterval(state.pollTimer); state.pollTimer = null; loadView(); }, 45000);
    } catch (e) {
      toast('启动失败：' + e.message, 'error');
    } finally {
      btn.disabled = false;
      btn.innerHTML = '<span class="btn-icon">⟳</span>立即采集';
    }
  });

  $('#btn-refresh').addEventListener('click', () => loadView());
  $('#browser-go')?.addEventListener('click', browserGo);
  $('#browser-home')?.addEventListener('click', browserHome);
  $('#site-menu-btn')?.addEventListener('click', (e) => { e.stopPropagation(); toggleSiteMenu(); });
  $('#site-menu-panel')?.addEventListener('click', (e) => {
    const item = e.target.closest('[data-site]');
    if (item && !item.dataset.off) selectSite(item.dataset.site);
  });
  document.addEventListener('click', (e) => {
    if (!e.target.closest('.site-menu')) $('#site-menu-panel')?.classList.remove('show');
  });
  $('#browser-cat')?.addEventListener('click', browserAddCategory);
  $('#browser-collect')?.addEventListener('click', browserCollect);
  $('#browser-sync')?.addEventListener('click', browserSyncLogin);
  $('#browser-url')?.addEventListener('keydown', (e) => { if (e.key === 'Enter') browserGo(); });
  $('#challenge-go')?.addEventListener('click', goHandleChallenge);
  $('#challenge-ignore')?.addEventListener('click', () => {
    const bar = $('#challenge-bar');
    if (bar) bar.style.display = 'none';
  });
  $('#watch-refresh')?.addEventListener('click', () => loadWatchlist());
  $('#log-copy')?.addEventListener('click', copyLogs);
  $('#log-clear')?.addEventListener('click', clearLogs);
  $('#log-level-filter')?.addEventListener('change', () => renderLogs());
  $('#log-keyword')?.addEventListener('input', () => renderLogs());
  $('#log-follow')?.addEventListener('change', () => renderLogs());
  $('#watch-keyword')?.addEventListener('keydown', (e) => { if (e.key === 'Enter') loadWatchlist(); });
  $('#watch-status')?.addEventListener('change', () => loadWatchlist());
  $('#watch-source')?.addEventListener('change', () => loadWatchlist());
  $('#watch-clear')?.addEventListener('click', async () => {
    if (!confirm('确认清空所有「已排除」的记录？')) return;
    try {
      const res = await api('/watchlist/clear-rejected', { method: 'POST' });
      toast(res.message || '已清空', 'success');
      loadWatchlist();
    } catch (e) { toast(e.message || '清空失败', 'error'); }
  });
  $('#btn-update').addEventListener('click', checkUpdate);
  $('#btn-logout').addEventListener('click', doLogout);
  $('#btn-apply').addEventListener('click', () => applyFilters());
  $('#btn-reset').addEventListener('click', () => {
    ['#f-price-min', '#f-price-max', '#f-rating', '#f-sales', '#f-days', '#f-search'].forEach((s) => { $(s).value = ''; });
    $('#f-trend').value = '';
    applyFilters();
  });

  $('#f-search').addEventListener('keydown', (e) => { if (e.key === 'Enter') applyFilters(); });
  ['#f-category', '#f-sort', '#f-trend'].forEach((s) => {
    $(s).addEventListener('change', () => {
      if (s === '#f-category') loadRankings(); else applyFilters();
    });
  });

  $('#drawer-close').addEventListener('click', closeDrawer);
  $('#drawer-mask').addEventListener('click', closeDrawer);
  $('#modal-close').addEventListener('click', closeModal);
  $('#modal-mask').addEventListener('click', (e) => { if (e.target.id === 'modal-mask') closeModal(); });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') { closeDrawer(); closeModal(); } });

  // 载入类目下拉
  api('/categories').then((res) => {
    const cats = res.data || res;
    state.categories = cats;
    const sel = $('#f-category');
    cats.forEach((c) => {
      const opt = document.createElement('option');
      opt.value = c.id;
      opt.textContent = c.name || c.id;
      sel.appendChild(opt);
    });
  }).catch(() => { /* 下拉失败不影响主流程 */ });

  // 读取会话令牌（SSE 用：EventSource 无法自定义请求头）
  try {
    const m = document.cookie.match(/(?:^|;\s*)amzpilot_token=([^;]+)/);
    if (m) state.token = decodeURIComponent(m[1]);
  } catch (e) { /* 忽略 */ }

  refreshStatus();
  setInterval(refreshStatus, 15000);
  // 默认首页为仪表盘（统计功能后续实现，当前为占位）
  switchView('dashboard');
}

function closeDrawer() {
  $('#drawer-mask').classList.remove('show');
  $('#drawer').classList.remove('show');
}

document.addEventListener('DOMContentLoaded', init);
