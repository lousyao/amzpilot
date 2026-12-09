<script setup lang="ts">
/**
 * 商品详情抽屉（浏览商品页点击卡片后从右侧展开）。
 *
 * 🔴 2026-12-09 用户要求：「点击商品右侧展开商品详细信息，含 K 线图」。
 *    K 线数据来自数据库快照序列（snapshots），不是实时抓亚马逊页面 ——
 *    和卖家精灵/Keepa 的思路一致：曲线看的是历史价格与排名变化。
 */
import { enqueueProduct, fetchProduct, fetchTrend, refreshProduct, type ProductItem } from '@/api/selection'
import StarRating from '@/components/common/StarRating.vue'

const props = defineProps<{
  modelValue: boolean
  product: ProductItem | null
}>()

const emit = defineEmits<{ 'update:modelValue': [boolean] }>()

const open = computed({
  get: () => props.modelValue,
  set: v => emit('update:modelValue', v),
})

const trend = ref<Record<string, any> | null>(null)
const loading = ref(false)
const refreshing = ref(false)
const metric = ref<'price' | 'rank' | 'bsr_root' | 'bsr_sub'>('price')
// 当前展示的商品：先用列表里的数据立刻渲染，详情接口回来再补齐原生字段
const view = ref<ProductItem | null>(null)
const detailError = ref('')
// 点开时若缺评分/评价/详情字段，自动插队补全（30 分钟内同一 ASIN 只触发一次）
const queued = ref(false)
let pollTimer: ReturnType<typeof setInterval> | null = null
// 该 ASIN 命中的类目节点（关系表口径，可能多个）
const cats = ref<ProductItem['categories']>([])

interface SeriesPoint {
  x: number
  y: number
  value: number
  at: string
}

interface Series {
  points: SeriesPoint[]
  d: string
  area: string
  min: number | null
  max: number | null
  first: string
  last: string
}

/** 把数值序列换算成 SVG 折线（viewBox 100×40，非等比缩放靠 vector-effect 保持线宽） */
function buildSeries(values: Array<{ value: number | null; at: string }>, invert = false): Series {
  const nums = values.filter(v => v.value !== null && Number.isFinite(Number(v.value))) as Array<{ value: number; at: string }>
  if (!nums.length) {
    return { points: [], d: '', area: '', min: null, max: null, first: '', last: '' }
  }
  const raw = nums.map(v => Number(v.value))
  const min = Math.min(...raw)
  const max = Math.max(...raw)
  const span = max - min || 1
  const W = 100
  const H = 40
  const step = nums.length > 1 ? W / (nums.length - 1) : 0
  const points = nums.map((v, i) => {
    const ratio = (Number(v.value) - min) / span
    const y = invert ? 2 + ratio * (H - 4) : H - 2 - ratio * (H - 4)
    return { x: nums.length > 1 ? i * step : W / 2, y, value: Number(v.value), at: v.at }
  })
  const d = points.map((p, i) => `${i ? 'L' : 'M'}${p.x.toFixed(2)},${p.y.toFixed(2)}`).join(' ')
  return {
    points,
    d,
    // 面积填充：折线 + 回到基线，让平坦曲线也有块「带状」视觉
    area: `${d} L${points[points.length - 1].x.toFixed(2)},${H} L${points[0].x.toFixed(2)},${H} Z`,
    min,
    max,
    first: nums[0].at,
    last: nums[nums.length - 1].at,
  }
}

const rawPoints = computed<Array<{ value: number | null; at: string }>>(() => {
  const raw = (trend.value?.points || []) as Array<Record<string, any>>
  return raw.map(p => ({
    value:
      metric.value === 'price'
        ? (p.price ?? null)
        : metric.value === 'rank'
          ? (p.rank ?? null)
          : (p[metric.value] ?? null),
    at: p.captured_at || '',
  }))
})

/**
 * 异常点剔除（只影响显示，不改数据）：
 * 浏览采集偶尔会把套餐价/加购价抓成主价（例如 $533 对 $79.99 的商品），
 * 一个极端值就会把整条曲线压成一条平线 → 用「中位数 3 倍带」把它剔掉。
 */
const noise = computed(() => {
  const nums = rawPoints.value.map(p => p.value).filter(v => v !== null && Number(v) > 0) as number[]
  if (nums.length < 3) return { median: null as number | null, lo: 0, hi: 0, dropped: 0 }
  const sorted = [...nums].sort((a, b) => a - b)
  const median = sorted[Math.floor(sorted.length / 2)]
  const lo = median / 3
  const hi = median * 3
  const dropped = nums.filter(v => v < lo || v > hi).length
  return { median, lo, hi, dropped }
})

const displayPoints = computed<Array<{ value: number | null; at: string }>>(() => {
  const n = noise.value
  if (n.median === null) return rawPoints.value
  return rawPoints.value.map(p =>
    p.value !== null && (Number(p.value) < n.lo || Number(p.value) > n.hi) ? { ...p, value: null } : p,
  )
})

const series = computed(() => buildSeries(displayPoints.value, metric.value !== 'price'))

const hasBsrRoot = computed(() =>
  ((trend.value?.points || []) as Array<Record<string, any>>).some(p => p.bsr_root),
)
const hasBsrSub = computed(() =>
  ((trend.value?.points || []) as Array<Record<string, any>>).some(p => p.bsr_sub),
)

const hasHistory = computed(() => series.value.points.length > 0)

const dateLabel = (iso: string) => {
  if (!iso) return ''
  return iso.slice(5, 10).replace('-', '/')
}

/** 最近几条快照（详情页下方小表，方便核对曲线上的点） */
const lastSnaps = computed(() => {
  const raw = ((trend.value?.points || []) as Array<Record<string, any>>).slice(-6).reverse()
  return raw.map(p => ({
    at: (p.captured_at || '').replace('T', ' ').slice(5, 16),
    price: p.price,
    rank: p.rank,
  }))
})

async function load() {
  const asin = props.product?.asin
  if (!asin) return
  loading.value = true
  detailError.value = ''
  cats.value = []
  view.value = props.product ? { ...props.product } : null
  try {
    trend.value = await fetchTrend(asin, 60)
    // 价格曲线优先；价格全空（只有榜单排名）时自动切到排名
    const hasPrice = (trend.value?.points || []).some((p: any) => p.price !== null && p.price !== undefined)
    metric.value = hasPrice ? 'price' : 'rank'
  } catch (error) {
    console.error('[detail] 加载历史失败', error)
    trend.value = null
  }
  try {
    const detail = await fetchProduct(asin)
    cats.value = detail?.categories || []
    view.value = { ...(view.value || {}), ...detail } as ProductItem
    if (view.value) maybeEnqueue(asin, view.value)
  } catch (error) {
    console.warn('[detail] 加载类目归属失败', error)
  }
  loading.value = false
}

/** 打开商品页补原生字段（品牌 / BSR / 包装尺寸），约 10 秒 */
async function refreshDetail() {
  const asin = view.value?.asin || props.product?.asin
  if (!asin || refreshing.value) return
  refreshing.value = true
  detailError.value = ''
  try {
    const data = await refreshProduct(asin)
    const filled = Object.fromEntries(Object.entries(data || {}).filter(([, v]) => v !== null && v !== ''))
    view.value = { ...(view.value || {}), ...filled } as ProductItem
    await load()
  } catch (error: any) {
    console.error('[detail] 刷新详情失败', error)
    detailError.value = error?.message || '刷新失败'
  } finally {
    refreshing.value = false
  }
}

/** 缺字段时把 ASIN 插到后台补全队列最前面，并短暂轮询等结果 */
function maybeEnqueue(asin: string, detail: ProductItem) {
  const missing =
    !detail.rating || detail.reviews === null || detail.reviews === undefined ||
    !detail.brand || detail.bsr === null || detail.bsr === undefined
  if (!missing || queued.value) return
  const key = `amz_enrich_${asin}`
  const last = Number(localStorage.getItem(key) || 0)
  if (Date.now() - last < 30 * 60 * 1000) return
  localStorage.setItem(key, String(Date.now()))
  enqueueProduct(asin)
    .then((res: any) => {
      if (!res?.queued) return
      queued.value = true
      let ticks = 0
      pollTimer = setInterval(async () => {
        ticks += 1
        try {
          const fresh = await fetchProduct(asin)
          view.value = { ...(view.value || {}), ...fresh } as ProductItem
          if (fresh.rating && fresh.reviews !== null) stopPoll()
        } catch {
          /* 轮询失败不打扰用户，交给后台任务 */
        }
        if (ticks >= 10) {
          // 轮询超时只是不再刷新，队列里的任务仍在跑；保留「详情采集中」提示，
          // 等抽屉重新打开或手动刷新即可拿到结果。
          if (pollTimer) clearInterval(pollTimer)
          pollTimer = null
        }
      }, 5000)
    })
    .catch(() => {
      /* 队列不可用时保持「刷新详情」按钮可用 */
    })
}

function stopPoll() {
  if (pollTimer) clearInterval(pollTimer)
  pollTimer = null
  queued.value = false
}

watch(
  () => [props.modelValue, props.product?.asin],
  ([v]) => {
    if (v) load()
    else stopPoll()
  },
  { immediate: true },
)

function formatPrice(value?: number | null) {
  if (value === null || value === undefined) return '—'
  return `$${Number(value).toFixed(2)}`
}

function formatNum(value?: number | null) {
  if (value === null || value === undefined) return '—'
  return Number(value).toLocaleString('en-US')
}

const stockText = computed(() => {
  const p = view.value
  if (!p || p.stock === null || p.stock === undefined) return '—'
  if (p.stock === 0) return '无货'
  if (p.stock > 0) return `${p.stock}`
  return '有货'
})

/** 包装尺寸（FBA 计费口径） */
const packageText = computed(() => {
  const p = view.value
  if (!p?.package_length_in || !p?.package_width_in || !p?.package_height_in) return ''
  const w = p.package_weight_lb ? `${p.package_weight_lb} lb` : ''
  return `${p.package_length_in} × ${p.package_width_in} × ${p.package_height_in} in${w ? ' · ' + w : ''}`
})

/** 每日数据统计（来自快照序列，不依赖插件） */
const stats = computed(() => {
  const t = trend.value || {}
  return {
    windowDays: t.window_days ?? null,
    priceMin: t.price_min ?? null,
    priceMax: t.price_max ?? null,
    priceAvg: t.price_avg ?? null,
    rankBest: t.rank_best ?? null,
    observations: t.observations ?? (t.points?.length || 0),
  }
})

function openOnAmazon() {
  const url = view.value?.product_url
  if (url) window.open(url, '_blank', 'noopener')
}
</script>

<template>
  <VNavigationDrawer
    v-model="open"
    location="end"
    temporary
    width="560"
    class="detail-drawer"
  >
    <div v-if="view" class="detail__body pa-4">
      <div class="d-flex align-start ga-3 mb-3">
        <div class="detail__image">
          <img v-if="view.image_url" :src="view.image_url" :alt="view.title" />
          <span v-else class="text-caption text-medium-emphasis">无图</span>
        </div>
        <div style="min-width: 0">
          <div class="text-body-2 text-medium-emphasis mb-1">{{ view.brand || '—' }} · {{ view.asin }}</div>
          <div class="text-body-1 font-weight-medium detail__title">{{ view.title }}</div>
          <div class="d-flex align-center ga-3 mt-2">
            <span class="text-h6 font-weight-bold text-primary">{{ formatPrice(view.price) }}</span>
            <span v-if="view.list_price && view.list_price !== view.price" class="text-caption text-medium-emphasis">
              标价 {{ formatPrice(view.list_price) }}
            </span>
            <StarRating :rating="view.rating" :reviews="view.reviews" :size="16" />
            <span v-if="queued" class="text-caption text-medium-emphasis">详情采集中…</span>
          </div>
        </div>
        <VSpacer />
        <VBtn icon="mdi-close" size="small" variant="text" @click="open = false" />
      </div>

      <div class="detail__facts">
        <div class="fact"><span>榜单排名</span><strong class="num">{{ formatNum(view.rank) }}</strong></div>
        <div class="fact"><span>大类排名</span><strong class="num">{{ formatNum(view.bsr_root || view.bsr) }}<small v-if="view.bsr_root_name"> · {{ view.bsr_root_name }}</small></strong></div>
        <div class="fact"><span>子类排名</span><strong class="num">{{ formatNum(view.bsr_sub) }}<small v-if="view.bsr_sub_name"> · {{ view.bsr_sub_name }}</small></strong></div>
        <div class="fact"><span>月销（估）</span><strong class="num">{{ formatNum(view.sales_30d) }}</strong></div>
        <div class="fact"><span>库存</span><strong class="num">{{ stockText }}</strong></div>
        <div class="fact"><span>卖家</span><strong>{{ view.seller || view.merchant || '—' }}</strong></div>
        <div class="fact"><span>上架</span><strong>{{ view.date_first_available || view.street_date || '—' }}</strong></div>
        <div class="fact"><span>类目</span><strong>{{ view.category_name || '—' }}</strong></div>
        <div class="fact"><span>首次入库</span><strong>{{ (view.first_seen || '').slice(0, 10) || '—' }}</strong></div>
        <div v-if="packageText" class="fact"><span>包装尺寸</span><strong class="num">{{ packageText }}</strong></div>
      </div>

      <!-- 每日数据统计：全部来自本地快照，不依赖第三方插件 -->
      <div class="stats">
        <div class="text-caption text-medium-emphasis mb-1">每日统计（本地库快照）</div>
        <div class="stats__row">
          <span>观察窗口 <b>{{ stats.windowDays ? stats.windowDays + ' 天' : '—' }}</b></span>
          <span>快照 <b>{{ stats.observations || 0 }}</b></span>
          <span>价格区间 <b>{{ formatPrice(stats.priceMin) }} ~ {{ formatPrice(stats.priceMax) }}</b></span>
          <span>均价 <b>{{ formatPrice(stats.priceAvg) }}</b></span>
          <span>最佳排名 <b>{{ formatNum(stats.rankBest) }}</b></span>
        </div>
        <div class="text-caption text-medium-emphasis mt-1">
          品牌 / BSR / 包装尺寸来自商品详情页（原生字段）；月销 / 销售额 / FBA 费用需要浏览器插件，缺失时显示 —。
        </div>
      </div>

      <!-- 类目归属（关系表口径，一个商品可能命中多个 node） -->
      <div v-if="cats.length" class="detail__cats">
        <div class="text-caption text-medium-emphasis mb-1">所属类目（{{ cats.length }}）</div>
        <div class="d-flex flex-wrap ga-1">
          <VChip
            v-for="c in cats"
            :key="c.node_id"
            size="x-small"
            variant="tonal"
            color="primary"
            :title="`node ${c.node_id} · 命中 ${c.hit_count} 次`"
          >
            {{ c.path_names?.length ? c.path_names.join(' › ') : c.name }}
          </VChip>
        </div>
      </div>

      <!-- K 线 -->
      <div class="detail__chart-head">
        <div class="text-body-2 font-weight-bold">历史走势</div>
        <VBtnToggle v-model="metric" density="compact" variant="text" mandatory divided>
          <VBtn value="price" size="small">价格</VBtn>
          <VBtn value="rank" size="small">类目排名</VBtn>
          <VBtn v-if="hasBsrRoot" value="bsr_root" size="small">大类</VBtn>
          <VBtn v-if="hasBsrSub" value="bsr_sub" size="small">子类</VBtn>
        </VBtnToggle>
      </div>

      <div v-if="loading" class="chart chart--loading">
        <VProgressCircular indeterminate size="22" color="primary" />
      </div>
      <div v-else-if="!hasHistory" class="chart chart--empty text-caption text-medium-emphasis">
        还没有历史快照，采集 2 次以上才有曲线
      </div>
      <div v-else class="chart">
        <svg viewBox="0 0 100 40" preserveAspectRatio="none" class="chart__svg">
          <line x1="0" :y1="40" x2="100" :y2="40" class="chart__axis" />
          <path :d="series.area" class="chart__area" />
          <path :d="series.d" class="chart__line" vector-effect="non-scaling-stroke" />
          <circle
            v-for="(p, i) in series.points"
            :key="i"
            :cx="p.x"
            :cy="p.y"
            r="0.7"
            class="chart__dot"
            vector-effect="non-scaling-stroke"
          />
        </svg>
        <div class="chart__labels">
          <span>{{ dateLabel(series.first) }}</span>
          <span class="num">
            {{ metric === 'price' ? formatPrice(series.min) : formatNum(series.min) }}
            ~
            {{ metric === 'price' ? formatPrice(series.max) : formatNum(series.max) }}
          </span>
          <span>{{ dateLabel(series.last) }}</span>
        </div>
      </div>

      <div class="text-caption text-medium-emphasis mt-2">
        共 {{ series.points.length }} 个快照点 · 数据来自本地采集历史
        <template v-if="noise.dropped"> · 已忽略 {{ noise.dropped }} 个异常值</template>
        <template v-if="series.points.length < 2">（至少采 2 次才能看出走势）</template>
      </div>

      <!-- 最近快照 -->
      <div v-if="lastSnaps.length" class="snaps mt-4">
        <div class="snap snap--head">
          <span>时间</span>
          <span class="text-end">价格</span>
          <span class="text-end">排名</span>
        </div>
        <div v-for="(s, i) in lastSnaps" :key="i" class="snap">
          <span class="text-medium-emphasis">{{ s.at }}</span>
          <span class="text-end num">{{ formatPrice(s.price) }}</span>
          <span class="text-end num">{{ formatNum(s.rank) }}</span>
        </div>
      </div>

      <div class="d-flex ga-2 mt-4 flex-wrap">
        <VBtn
          color="primary"
          variant="flat"
          size="small"
          prepend-icon="mdi-open-in-new"
          :disabled="!view.product_url"
          @click="openOnAmazon"
        >
          打开亚马逊页面
        </VBtn>
        <VBtn
          color="secondary"
          variant="tonal"
          size="small"
          prepend-icon="mdi-cloud-download-outline"
          :loading="refreshing"
          :disabled="refreshing"
          @click="refreshDetail"
        >
          刷新详情
        </VBtn>
        <span v-if="detailError" class="text-caption text-error align-self-center">{{ detailError }}</span>
      </div>
    </div>
  </VNavigationDrawer>
</template>

<style scoped>
/* 抽屉从顶栏下面开始，避免盖住「立即采集」等顶部控件 */
.detail__body {
  padding-block-start: calc(env(safe-area-inset-top, 0px) + 4.5rem) !important;
}

.detail__image {
  flex: 0 0 auto;
  inline-size: 96px;
  block-size: 96px;
  display: grid;
  place-items: center;
  border-radius: 8px;
  background: rgba(var(--v-theme-on-surface), 0.04);
  overflow: hidden;
}
.detail__image img {
  inline-size: 100%;
  block-size: 100%;
  object-fit: contain;
}

.detail__title {
  display: -webkit-box;
  -webkit-line-clamp: 3;
  line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.detail__cats {
  margin-block: 4px 10px;
}

.detail__facts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.5rem 1rem;
  padding: 0.75rem 0;
  border-block: 1px solid rgba(var(--v-theme-on-surface), 0.08);
}

.fact {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 0.5rem;
  font-size: 0.8125rem;
}

.fact span {
  color: rgba(var(--v-theme-on-surface), 0.6);
}

.fact strong {
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  text-align: end;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.detail__chart-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-block: 1rem 0.5rem;
}

.chart {
  border-radius: 10px;
  background: rgba(var(--v-theme-on-surface), 0.03);
  padding: 0.5rem 0.75rem;
}

.chart--loading,
.chart--empty {
  display: grid;
  place-items: center;
  block-size: 120px;
}

.chart__svg {
  inline-size: 100%;
  block-size: 120px;
  display: block;
}

.chart__axis {
  stroke: rgba(var(--v-theme-on-surface), 0.15);
  stroke-width: 1;
  vector-effect: non-scaling-stroke;
}

.chart__area {
  fill: rgba(var(--v-theme-primary), 0.12);
  stroke: none;
}

.chart__line {
  fill: none;
  stroke: rgb(var(--v-theme-primary));
  stroke-width: 1.6;
}

.chart__dot {
  fill: rgb(var(--v-theme-primary));
  opacity: 0.55;
  vector-effect: non-scaling-stroke;
}

.chart__labels {
  display: flex;
  justify-content: space-between;
  font-size: 0.6875rem;
  color: rgba(var(--v-theme-on-surface), 0.6);
  font-variant-numeric: tabular-nums;
}

.snaps {
  border-top: 1px solid rgba(var(--v-theme-on-surface), 0.08);
}

.snap {
  display: grid;
  grid-template-columns: 1fr 5rem 4.5rem;
  gap: 0.5rem;
  padding-block: 0.35rem;
  font-size: 0.75rem;
  border-bottom: 1px solid rgba(var(--v-theme-on-surface), 0.05);
}

.snap--head {
  color: rgba(var(--v-theme-on-surface), 0.55);
}
.stats {
  margin-block-start: 0.75rem;
  padding: 0.5rem 0.75rem;
  border-radius: 10px;
  background: rgba(var(--v-theme-primary), 0.05);
}

.stats__row {
  display: flex;
  flex-wrap: wrap;
  gap: 0.35rem 1rem;
  font-size: 0.75rem;
}

.stats__row b {
  font-variant-numeric: tabular-nums;
  font-weight: 600;
}

</style>
