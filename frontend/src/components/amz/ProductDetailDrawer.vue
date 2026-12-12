<script setup lang="ts">
/**
 * 商品详情抽屉：从推荐/探索卡片点开，按 V1 的详细卡片展示。
 *
 * 数据分两部分：
 * - 商品原生字段（品牌、BSR、包装、库存等）来自本地商品详情接口；
 * - K 线来自本地历史快照，不实时抓 Amazon。
 */
import { computed, ref, watch } from 'vue'
import { useToast } from 'vue-toastification'
import AmzCostPanel from '@/components/amz/AmzCostPanel.vue'
import AmzTrendChart from '@/components/amz/AmzTrendChart.vue'
import AmzRevisionList from '@/components/amz/AmzRevisionList.vue'
import {
  getAmzProductDetail,
  getAmzProductTrend,
  getAmzProductRevisions,
  refreshAmzProductDetail,
  type AmzProduct,
  type AmzProductDetail,
  type AmzProductTrend,
  type AmzTrendPoint,
  type AmzRevisionItem,
} from '@/api/amz'
import { useAmzSiteStore } from '@/stores'

const props = defineProps<{
  modelValue: boolean
  product: AmzProduct | null
}>()

const emit = defineEmits<{ 'update:modelValue': [boolean] }>()
const toast = useToast()
const siteStore = useAmzSiteStore()

const open = computed({
  get: () => props.modelValue,
  set: value => emit('update:modelValue', value),
})

type DetailView = Partial<AmzProductDetail> & AmzProduct & Record<string, any>

const view = ref<DetailView | null>(null)
const trend = ref<AmzProductTrend | null>(null)
const revisions = ref<AmzRevisionItem[]>([])
const revisionFocus = ref<string | null>(null)
const loading = ref(false)
const refreshing = ref(false)
const error = ref('')
const apiBase = (import.meta.env.VITE_API_BASE_URL || '/api/v1/').replace(/\/$/, '')

const imageSrc = computed(() => {
  const url = view.value?.image_url || props.product?.image_url || ''
  return url ? `${apiBase}/amz/image?url=${encodeURIComponent(url)}` : ''
})

const productUrl = computed(() => {
  if (view.value?.product_url) return view.value.product_url
  if (view.value?.url) return view.value.url
  return props.product?.asin ? `https://www.amazon.com/dp/${props.product.asin}` : ''
})

const starIcons = computed(() => {
  const rating = Number(view.value?.rating || 0)
  return Array.from({ length: 5 }, (_, index) => {
    if (rating >= index + 1) return 'mdi-star'
    if (rating >= index + 0.5) return 'mdi-star-half-full'
    return 'mdi-star-outline'
  })
})

function starsFor(value?: number | null) {
  const rating = Number(value || 0)
  return Array.from({ length: 5 }, (_, index) => {
    if (rating >= index + 1) return 'mdi-star'
    if (rating >= index + 0.5) return 'mdi-star-half-full'
    return 'mdi-star-outline'
  })
}

function formatPrice(value?: number | null) {
  if (value === null || value === undefined) return '—'
  return `$${Number(value).toFixed(2)}`
}

function formatNum(value?: number | null) {
  if (value === null || value === undefined) return '—'
  return Number(value).toLocaleString('en-US')
}

function formatDate(value?: string | null) {
  return value ? value.slice(0, 10) : '—'
}

const reviewText = computed(() => {
  const reviews = Number(view.value?.reviews || 0)
  if (reviews >= 1000000) return `${(reviews / 1000000).toFixed(1).replace('.0', '')}M`
  if (reviews >= 1000) return `${(reviews / 1000).toFixed(1).replace('.0', '')}K`
  return `${reviews}`
})

const bullets = computed<string[]>(() =>
  Array.isArray(view.value?.bullets) ? view.value.bullets.filter(Boolean) : [],
)

const aplusBlocks = computed<Array<Record<string, any>>>(() =>
  Array.isArray(view.value?.aplus_blocks) ? view.value.aplus_blocks : [],
)

const reviewItems = computed<Array<Record<string, any>>>(() =>
  Array.isArray(view.value?.reviews_list) ? view.value.reviews_list : [],
)

const attributes = computed<Array<[string, string]>>(() => {
  const value = view.value?.attributes
  if (!value || typeof value !== 'object') return []
  return Object.entries(value).filter(([, item]) => Boolean(item)) as Array<[string, string]>
})

const variationDimensions = computed<string[]>(() => {
  const dims = view.value?.variations?.dimensions
  return Array.isArray(dims) ? dims.filter(Boolean) : []
})

const variationItems = computed<Array<{ asin: string; values: string[]; selected: boolean }>>(() => {
  const items = view.value?.variations?.items
  if (!Array.isArray(items)) return []
  return items
    .filter((item: any) => item?.asin)
    .map((item: any) => ({
      asin: String(item.asin),
      values: Array.isArray(item.values) ? item.values.map(String) : [],
      selected: Boolean(item.selected),
    }))
})

const peerText = computed(() => {
  const total = view.value?.peer_count
  if (total === null || total === undefined) return '—'
  const mature = view.value?.peer_reviews_50
  return mature === null || mature === undefined ? `${total} 个` : `${total} 个 · 评论≥50 ${mature} 个`
})

const detailStatusText = computed(() => {
  const status = view.value?.detail_status
  if (status === 'ready') return '完整详情已采集'
  if (status === 'pending') return '详情排队中'
  if (status === 'fetching') return '正在抓取详情'
  if (status === 'failed') return '详情采集失败'
  return '尚无完整详情'
})

function mediaSrc(url?: string) {
  return url ? `${apiBase}/amz/image?url=${encodeURIComponent(url)}` : ''
}

function refreshDetail() {
  const asin = view.value?.asin || props.product?.asin
  if (!asin) return
  refreshing.value = true
  // 详情必须按当前国家站点抓，否则加拿大的商品会被当成美国站去请求
  refreshAmzProductDetail(asin, siteStore.siteId || undefined)
    .then(() => toast.info('已重新进入详情采集队列'))
    .catch((error: any) => toast.error(error?.response?.data?.detail || '刷新详情失败'))
    .finally(() => {
      refreshing.value = false
    })
}

const stockText = computed(() => {
  const stock = view.value?.stock
  if (stock === null || stock === undefined) return '—'
  return stock === 0 ? '无货' : String(stock)
})

const packageText = computed(() => {
  const p = view.value
  if (!p?.package_length_in || !p?.package_width_in || !p?.package_height_in) return ''
  const weight = p.package_weight_lb ? `${p.package_weight_lb} lb` : ''
  return `${p.package_length_in} × ${p.package_width_in} × ${p.package_height_in} in${weight ? ` · ${weight}` : ''}`
})


const lastSnaps = computed(() =>
  (trend.value?.points || [])
    .slice(-6)
    .reverse()
    .map(point => ({
      at: (point.captured_at || '').replace('T', ' ').slice(5, 16),
      price: point.price,
      bsr: point.bsr_root ?? point.bsr_sub ?? null,
    })),
)

const dateLabel = (iso: string) => (iso ? iso.slice(5, 10).replace('-', '/') : '')

async function load() {
  const asin = props.product?.asin
  if (!props.modelValue || !asin) return
  loading.value = true
  error.value = ''
  view.value = props.product
    ? ({ ...props.product, product_url: props.product.url } as DetailView)
    : null
  trend.value = null
  try {
    const [detail, history, revisionList] = await Promise.all([
      getAmzProductDetail(asin, siteStore.siteId || undefined),
      getAmzProductTrend(asin, 200),
      getAmzProductRevisions(asin, 100).catch(() => ({ items: [] as AmzRevisionItem[] })),
    ])
    view.value = { ...(view.value || {}), ...detail } as DetailView
    trend.value = history
    revisions.value = revisionList.items || []
    revisionFocus.value = null
  } catch (err: any) {
    error.value = err?.response?.data?.detail || err?.message || '商品详情加载失败'
  } finally {
    loading.value = false
  }
}

async function copyAsin() {
  const asin = view.value?.asin || props.product?.asin
  if (!asin) return
  try {
    await navigator.clipboard.writeText(asin)
    toast.success(`已复制 ASIN：${asin}`)
  } catch {
    toast.error('复制失败，请手动选择 ASIN')
  }
}

function openOnAmazon() {
  if (productUrl.value) window.open(productUrl.value, '_blank', 'noopener,noreferrer')
}

watch(
  () => [props.modelValue, props.product?.asin],
  ([visible]) => {
    if (visible) void load()
  },
  { immediate: true },
)
</script>

<template>
  <!--
    用 VDialog（VOverlay 体系）而不是 VNavigationDrawer：
    抽屉之所以会跑到页面顶部，是因为 VNavigationDrawer 是 position:absolute，
    它会相对最近的定位祖先（页面滚动容器）定位，滚动到第二行商品再点，
    抽屉就落在文档顶部了。VDialog 的内容会被挂到 body 级的 overlay 容器，
    天然相对视口定位，且自带遮罩、ESC、点击外部关闭与焦点管理。
  -->
  <!-- content-class 会把 class 直接落在 .v-overlay__content 上；写在 class 上只会落到 .v-overlay 根节点 -->
  <VDialog v-model="open" content-class="amz-detail-dialog" :scrim="true">
    <div class="amz-detail">
      <div class="amz-detail__header">
        <div class="amz-detail__eyebrow">AMAZON PRODUCT · {{ view?.asin || '—' }}</div>
        <div class="d-flex align-center ga-2">
          <VChip size="x-small" variant="tonal" :color="view?.detail_status === 'failed' ? 'error' : view?.detail_status === 'ready' ? 'success' : 'warning'">
            {{ detailStatusText }}
          </VChip>
          <VBtn icon="mdi-close" variant="text" size="small" @click="open = false" />
        </div>
      </div>

      <div v-if="loading && !view" class="amz-detail__loading">
        <VProgressCircular indeterminate color="primary" />
      </div>

      <template v-else-if="view">
        <div class="amz-detail__hero">
          <div class="amz-detail__media">
            <VImg v-if="imageSrc" :src="imageSrc" contain>
              <template #error>
                <VIcon icon="mdi-package-variant-closed" size="42" />
              </template>
            </VImg>
            <VIcon v-else icon="mdi-package-variant-closed" size="42" />
          </div>
          <div class="amz-detail__summary">
            <div class="amz-detail__brand">{{ view.brand || '品牌待补全' }}</div>
            <div class="amz-detail__title">{{ view.title }}</div>
            <div class="amz-detail__price-row">
              <span class="amz-detail__price">{{ formatPrice(view.price) }}</span>
              <span v-if="view.list_price && view.list_price !== view.price" class="amz-detail__list-price">
                标价 {{ formatPrice(view.list_price) }}
              </span>
            </div>
            <div class="amz-detail__rating">
              <span class="amz-detail__stars">
                <VIcon v-for="(icon, index) in starIcons" :key="index" :icon="icon" size="16" />
              </span>
              <span class="amz-detail__rating-value">{{ view.rating ? view.rating.toFixed(1) : '—' }}</span>
              <span class="amz-detail__reviews">({{ reviewText }})</span>
            </div>
            <div class="amz-detail__asin-row">
              <span class="amz-detail__asin">{{ view.asin }}</span>
              <VBtn icon="mdi-content-copy" size="x-small" variant="text" @click="copyAsin">
                <VIcon icon="mdi-content-copy" size="15" />
                <VTooltip activator="parent" location="top">复制 ASIN</VTooltip>
              </VBtn>
            </div>
          </div>
        </div>

        <div class="amz-detail__facts">
          <div class="amz-detail__fact"><span>榜单排名</span><strong>{{ formatNum(view.rank) }}</strong></div>
          <div class="amz-detail__fact">
            <span>大类排名</span>
            <strong>{{ formatNum(view.bsr_root) }}<small v-if="view.bsr_root_name"> · {{ view.bsr_root_name }}</small></strong>
          </div>
          <div class="amz-detail__fact">
            <span>子类排名</span>
            <strong>{{ formatNum(view.bsr_sub) }}<small v-if="view.bsr_sub_name"> · {{ view.bsr_sub_name }}</small></strong>
          </div>
          <div class="amz-detail__fact"><span>月销（库内）</span><strong>{{ formatNum(view.sales_30d) }}</strong></div>
          <div class="amz-detail__fact"><span>库存</span><strong>{{ stockText }}</strong></div>
          <div class="amz-detail__fact"><span>卖家</span><strong>{{ view.seller || view.merchant || '—' }}</strong></div>
          <div class="amz-detail__fact">
            <span>同类竞品</span>
            <strong>
              {{ peerText }}
              <VIcon v-if="view.peer_node_name" icon="mdi-help-circle-outline" size="13" class="ms-1">
                <VTooltip activator="parent" location="top">
                  同一细分类目（{{ view.peer_node_name }}）下本地已采集的 ASIN 数；评论≥50 的数量代表成熟链接数量
                </VTooltip>
              </VIcon>
            </strong>
          </div>
          <div class="amz-detail__fact"><span>上架时间</span><strong>{{ view.date_first_available || view.street_date || '—' }}</strong></div>
          <div class="amz-detail__fact"><span>上架天数</span><strong>{{ formatNum(view.listed_days) }}</strong></div>
          <div class="amz-detail__fact"><span>首次入库</span><strong>{{ formatDate(view.first_seen) }}</strong></div>
          <div class="amz-detail__fact"><span>最近采集</span><strong>{{ formatDate(view.last_seen) }}</strong></div>
          <div v-if="packageText" class="amz-detail__fact amz-detail__fact--wide">
            <span>包装尺寸</span><strong>{{ packageText }}</strong>
          </div>
          <div class="amz-detail__fact amz-detail__fact--wide">
            <span>当前类目</span><strong>{{ view.category_name || '—' }}</strong>
          </div>
        </div>

        <div class="amz-detail__section">
          <AmzCostPanel :asin="view.asin" :title="view.title" :price-usd="view.price" @updated="load" />
        </div>

        <div v-if="view.categories?.length" class="amz-detail__section">
          <div class="amz-detail__section-title">所属类目（{{ view.categories.length }}）</div>
          <div class="d-flex flex-wrap ga-1">
            <VChip
              v-for="category in view.categories"
              :key="category.node_id"
              size="x-small"
              variant="tonal"
              color="primary"
              :title="`node ${category.node_id} · 榜单排名 ${category.rank ?? '—'}`"
            >
              {{ category.path_names?.length ? category.path_names.join(' › ') : category.name }}
            </VChip>
          </div>
        </div>

        <div v-if="variationItems.length" class="amz-detail__section">
          <div class="amz-detail__section-title">
            变体（{{ variationItems.length }}）
            <span v-if="variationDimensions.length" class="amz-detail__section-note">
              {{ variationDimensions.join(' / ') }}
            </span>
          </div>
          <div class="amz-detail__variants">
            <a
              v-for="item in variationItems"
              :key="item.asin"
              class="amz-detail__variant"
              :class="{ 'amz-detail__variant--current': item.selected }"
              :href="`https://www.amazon.com/dp/${item.asin}`"
              target="_blank"
              rel="noreferrer"
            >
              <span class="amz-detail__variant-value">{{ item.values.join(' · ') || item.asin }}</span>
              <span class="amz-detail__variant-asin">{{ item.asin }}</span>
            </a>
          </div>
        </div>

        <div v-if="bullets.length" class="amz-detail__section">
          <div class="amz-detail__section-title">五点描述</div>
          <ol class="amz-detail__bullets">
            <li v-for="(item, index) in bullets" :key="index">{{ item }}</li>
          </ol>
        </div>

        <div v-if="view.description" class="amz-detail__section">
          <div class="amz-detail__section-title">详细描述</div>
          <p class="amz-detail__description">{{ view.description }}</p>
        </div>

        <div v-if="aplusBlocks.length" class="amz-detail__section">
          <div class="amz-detail__section-title">A+ 图文</div>
          <div class="amz-detail__aplus">
            <template v-for="(block, index) in aplusBlocks" :key="index">
              <VImg
                v-if="block.type === 'image' && block.url"
                :src="mediaSrc(block.url)"
                class="amz-detail__aplus-image"
                contain
              />
              <p v-else-if="block.type === 'text' && block.text" class="amz-detail__aplus-text">
                {{ block.text }}
              </p>
            </template>
          </div>
        </div>

        <div v-if="reviewItems.length || view.reviews_status" class="amz-detail__section">
          <div class="amz-detail__section-title">
            买家评价
            <span v-if="view.reviews_status === 'login_required'" class="amz-detail__section-note">
              评论正文需要 Amazon 登录态
            </span>
          </div>
          <div v-if="reviewItems.length" class="amz-detail__reviews">
            <div v-for="(review, index) in reviewItems" :key="index" class="amz-detail__review">
              <div class="amz-detail__review-head">
                <span class="amz-detail__stars">
                  <VIcon v-for="(icon, star) in starsFor(review.rating)" :key="star" :icon="icon" size="14" />
                </span>
                <strong>{{ review.title || '买家评价' }}</strong>
              </div>
              <p>{{ review.body }}</p>
              <div class="amz-detail__review-meta">
                {{ review.author || 'Amazon 买家' }} · {{ review.date || '时间未知' }}
                <span v-if="review.verified"> · 已验证购买</span>
              </div>
            </div>
          </div>
          <VAlert v-else type="info" variant="tonal" density="compact">
            {{
              view.reviews_status === 'login_required'
                ? '当前 Amazon Cookie 没有登录，已采集星级和评价数，但评论正文需要登录后才能读取。'
                : view.reviews_status === 'none'
                  ? '该商品暂无买家评价。'
                  : view.reviews_error || '评论暂不可用。'
            }}
          </VAlert>
        </div>

        <div v-if="attributes.length" class="amz-detail__section">
          <div class="amz-detail__section-title">商品属性</div>
          <div class="amz-detail__attributes">
            <div v-for="[key, value] in attributes" :key="key" class="amz-detail__attribute">
              <span>{{ key }}</span>
              <strong>{{ value }}</strong>
            </div>
          </div>
        </div>

        <div class="amz-detail__section">
          <div class="amz-detail__chart-head">
            <div class="amz-detail__section-title">历史走势</div>
          </div>
          <AmzTrendChart
            :points="trend?.points || []"
            :revisions="revisions"
            :loading="loading"
            @select-revision="revisionFocus = $event.captured_at"
          />
        </div>

        <div v-if="revisions.length" class="amz-detail__section">
          <AmzRevisionList :items="revisions" :focus-at="revisionFocus" />
        </div>

        <div v-if="lastSnaps.length" class="amz-detail__section">
          <div class="amz-detail__section-title">最近快照</div>
          <div class="amz-detail__snaps">
            <div class="amz-detail__snap amz-detail__snap--head">
              <span>时间</span>
              <span class="text-end">价格</span>
              <span class="text-end">BSR</span>
            </div>
            <div v-for="(item, index) in lastSnaps" :key="index" class="amz-detail__snap">
              <span class="text-medium-emphasis">{{ item.at }}</span>
              <span class="text-end">{{ formatPrice(item.price) }}</span>
              <span class="text-end">{{ item.bsr ? '#' + formatNum(item.bsr) : '—' }}</span>
            </div>
          </div>
        </div>

        <div class="amz-detail__actions">
          <VBtn
            color="primary"
            variant="flat"
            size="small"
            prepend-icon="mdi-open-in-new"
            :disabled="!productUrl"
            @click="openOnAmazon"
          >
            打开亚马逊页面
          </VBtn>
          <VBtn color="secondary" variant="tonal" size="small" prepend-icon="mdi-content-copy" @click="copyAsin">
            复制 ASIN
          </VBtn>
          <VBtn
            color="secondary"
            variant="text"
            size="small"
            prepend-icon="mdi-cloud-download-outline"
            :loading="refreshing"
            @click="refreshDetail"
          >
            刷新详情
          </VBtn>
          <span v-if="error" class="text-caption text-error">{{ error }}</span>
        </div>
      </template>

      <VAlert v-else variant="tonal" type="error" class="ma-5">
        {{ error || '商品详情不可用' }}
      </VAlert>
    </div>
  </VDialog>
</template>

<style lang="scss">
/* 非 scoped：content-class 把 .amz-detail-dialog 落在 .v-overlay__content 上，元素不属于本组件作用域。
   改成贴右侧满高的面板，滚动交给内部 .amz-detail，抽屉位置永远相对视口。
   选择器刻意加上 .v-overlay 前缀，压过 Vuetify 自带 .v-dialog > .v-overlay__content 的居中/最大宽度。 */
.v-overlay .v-overlay__content.amz-detail-dialog {
  display: flex;
  flex-direction: column;
  align-self: stretch;
  inline-size: min(900px, 96vw);
  max-inline-size: min(900px, 96vw);
  block-size: 100dvh;
  max-block-size: 100dvh;
  /* Vuetify 默认靠 inset:0 + margin:auto 居中，这里改成贴右边 */
  inset-inline-start: auto;
  inset-inline-end: 0;
  margin-block: 0;
  margin-inline: 0;
  border-radius: 0;
  background: rgb(var(--v-theme-surface));
  box-shadow: -2px 0 24px rgba(0, 0, 0, 0.18);
  overflow: hidden;
}

@media (max-width: 600px) {
  .v-overlay .v-overlay__content.amz-detail-dialog {
    inline-size: 100vw;
    max-inline-size: 100vw;
  }
}
</style>

<style scoped lang="scss">
.amz-detail {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  box-sizing: border-box;
  min-block-size: 0;
  /* 面板本身不滚动，滚动条在内容区，标题栏用 sticky 吸顶 */
  overflow-x: hidden;
  overflow-y: auto;
  overscroll-behavior: contain;
  scrollbar-gutter: stable;
  padding: 0 1.25rem calc(2rem + env(safe-area-inset-bottom, 0px));
  background: rgb(var(--v-theme-surface));
}

.amz-detail__header {
  position: sticky;
  z-index: 4;
  inset-block-start: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  margin-inline: -1.25rem;
  margin-block-end: 0.85rem;
  padding-block: calc(env(safe-area-inset-top, 0px) + 0.85rem) 0.65rem;
  padding-inline: 1.25rem;
  background: rgb(var(--v-theme-surface));
  box-shadow: 0 1px 0 rgba(var(--v-border-color), 0.18);
}

.amz-detail__eyebrow {
  color: rgb(var(--v-theme-warning));
  font-size: 10px;
  font-weight: 800;
  letter-spacing: 0.13em;
}

.amz-detail__loading {
  display: grid;
  place-items: center;
  block-size: 220px;
}

.amz-detail__hero {
  display: flex;
  gap: 1rem;
}

.amz-detail__media {
  display: grid;
  place-items: center;
  flex: 0 0 clamp(104px, 22vh, 152px);
  inline-size: clamp(104px, 22vh, 152px);
  block-size: clamp(104px, 22vh, 152px);
  overflow: hidden;
  border: 1px solid rgba(var(--v-border-color), 0.25);
  border-radius: 14px;
  background: #fff;
}

.amz-detail__media .v-img {
  inline-size: 100%;
  block-size: 100%;
  mix-blend-mode: multiply;
}

.amz-detail__summary {
  min-inline-size: 0;
  flex: 1 1 auto;
}

.amz-detail__brand {
  overflow: hidden;
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.amz-detail__title {
  display: -webkit-box;
  margin-block: 0.2rem 0.55rem;
  overflow: hidden;
  font-size: 0.95rem;
  font-weight: 700;
  line-height: 1.45;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 4;
  line-clamp: 4;
}

.amz-detail__price-row {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 0.45rem;
}

.amz-detail__price {
  color: rgb(var(--v-theme-primary));
  font-size: 1.5rem;
  font-weight: 800;
}

.amz-detail__list-price {
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 11px;
  text-decoration: line-through;
}

.amz-detail__rating {
  display: flex;
  align-items: center;
  gap: 0.3rem;
  margin-block-start: 0.35rem;
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 12px;
}

.amz-detail__stars {
  display: inline-flex;
  color: rgb(var(--v-theme-warning));
}

.amz-detail__rating-value {
  color: rgb(var(--v-theme-on-surface));
  font-weight: 700;
}

.amz-detail__asin-row {
  display: flex;
  align-items: center;
  gap: 0.15rem;
  margin-block-start: 0.35rem;
}

.amz-detail__asin {
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 11px;
  letter-spacing: 0.02em;
}

.amz-detail__facts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.7rem 1rem;
  align-content: start;
  margin-block-start: 1rem;
  padding-block: 0.9rem;
  border-block: 1px solid rgba(var(--v-border-color), 0.25);
}

.amz-detail__fact {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 0.5rem;
  min-block-size: 1.35rem;
  min-inline-size: 0;
  font-size: 12px;
  line-height: 1.3;
}

.amz-detail__fact span {
  flex: none;
  color: rgb(var(--v-theme-on-surface-variant));
}

.amz-detail__fact strong {
  overflow: hidden;
  font-weight: 600;
  text-align: end;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.amz-detail__fact strong small {
  color: rgb(var(--v-theme-on-surface-variant));
  font-weight: 500;
}

.amz-detail__fact--wide {
  grid-column: 1 / -1;
}

.amz-detail__section {
  margin-block-start: 1rem;
}

.amz-detail__section-title {
  margin-block-end: 0.45rem;
  font-size: 12px;
  font-weight: 700;
}

.amz-detail__section-note {
  margin-inline-start: 0.35rem;
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 10px;
  font-weight: 500;
}

.amz-detail__variants {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem;
}

.amz-detail__variant {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-inline-size: 92px;
  padding: 0.35rem 0.5rem;
  text-decoration: none;
  border: 1px solid rgba(var(--v-border-color), 0.3);
  border-radius: 8px;
  transition: border-color 0.15s ease;
}

.amz-detail__variant:hover {
  border-color: rgba(var(--v-theme-primary), 0.55);
}

.amz-detail__variant--current {
  border-color: rgba(var(--v-theme-primary), 0.75);
  background: rgba(var(--v-theme-primary), 0.08);
}

.amz-detail__variant-value {
  overflow: hidden;
  color: rgb(var(--v-theme-on-surface));
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.amz-detail__variant-asin {
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 10px;
  letter-spacing: 0.02em;
}

.amz-detail__bullets {
  margin: 0;
  padding-inline-start: 1.15rem;
  color: rgb(var(--v-theme-on-surface));
  font-size: 12px;
  line-height: 1.65;
}

.amz-detail__bullets li + li {
  margin-block-start: 0.35rem;
}

.amz-detail__description {
  max-block-size: 220px;
  margin: 0;
  overflow: auto;
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 12px;
  line-height: 1.7;
  white-space: pre-wrap;
}

.amz-detail__aplus {
  display: flex;
  flex-direction: column;
  gap: 0.45rem;
}

.amz-detail__aplus-image {
  inline-size: 100%;
  max-block-size: 280px;
  border-radius: 8px;
  background: #fff;
}

.amz-detail__aplus-text {
  margin: 0;
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 12px;
  line-height: 1.65;
}

.amz-detail__reviews {
  display: flex;
  flex-direction: column;
  gap: 0.65rem;
  max-block-size: 380px;
  overflow: auto;
}

.amz-detail__review {
  padding: 0.65rem 0.75rem;
  border: 1px solid rgba(var(--v-border-color), 0.25);
  border-radius: 10px;
  background: rgba(var(--v-theme-on-surface), 0.02);
}

.amz-detail__review-head {
  display: flex;
  align-items: center;
  gap: 0.45rem;
  font-size: 12px;
}

.amz-detail__review p {
  margin: 0.35rem 0 0;
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 12px;
  line-height: 1.55;
}

.amz-detail__review-meta {
  margin-block-start: 0.3rem;
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 10px;
}

.amz-detail__attributes {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.35rem 1rem;
  padding: 0.55rem 0.7rem;
  border-radius: 10px;
  background: rgba(var(--v-theme-on-surface), 0.03);
}

.amz-detail__attribute {
  display: flex;
  justify-content: space-between;
  gap: 0.5rem;
  min-inline-size: 0;
  font-size: 11px;
}

.amz-detail__attribute span {
  flex: none;
  color: rgb(var(--v-theme-on-surface-variant));
}

.amz-detail__attribute strong {
  overflow: hidden;
  font-weight: 600;
  text-align: end;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.amz-detail__chart-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
}

.amz-detail__chart-sub {
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 11px;
}

.amz-detail__chart {
  padding: 0.5rem 0.7rem;
  border-radius: 10px;
  background: rgba(var(--v-theme-on-surface), 0.03);
}


.amz-detail__hint {
  margin-block-start: 0.3rem;
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 10px;
}

.amz-detail__snaps {
  border-block-start: 1px solid rgba(var(--v-border-color), 0.2);
}

.amz-detail__snap {
  display: grid;
  grid-template-columns: 1fr 5rem 4.5rem;
  gap: 0.5rem;
  padding-block: 0.35rem;
  border-block-end: 1px solid rgba(var(--v-border-color), 0.1);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}

.amz-detail__snap--head {
  color: rgb(var(--v-theme-on-surface-variant));
}

.amz-detail__actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.5rem;
  margin-block-start: 1.15rem;
}
</style>
