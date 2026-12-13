/**
 * Amazon 商品接口：V2 阶段只读取 V1 本地采集快照，后续再替换为正式采集服务。
 */

import api from '@/api'

export interface AmzProduct {
  asin: string
  title: string
  image_url: string
  price: number | null
  rating: number | null
  reviews: number | null
  category: string
  url: string
  bsr_root: number | null
  bsr_sub: number | null
  bsr_root_name: string
  bsr_sub_name: string
  listed_days: number | null
  first_seen: string | null
  last_seen: string | null
}

export interface AmzSection {
  key: string
  title: string
  subtitle: string
  products: AmzProduct[]
}

export interface AmzHomeResponse {
  sections: AmzSection[]
  source: string
  total: number
}

export interface AmzDiscoverSource {
  name: string
  count: number
}

export interface AmzDiscoverResponse {
  category: string
  page: number
  count: number
  total: number
  items: AmzProduct[]
}

export type AmzSort = 'reviews' | 'rating' | 'price_asc' | 'price_desc' | 'newest'

export interface AmzProductCategory {
  node_id: string
  category_id: string
  name: string
  path_names: string[]
  rank: number | null
  hit_count: number
  last_seen: string | null
}

export interface AmzProductDetail extends AmzProduct {
  brand: string
  product_url: string
  list_price: number | null
  rank: number | null
  sales_30d: number | null
  revenue_30d: number | null
  fba_fee: number | null
  stock: number | null
  availability: string
  seller: string
  merchant: string
  street_date: string
  date_first_available: string
  variants: number | null
  package_length_in: number | null
  package_width_in: number | null
  package_height_in: number | null
  package_weight_lb: number | null
  categories: AmzProductCategory[]
  source: string
  category_path: string[]
  bullets: string[]
  description: string
  aplus_blocks: Array<{ type: 'image' | 'text'; url?: string; text?: string }>
  reviews_list: Array<{
    title: string
    body: string
    rating: number | null
    date: string
    author: string
    verified: boolean
  }>
  reviews_status: string
  reviews_error: string
  images: string[]
  attributes: Record<string, string>
  detail_status: string
  detail_fetched_at: string | null
  detail_error: string
}

export interface AmzTrendPoint {
  captured_at: string | null
  price: number | null
  list_price?: number | null
  prime_price?: number | null
  coupon_price?: number | null
  coupon_text?: string | null
  rank: number | null
  bsr_root: number | null
  bsr_sub: number | null
  rating: number | null
  reviews: number | null
}

export interface AmzProductTrend {
  points: AmzTrendPoint[]
  observations: number
  window_days: number | null
  price_min: number | null
  price_max: number | null
  price_avg: number | null
  rank_best: number | null
}

export interface AmzRevisionChange {
  field: 'title' | 'bullets' | 'highlight' | string
  label: string
  before: string | string[]
  after: string | string[]
}

export interface AmzRevisionItem {
  captured_at: string | null
  changes: AmzRevisionChange[]
}

export interface AmzRevisionList {
  asin: string
  items: AmzRevisionItem[]
  total: number
}

export function getAmzProductRevisions(asin: string, limit = 50) {
  return api.get<AmzRevisionList>(
    `/amz/products/${encodeURIComponent(asin)}/revisions?limit=${limit}`,
    { skipNavigationCancellation: true },
  )
}

export interface AmzRelatedCard {
  asin: string
  title: string | null
  image_url: string | null
  price: number | null
  rating: number | null
  reviews: number | null
  bsr_root: number | null
  bsr_sub: number | null
  url: string | null
}

export interface AmzRelatedVariant {
  asin: string
  values: string[]
  selected: boolean
  title?: string | null
  image_url?: string | null
  price?: number | null
}

export interface AmzProductRelated {
  site_id: number
  node_id: number | null
  variants: {
    dimensions: string[]
    count: number
    items: AmzRelatedVariant[]
  }
  ads: AmzRelatedCard[]
  similar: AmzRelatedCard[]
}

export function getAmzProductRelated(asin: string, siteId?: number | null, limit = 20) {
  // 详情页横滑区块在路由切换时会被请求优化器取消，这里只读接口不参与导航中断。
  return api.get<AmzProductRelated>(
    `/amz/products/${encodeURIComponent(asin)}/related?site_id=${siteId ?? 0}&limit=${limit}`,
    { skipNavigationCancellation: true },
  )
}

export interface AmzSite {
  id: number
  name: string
  marketplace: string
  role?: 'marketplace' | 'supplier'
  role_label?: string
  domain: string
  base_url: string
  currency: string
  language: string
  zipcode: string | null
  cookie: string | null
  ua: string | null
  proxy: number
  timeout: number
  request_interval: number
  pri: number
  is_active: boolean
  collect_enabled: boolean
  settings: Record<string, unknown>
  last_test_at: string | null
  last_test_ok: boolean | null
  last_error: string | null
  last_collect_at: string | null
  categories: number
  leaf_categories: number
  products: number
  last_run: AmzRun | null
}

export interface AmzCategory {
  id: number
  site_id: number
  node_id: string
  parent_node_id: string | null
  name: string
  level: number
  slug: string
  url: string
  is_leaf: boolean
  is_collect_enabled: boolean
  priority: number
  pinned_until: string | null
  product_count: number | null
  last_collected_at: string | null
}

export interface AmzCategoryTreeNode extends AmzCategory {
  children: AmzCategoryTreeNode[]
}

export interface AmzRun {
  id: number
  site_id: number
  kind: 'tree' | 'products' | 'full'
  status: 'running' | 'success' | 'partial' | 'failed'
  trigger: string
  started_at: string
  finished_at: string | null
  categories_total: number
  categories_ok: number
  products_total: number
  message: string
  stats: Record<string, unknown>
}

export interface AmzSitePayload {
  name: string
  marketplace: string
  domain: string
  base_url: string
  currency: string
  language: string
  zipcode: string | null
  cookie: string | null
  ua: string | null
  proxy: number
  timeout: number
  request_interval: number
  pri: number
  is_active: boolean
  collect_enabled: boolean
  settings: Record<string, unknown>
}

export interface AmzSiteTestResult {
  success: boolean
  status_code: number | null
  elapsed_ms: number
  captcha: boolean
  title: string
  message: string
}

export interface AmzCollectionProduct {
  asin: string
  title: string
  image_url: string
  price: number | null
  rating: number | null
  reviews: number | null
  rank: number | null
  category_name: string
  product_url: string
  last_seen: string | null
}

export interface AmzSearchItem {
  source: 'local' | 'amazon'
  asin: string
  title: string
  image_url: string
  price: number | null
  rating: number | null
  reviews: number | null
  rank: number | null
  category: string
  url: string
  last_seen: string | null
}

export interface AmzSearchGroup {
  items: AmzSearchItem[]
  total: number
  error: string | null
  skipped?: boolean
}

export interface AmzSearchResponse {
  query: string
  source: 'local' | 'amazon' | 'all'
  asin_local_first?: boolean
  local: AmzSearchGroup
  amazon: AmzSearchGroup
}

export type AmzLibraryKind = 'selection' | 'watchlist' | 'competitor' | 'pending'

export interface AmzLibraryItem {
  id: number
  site_id: number
  library_kind: AmzLibraryKind
  asin: string
  title: string
  image_url: string
  product_url: string
  price: number | null
  rating: number | null
  reviews: number | null
  category_name: string
  note: string
  source: string
  detail_status: 'missing' | 'pending' | 'fetching' | 'ready' | 'failed'
  detail_fetched_at: string | null
  detail_error: string
  reviews_status: string
  has_full_detail: boolean
  created_at: string | null
  updated_at: string | null
}

export interface AmzLibraryResponse {
  kind: AmzLibraryKind
  label: string
  site_id: number
  page: number
  count: number
  total: number
  items: AmzLibraryItem[]
}

export function searchAmzProducts(
  query: string,
  source: 'local' | 'amazon' | 'all' = 'all',
  siteId?: number,
  limit = 20,
) {
  const params = new URLSearchParams({
    q: query,
    source,
    limit: String(limit),
  })
  if (siteId) params.set('site_id', String(siteId))
  return api.get<AmzSearchResponse>(`/amz/search?${params.toString()}`)
}

export function getAmzLibrary(kind: AmzLibraryKind, siteId?: number, page = 1, count = 30) {
  const params = new URLSearchParams({ page: String(page), count: String(count) })
  if (siteId) params.set('site_id', String(siteId))
  return api.get<AmzLibraryResponse>(`/amz/libraries/${kind}?${params.toString()}`)
}

export function addAmzLibraryItem(kind: AmzLibraryKind, asin: string, siteId?: number, note = '') {
  return api.post<AmzLibraryItem>(`/amz/libraries/${kind}`, {
    asin,
    site_id: siteId,
    note,
  })
}

export function removeAmzLibraryItem(kind: AmzLibraryKind, asin: string, siteId?: number) {
  const params = new URLSearchParams()
  if (siteId) params.set('site_id', String(siteId))
  const suffix = params.toString() ? `?${params.toString()}` : ''
  return api.delete<{ success: boolean }>(`/amz/libraries/${kind}/${asin}${suffix}`)
}

export interface AmzLibraryRefreshResult {
  site_id: number
  site_name: string
  kinds: string[]
  total: number
  queued: number
  force: boolean
  message: string
}

/** 切换国家后把该站点三库的商品排入详情采集队列。 */
export function refreshAmzLibraries(payload: {
  site_id?: number
  kinds?: string[]
  force?: boolean
}) {
  return api.post<AmzLibraryRefreshResult>('/amz/libraries/refresh', payload)
}

export interface AmzCalendarItem {
  asin: string
  title: string
  image_url: string
  price: number | null
  rating: number | null
  reviews: number | null
  library_kind: AmzLibraryKind
  library_label: string
  created_at: string | null
}

export interface AmzCalendarDay {
  date: string
  count: number
  counts: Partial<Record<AmzLibraryKind, number>>
  items: AmzCalendarItem[]
}

export interface AmzCalendarResponse {
  start: string
  end: string
  site_id: number
  kinds: AmzLibraryKind[]
  totals: Partial<Record<AmzLibraryKind, number>>
  total: number
  days: AmzCalendarDay[]
}

/** 商品库加入日历：按天聚合选品/自选/竞品的加入记录。 */
export function getAmzLibraryCalendar(start: string, end: string, kinds: AmzLibraryKind[], siteId?: number) {
  const params = new URLSearchParams({ start, end, kinds: kinds.join(',') })
  if (siteId) params.set('site_id', String(siteId))
  return api.get<AmzCalendarResponse>(`/amz/calendar?${params.toString()}`)
}

export interface AmzSelectionRule {
  id: string
  name: string
  include: string
  exclude: string
  size_range: string
  seeders: string
  publish_time: string
}

export interface AmzSelectionOverview {
  site_id: number | null
  pending: number
  selection: number
  rejected: number
  rules: AmzSelectionRule[]
  groups: Record<string, string[]>
  generated_at: string
}

export interface AmzSelectionScanPayload {
  site_id?: number
  rule_ids?: string[]
  limit?: number
  queue_limit?: number
  dry_run?: boolean
}

export interface AmzSelectionScanResult {
  success: boolean
  dry_run: boolean
  scanned: number
  matched: number
  added?: number
  queued?: number
  per_rule: Record<string, number>
  samples: { asin: string; title: string; price: number | null; reviews: number | null; rule: string; reason: string }[]
  message?: string
}

export function getAmzSelectionOverview(siteId?: number) {
  const suffix = siteId ? `?site_id=${siteId}` : ''
  return api.get<AmzSelectionOverview>(`/amz/selection/overview${suffix}`)
}

export function scanAmzSelection(payload: AmzSelectionScanPayload) {
  return api.post<AmzSelectionScanResult>('/amz/selection/scan', {
    dry_run: true,
    ...payload,
  })
}

export function approveAmzPending(asin: string, siteId?: number) {
  const suffix = siteId ? `?site_id=${siteId}` : ''
  return api.post<{ success: boolean; asin: string }>(`/amz/selection/pending/${asin}/approve${suffix}`)
}

export function rejectAmzPending(asin: string, siteId?: number) {
  const suffix = siteId ? `?site_id=${siteId}` : ''
  return api.post<{ success: boolean; asin: string }>(`/amz/selection/pending/${asin}/reject${suffix}`)
}

export function recheckAmzPending(siteId?: number) {
  const suffix = siteId ? `?site_id=${siteId}` : ''
  return api.post<{ success: boolean; checked: number; rejected: number }>(
    `/amz/selection/recheck${suffix}`,
  )
}


export function getAmzHome(limit = 10, siteId?: number) {
  const params = new URLSearchParams({ limit: String(limit) })
  if (siteId) params.set('site_id', String(siteId))
  // 推荐页四个分区是首屏内容，不能被路由切换的导航取消掐掉
  return api.get<AmzHomeResponse>(`/amz/home?${params.toString()}`, {
    skipNavigationCancellation: true,
  })
}

export function getAmzDiscoverSources(siteId?: number) {
  const suffix = siteId ? `?site_id=${siteId}` : ''
  // 探索页是长驻列表页：从推荐页切过来时导航取消会把类目请求掐掉，
  // 结果就是骨架屏一直转 / 大类出来了但商品区空白。
  return api.get<AmzDiscoverSource[]>(`/amz/discover/sources${suffix}`, {
    skipNavigationCancellation: true,
  })
}

export function getAmzDiscover(category: string, page = 1, count = 30, sort: AmzSort = 'reviews', siteId?: number) {
  const params = new URLSearchParams({
    category,
    page: String(page),
    count: String(count),
    sort,
  })
  if (siteId) params.set('site_id', String(siteId))
  return api.get<AmzDiscoverResponse>(`/amz/discover?${params.toString()}`, {
    skipNavigationCancellation: true,
  })
}

export function getAmzProductDetail(asin: string, siteId?: number) {
  const query = siteId ? `?site_id=${siteId}` : ''
  // 详情页是长驻页面，导航中断会让页面只剩骨架，这里不参与取消。
  return api.get<AmzProductDetail>(`/amz/products/${encodeURIComponent(asin)}${query}`, {
    skipNavigationCancellation: true,
  })
}

export function getAmzProductTrend(asin: string, limit = 200, rangeDays = 0) {
  return api.get<AmzProductTrend>(
    `/amz/products/${encodeURIComponent(asin)}/trend?limit=${limit}&range_days=${rangeDays}`,
    { skipNavigationCancellation: true },
  )
}

export type AmzBoardKey = 'bestsellers' | 'new-releases'

export interface AmzBoardProduct {
  asin: string
  title: string
  image_url: string
  price: number | null
  rating: number | null
  reviews: number | null
  rank: number | null
  url: string
  category: string
}

export interface AmzBoardResult {
  board: AmzBoardKey
  label: string
  source_url: string
  fetched_at: number
  cached: boolean
  products: AmzBoardProduct[]
}

export function getAmzBoardRecommend(board: AmzBoardKey, limit = 10, siteId?: number) {
  const query = siteId ? `&site_id=${siteId}` : ''
  return api.get<AmzBoardResult>(`/amz/recommend/board?board=${board}&limit=${limit}${query}`)
}

export function refreshAmzProductDetail(asin: string, siteId?: number) {
  const query = siteId ? `?site_id=${siteId}` : ''
  return api.post<{ success: boolean; asin: string; queued: boolean; message: string }>(
    `/amz/products/${encodeURIComponent(asin)}/detail${query}`,
  )
}

export function getAmzSites() {
  return api.get<AmzSite[]>('/amz/sites')
}

export function createAmzSite(payload: AmzSitePayload) {
  return api.post<AmzSite>('/amz/sites', payload)
}

export function updateAmzSite(siteId: number, payload: AmzSitePayload) {
  return api.put<AmzSite>(`/amz/sites/${siteId}`, payload)
}

export function deleteAmzSite(siteId: number) {
  return api.delete<{ success: boolean }>(`/amz/sites/${siteId}`)
}

export function testAmzSite(siteId: number) {
  return api.post<AmzSiteTestResult>(`/amz/sites/${siteId}/test`, {})
}

/** 只切换站点的后台采集开关，不动启用状态与其他配置。 */
export function toggleAmzSiteCollect(siteId: number, enabled: boolean) {
  return api.post<AmzSite>(`/amz/sites/${siteId}/collect-toggle`, { enabled })
}

export function syncAmzBrowserCookie(siteId: number, debugPort = 9222) {
  return api.post<{ success: boolean; cookie: string; names: number }>(
    `/amz/sites/${siteId}/browser-cookie?debug_port=${debugPort}`,
    {},
  )
}

export function getAmzCategories(siteId?: number, leafOnly = false) {
  const params = new URLSearchParams()
  if (siteId) params.set('site_id', String(siteId))
  if (leafOnly) params.set('leaf_only', 'true')
  const suffix = params.toString() ? `?${params.toString()}` : ''
  return api.get<AmzCategory[]>(`/amz/categories${suffix}`)
}

export function updateAmzCategory(
  categoryId: number,
  payload: { is_collect_enabled?: boolean; priority?: number; pin_days?: number },
) {
  return api.patch<Partial<AmzCategory>>(`/amz/categories/${categoryId}`, payload)
}

export function updateAmzCategoryBatch(payload: {
  site_id?: number
  node_ids?: string[]
  is_collect_enabled: boolean
  include_descendants?: boolean
  all?: boolean
}) {
  return api.patch<{ updated: number; is_collect_enabled: boolean; all: boolean }>(
    '/amz/categories/batch',
    payload,
  )
}

export function startAmzCollection(payload: {
  site_id?: number
  mode: 'tree' | 'products' | 'full'
  max_categories?: number
}) {
  return api.post<{ success: boolean; site_ids: number[]; mode: string }>(
    '/amz/collection/start',
    payload,
  )
}

export function getAmzRuns(siteId?: number, limit = 30) {
  const params = new URLSearchParams({ limit: String(limit) })
  if (siteId) params.set('site_id', String(siteId))
  return api.get<AmzRun[]>(`/amz/collection/runs?${params.toString()}`)
}

export function getAmzCollectionProducts(siteId?: number, limit = 30) {
  const params = new URLSearchParams({ limit: String(limit) })
  if (siteId) params.set('site_id', String(siteId))
  return api.get<{ total: number; items: AmzCollectionProduct[] }>(
    `/amz/collection/products?${params.toString()}`,
  )
}

/** ===== 1688 货源成本（只服务选品库/自选库/竞品库） ===== */

export interface AmzCostOffer {
  offer_id: string
  url: string
  title: string
  image: string
  price_cny: number | null
  moq: number | null
  score: number | null
  rank: number | null
  status: string
  fetched_at: string | null
}

export interface AmzProductCost {
  asin: string
  status: string
  match_type: string
  offer_id: string | null
  offer_url: string
  offer_title: string
  offer_image: string
  cost_cny: number | null
  freight_cny: number | null
  exchange_rate: number | null
  cost_usd: number | null
  margin_rate: number | null
  note: string
  updated_by: string
  updated_at: string | null
  fetched_at: string | null
}

export interface AmzCostDetail {
  asin: string
  library: string | null
  in_scope: boolean
  cost: AmzProductCost | null
  offers: AmzCostOffer[]
}

export interface AmzCostSummary {
  libraries: Record<string, number>
  library_total: number
  matched: number
  confirmed: number
  quota_used: number
  quota: number
  site_ready: boolean
  site_name: string
  site_error: string
  has_cookie: boolean
}

export function getAmzCostDetail(asin: string, siteId?: number) {
  const query = siteId ? `?site_id=${siteId}` : ''
  return api.get<AmzCostDetail>(`/amz/cost/${encodeURIComponent(asin)}${query}`)
}

export function matchAmzCost(asin: string, siteId?: number) {
  const query = siteId ? `?site_id=${siteId}` : ''
  return api.post<{ asin: string; offers: number; library: string }>(
    `/amz/cost/${encodeURIComponent(asin)}/match${query}`,
    {},
    { timeout: 180000 },
  )
}

export function confirmAmzCost(
  asin: string,
  payload: {
    offer_id?: string
    cost_cny?: number
    freight_cny?: number
    exchange_rate?: number
    note?: string
  },
  siteId?: number,
) {
  const query = siteId ? `?site_id=${siteId}` : ''
  return api.post<AmzProductCost>(`/amz/cost/${encodeURIComponent(asin)}/confirm${query}`, payload)
}

export function rejectAmzCostOffer(asin: string, offerId: string, siteId?: number) {
  const params = new URLSearchParams({ offer_id: offerId })
  if (siteId) params.set('site_id', String(siteId))
  return api.post<{ success: boolean }>(
    `/amz/cost/${encodeURIComponent(asin)}/reject?${params.toString()}`,
    {},
  )
}

export function getAmzCostSummary(siteId?: number) {
  const query = siteId ? `?site_id=${siteId}` : ''
  return api.get<AmzCostSummary>(`/amz/cost/summary${query}`)
}

export function batchAmzCost(limit = 5, siteId?: number) {
  return api.post<{ success: boolean; queued: number; asins?: string[] }>('/amz/cost/batch', {
    limit,
    site_id: siteId,
  })
}

/** ===== 产品开发成本计算（模板导出） ===== */

export interface DevCostSettings {
  site_id: number
  shipping_rate: number
  shipping_overrides: Record<string, number>
  fx_mode: 'auto' | 'manual'
  fx_manual: Record<string, number>
}

export interface DevCostFxItem {
  code: string
  name: string
  rate_to_cny: number | null
  published_at: string
  fetched_at: string | null
  source: string
}

export interface DevCostExport {
  id: number
  site_id: number
  file_name: string
  file_size: number
  asin_count: number
  status: 'pending' | 'running' | 'ready' | 'failed' | 'expired'
  error: string
  created_at: string | null
  finished_at: string | null
  expires_at: string | null
  remain_days: number
  can_download: boolean
}

export interface DevCostSettingsResponse {
  site: { id: number; name: string; marketplace: string; currency: string }
  settings: DevCostSettings
  fx: DevCostFxItem[]
  recent: DevCostExport[]
}

export interface DevCostExportRow {
  asin: string
  purchase_price?: number | null
  price?: number | null
  length?: number | null
  width?: number | null
  height?: number | null
  weight?: number | null
  coupon_type?: string
  coupon_value?: number | null
  backend_fba?: number | null
  note?: string
}

export function getDevCostSettings(siteId?: number) {
  const query = siteId ? `?site_id=${siteId}` : ''
  return api.get<DevCostSettingsResponse>(`/amz/devcost/settings${query}`)
}

export function saveDevCostSettings(
  payload: Partial<Omit<DevCostSettings, 'site_id'>>,
  siteId?: number,
) {
  const query = siteId ? `?site_id=${siteId}` : ''
  return api.put<{ settings: DevCostSettings }>(`/amz/devcost/settings${query}`, payload)
}

export function refreshDevCostFx() {
  return api.post<{ refresh: Record<string, unknown>; fx: DevCostFxItem[] }>(
    '/amz/devcost/fx/refresh',
    {},
    { timeout: 60000 },
  )
}

export function createDevCostExport(payload: {
  asins: string[]
  rows?: DevCostExportRow[]
  site_id?: number
}) {
  return api.post<DevCostExport>('/amz/devcost/exports', payload)
}

export function listDevCostExports(siteId?: number) {
  const query = siteId ? `?site_id=${siteId}` : ''
  return api.get<{ items: DevCostExport[] }>(`/amz/devcost/exports${query}`)
}

export function getDevCostExport(id: number) {
  return api.get<DevCostExport>(`/amz/devcost/exports/${id}`)
}

export function deleteDevCostExport(id: number) {
  return api.delete<{ deleted: number }>(`/amz/devcost/exports/${id}`)
}

export function downloadDevCostExport(id: number) {
  return api.get<Blob, Blob>(`/amz/devcost/exports/${id}/download`, { responseType: 'blob' })
}
