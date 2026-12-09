/**
 * 选品库业务接口定义。
 *
 * 与后端 FastAPI 端点一一对应（app/api/endpoints/*.py）。
 */
import { apiDelete, apiGet, apiPatch, apiPost, apiPut, getToken } from './amzpilot'

// ---------------------------------------------------------------- 商品 / 榜单

export interface ProductItem {
  asin: string
  title: string
  brand: string
  image_url: string
  product_url: string
  category_id?: string | null
  category_name: string
  rank?: number | null
  price?: number | null
  rating?: number | null
  reviews?: number | null
  sales_30d?: number | null
  sales_30d_child?: number | null
  revenue_30d?: number | null
  fba_fee?: number | null
  bsr?: number | null
  bsr_root?: number | null
  bsr_root_name?: string
  bsr_sub?: number | null
  bsr_sub_name?: string
  street_date: string
  listed_days?: number | null
  seller: string
  variants?: number | null
  organic_terms?: number | null
  status: string
  first_seen?: string | null
  last_seen?: string | null
  // 浏览采集的实时字段
  list_price?: number | null
  availability: string
  stock?: number | null
  merchant: string
  date_first_available: string
  browsed_at?: string | null
  // 详情补全：原生字段（不依赖插件）
  detail_at?: string | null
  package_length_in?: number | null
  package_width_in?: number | null
  package_height_in?: number | null
  package_weight_lb?: number | null
  // 数据库历史派生指标
  est_sales_30d?: number | null
  sales_source: string
  daily_growth?: number | null
  review_delta: number
  appearances: number
  stock_delta: number
  // 优选结果
  score?: number | null
  score_detail?: Record<string, any> | null
  trend?: string | null
  trend_points?: Array<Record<string, any>> | null
  gross_margin?: number | null
  // 该 ASIN 命中的类目节点（详情接口返回，来自 product_categories 关系表）
  categories?: Array<{
    node_id: string
    category_id: string
    name: string
    path_names: string[]
    hit_count: number
    last_seen?: string | null
  }>
}

/** 榜单列表。 */
export function fetchRankings(params?: {
  category_id?: string
  limit?: number
  offset?: number
}): Promise<ProductItem[]> {
  return apiGet<ProductItem[]>('/rankings', params)
}

/** 单品详情。 */
export function fetchProduct(asin: string): Promise<ProductItem> {
  return apiGet<ProductItem>(`/rankings/${asin}`)
}

/** 规则优选。 */
export function fetchSelection(params?: {
  category_id?: string
  limit?: number
}): Promise<{ items: ProductItem[]; rejected: any[]; stats: any }> {
  return apiGet('/select', params)
}

/** 单品走势。 */
export function fetchTrend(asin: string, limit = 30): Promise<Record<string, any>> {
  return apiGet(`/trend/${asin}`, { limit })
}

/** 统计概览。 */
export function fetchStats(): Promise<Record<string, any>> {
  return apiGet('/stats')
}

// ---------------------------------------------------------------- 选品库

export interface WatchItem {
  id: number
  asin?: string | null
  title: string
  source: string
  source_url: string
  category_name: string
  category_id?: string | null
  status: string
  priority: number
  price?: number | null
  rating?: number | null
  image_url: string
  comment: string
  reject_reason: string
  created_at: string
  updated_at: string
}

/** 选品库列表（后端集合接口直接返回数组）。 */
export function fetchWatchlist(params?: {
  status?: string
  source?: string
  keyword?: string
}): Promise<WatchItem[]> {
  return apiGet<WatchItem[]>('/watchlist', params)
}

/** 选品库各状态统计。 */
export function fetchWatchlistStats(): Promise<Record<string, number>> {
  return apiGet('/watchlist/stats')
}

/** 加入选品库。 */
export function addWatchItem(payload: {
  asin?: string
  title?: string
  source?: string
  source_url?: string
  price?: number | null
  rating?: number | null
  image_url?: string
  comment?: string
}): Promise<any> {
  return apiPost('/watchlist', payload)
}

/** 更新选品库条目。 */
export function updateWatchItem(id: number, payload: Record<string, any>): Promise<any> {
  return apiPut(`/watchlist/${id}`, payload)
}

/** 删除选品库条目。 */
export function deleteWatchItem(id: number): Promise<any> {
  return apiDelete(`/watchlist/${id}`)
}

/** 清空已排除。 */
export function clearRejected(): Promise<any> {
  return apiDelete('/watchlist/rejected')
}

// ---------------------------------------------------------------- 任务 / 运行

export interface RunOut {
  id: number
  started_at: string
  finished_at?: string | null
  status: string
  trigger: string
  categories_total: number
  categories_ok: number
  items_total: number
  message: string
}

/** 触发采集。 */
export function triggerRun(categoryId?: string): Promise<any> {
  // 🔴 apiPost 只接受 (url, payload) 两个参数 —— 查询串直接拼到 URL 上。
  //    后端 /run 支持 category_id 查询参数（当前调度器忽略，保留兼容）。
  const suffix = categoryId ? `?category_id=${encodeURIComponent(categoryId)}` : ''
  return apiPost(`/run${suffix}`, {})
}

/** 运行记录。 */
export function fetchRuns(limit = 30): Promise<RunOut[]> {
  return apiGet('/runs', { limit })
}

/** 系统状态（含风控与挑战信息）。 */
export function fetchStatus(): Promise<any> {
  return apiGet('/status')
}

/** 风控状态。 */
export function fetchGuard(): Promise<any> {
  return apiGet('/guard')
}

// ---------------------------------------------------------------- 类目 / 规则 / 系统

export interface CategoryItem {
  id: string
  name: string
  path: string
  url: string
  enabled: boolean
}

/** 类目列表。 */
export function fetchCategories(): Promise<CategoryItem[]> {
  return apiGet('/categories')
}

/** 保存类目。 */
export function saveCategories(categories: CategoryItem[]): Promise<any> {
  return apiPut('/categories', categories)
}

/** 类目树节点（亚马逊全站类目，供浏览商品左侧菜单）。 */
export interface CategoryTreeNode {
  id: string
  node_id: string
  name: string
  parent_id: string | null
  level: number
  sort: number
  url: string
  slug: string
  product_count: number | null
  /** 是否加入采集（true=采集，false=跳过；父级跳过时子级也为 false） */
  enabled?: boolean
  /** 本节点自己的开关（父级跳过时可能仍为 true） */
  self_enabled?: boolean
  /** 自己开着但父级被跳过 → 实际不采集 */
  blocked_by_parent?: boolean
  /** 优先级，越小越先采 */
  prio?: number
  /** 置顶到期时间（ISO），空=未置顶 */
  pin_until?: string | null
  pinned?: boolean
  /** 已确认没有下一层（真正的叶子类目，采集目标） */
  is_leaf?: boolean
  expanded_at?: string | null
  children?: CategoryTreeNode[]
}

/** 采集队列条目（从类目树派生）。 */
export interface CollectionTarget {
  id: string
  node_id: string
  name: string
  parent_name: string
  path_names: string[]
  path: string
  url: string
  level: number
  /** 是否已打开过该类目页确认没有下一层 */
  leaf_confirmed?: boolean
  prio: number
  enabled: boolean
  pinned?: boolean
  pin_until?: string
  product_count: number
}

/** 采集队列（按优先级排序）。 */
export function fetchCollectionTargets(
  limit = 600,
  includeDisabled = false,
): Promise<CollectionTarget[]> {
  return apiGet('/categories/tree/targets', { limit, include_disabled: includeDisabled })
}

/** 标记类目采集 / 跳过。 */
export function toggleCategoryTarget(nodeId: string, enabled: boolean): Promise<any> {
  return apiPatch(
    `/categories/tree/${encodeURIComponent(nodeId)}/toggle?enabled=${enabled ? 'true' : 'false'}`,
    {},
  )
}

/** 批量标记采集 / 跳过（可带子树）。 */
export function batchToggleCategoryTargets(
  nodeIds: string[],
  enabled: boolean,
  includeSubtree = false,
): Promise<any> {
  return apiPost('/categories/tree/batch', {
    node_ids: nodeIds,
    enabled,
    include_subtree: includeSubtree,
  })
}

/** 按需展开某节点的下一层子类目（现场抓这一页）。 */
export function fetchCategoryChildren(nodeId: string): Promise<CategoryTreeNode[]> {
  return apiGet(`/categories/tree/${encodeURIComponent(nodeId)}/children`)
}

/** 把类目置顶为优先采集（有效期 3 天）。 */
export function prioritizeCategoryTarget(nodeId: string): Promise<any> {
  return apiPost(`/categories/tree/${encodeURIComponent(nodeId)}/priority`, {})
}

/** 取消类目置顶。 */
export function clearCategoryTargetPin(nodeId: string): Promise<any> {
  return apiDelete(`/categories/tree/${encodeURIComponent(nodeId)}/pin`)
}

/** 手动拖拽排序后保存队列顺序。 */
export function reorderCategoryTargets(nodeIds: string[]): Promise<any> {
  return apiPost('/categories/tree/reorder', { node_ids: nodeIds })
}

/** 亚马逊全站类目树（嵌套）。 */
export function fetchCategoryTree(onlyWithProducts = false): Promise<CategoryTreeNode[]> {
  return apiGet('/categories/tree', { only_with_products: onlyWithProducts })
}

/** 类目树平铺列表。 */
export function fetchCategoryTreeFlat(): Promise<CategoryTreeNode[]> {
  return apiGet('/categories/tree/flat')
}

/** 类目树采集状态。 */
export function fetchCategoryTreeStatus(): Promise<Record<string, any>> {
  return apiGet('/categories/tree/status')
}

/** 触发类目树采集（后台跑，可在「采集类目」页看进度）。 */
export function collectCategoryTree(depth = 8, force = false): Promise<any> {
  // 🔴 apiPost 只接 (url, payload)，查询串必须拼在 URL 上（与 triggerRun 同理）
  return apiPost(`/categories/tree/collect?depth=${depth}&force=${force ? 'true' : 'false'}`, {})
}

/** 后台增量展开类目树深层节点。 */
export function expandDeepCategoryTree(limit = 120, maxDepth = 8): Promise<any> {
  return apiPost(`/categories/tree/expand-deep?limit=${limit}&max_depth=${maxDepth}`, {})
}

/** 深层展开任务状态（剩余节点数 / 进度 / 预计时间）。 */
export function fetchExpandStatus(): Promise<Record<string, any>> {
  return apiGet('/categories/tree/expand-status')
}

/** 详情补全状态（待补数量 / 覆盖率）。 */
export function fetchEnrichStatus(): Promise<Record<string, any>> {
  return apiGet('/products/enrich/status')
}

/** 后台补全商品详情（品牌 / BSR / 包装尺寸）。 */
export function startProductEnrich(limit = 60): Promise<any> {
  return apiPost(`/products/enrich?limit=${limit}`, {})
}

/** 同步刷新单个商品详情（抽屉按钮用）。 */
export function refreshProduct(asin: string): Promise<any> {
  return apiPost(`/products/${encodeURIComponent(asin)}/refresh`, {})
}

/** 用户点开商品：插队补全详情（不阻塞页面）。 */
export function enqueueProduct(asin: string): Promise<any> {
  return apiPost(`/products/${encodeURIComponent(asin)}/enrich`, {})
}

/** 浏览某类目时：预采集该类目缺评分/评价的商品。 */
export function enqueueCategory(nodeId: string, limit = 20): Promise<any> {
  return apiPost(
    `/products/enrich/category?node_id=${encodeURIComponent(nodeId)}&limit=${limit}`,
    {},
  )
}

/** 筛选规则。 */
export function fetchRules(): Promise<any> {
  return apiGet('/rules')
}

/** 保存筛选规则。 */
export function saveRules(rules: any): Promise<any> {
  return apiPut('/rules', rules)
}

/** 系统参数。 */
export function fetchSystem(): Promise<any> {
  return apiGet('/system')
}

/** 保存系统参数。 */
export function saveSystem(params: any): Promise<any> {
  return apiPut('/system', params)
}

// ---------------------------------------------------------------- 浏览商品

/** 打开页面。 */
export function navigateBrowser(url: string, wait = 0): Promise<any> {
  return apiPost('/browser/navigate', { url, wait })
}

/** 采集当前页面入库。 */
export function collectBrowser(url: string): Promise<any> {
  return apiPost('/browser/collect', { url, wait: 0 })
}

/** 把浏览实例的登录态同步给采集实例。 */
export function syncBrowserLogin(): Promise<any> {
  return apiPost('/browser/sync-login')
}

/** 把当前浏览页的类目加入采集列表。 */
export function addBrowserCategory(url: string): Promise<any> {
  return apiPost('/browser/category', { url })
}

/** 浏览状态。 */
export function fetchBrowserState(): Promise<any> {
  return apiGet('/browser/state')
}

/** 站点列表。 */
export function fetchSites(): Promise<any[]> {
  return apiGet('/sites')
}

/** 更新站点（启用/优先级/显示名）。 */
export function updateSite(key: string, payload: { enabled?: boolean; pri?: number; name?: string }): Promise<any> {
  return apiPut(`/sites/${encodeURIComponent(key)}`, payload)
}

/** 站点榜单 URL。 */
export function fetchSiteUrl(key: string, path = '/gp/new-releases'): Promise<any> {
  return apiGet(`/sites/${key}/url`, { path })
}

// ---------------------------------------------------------------- 账户

/** 当前用户。 */
export function fetchCurrentUser(): Promise<any> {
  return apiGet('/auth/me')
}

/** 用户列表。 */
export function fetchUsers(): Promise<any[]> {
  return apiGet('/users')
}

/** 新增用户。 */
export function createUser(payload: {
  name: string
  password: string
  email?: string
  is_superuser?: boolean
}): Promise<any> {
  return apiPost('/users', payload)
}

/** 编辑用户资料。 */
export function updateUser(
  name: string,
  payload: {
    email?: string
    is_active?: boolean
    is_superuser?: boolean
    avatar?: string
    permissions?: Record<string, any>
    settings?: Record<string, any>
  },
): Promise<any> {
  return apiPut(`/users/${encodeURIComponent(name)}`, payload)
}

/** 删除用户。 */
export function deleteUser(name: string): Promise<any> {
  return apiDelete(`/users/${encodeURIComponent(name)}`)
}

/** 管理员重置用户密码。 */
export function resetUserPassword(name: string, password: string): Promise<any> {
  return apiPost(`/users/${encodeURIComponent(name)}/password`, { password })
}

/** 更新当前用户资料（邮箱/头像/偏好）。 */
export function updateCurrentUser(payload: {
  email?: string
  avatar?: string
  settings?: Record<string, any>
}): Promise<any> {
  return apiPut('/auth/me', payload)
}

/** 修改密码。 */
export function changePassword(oldPassword: string, newPassword: string): Promise<any> {
  return apiPost('/auth/password', {
    old_password: oldPassword,
    new_password: newPassword,
  })
}

/** 备份列表。 */
export function fetchBackups(): Promise<any[]> {
  return apiGet('/backups')
}

/** 备份统计。 */
export function fetchBackupStatus(): Promise<any> {
  return apiGet('/backups/status')
}

/** 立即创建备份。 */
export function createBackup(): Promise<any> {
  return apiPost('/backups', {})
}

/** 删除备份。 */
export function deleteBackup(name: string): Promise<any> {
  return apiDelete(`/backups/${encodeURIComponent(name)}`)
}

/** 下载备份（需要 Bearer Token，不能直接用 window.open）。 */
export async function downloadBackup(name: string): Promise<void> {
  const token = getToken()
  const res = await fetch(`/api/v1/backups/${encodeURIComponent(name)}/download`, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  })
  if (!res.ok) throw new Error('下载失败')
  const blob = await res.blob()
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = name
  a.click()
  URL.revokeObjectURL(url)
}

/** 日志历史。 */
export async function fetchLogs(limit = 200): Promise<any[]> {
  // 🔴 后端返回 { items, count }，前端组件按数组用 —— 不拆包会拿到对象，
  //    computed 里 .filter 直接报错，页面就显示「暂无日志」。
  const res: any = await apiGet('/logging/recent', { limit })
  if (Array.isArray(res)) return res
  return res?.items || []
}

/** 清空日志。 */
export function clearLogs(): Promise<any> {
  return apiPost('/logging/clear')
}


/** FBA 费用预估（US 站 2026 费率）。 */
export function estimateFba(payload: {
  length_in: number
  width_in: number
  height_in: number
  weight_lb: number
  price?: number | null
  is_peak?: boolean
  purchase_cost?: number | null
  freight?: number | null
}): Promise<Record<string, any>> {
  return apiPost('/fba/estimate', payload)
}


/** 采购价匹配（1688 / 手动录入通用）。 */
export function matchProcurement(payload: {
  candidates: Array<Record<string, any>>
  target_specs: Record<string, string>
  require_specs?: string[]
  max_price?: number | null
  max_moq?: number | null
}): Promise<Record<string, any> | null> {
  return apiPost('/procurement/match', payload)
}
