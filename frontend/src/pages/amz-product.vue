<script setup lang="ts">
/**
 * 商品详情页（页面式）。
 *
 * 结构、栅格与右侧事实栏完全照 MoviePilot-Frontend 的
 * `src/views/discover/MediaDetailView.vue`：背景大图 + 海报 / 标题 / 操作按钮
 * 的 media-header，左简介 + 右 media-facts 的 media-overview，下面是横滑区块。
 * 只把数据源从 TMDB 换成 AMZ 商品，并按商品语义替换区块标题与按钮。
 */
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useToast } from 'vue-toastification'
import {
  addAmzLibraryItem,
  getAmzLibrary,
  getAmzProductDetail,
  getAmzProductRelated,
  getAmzProductRevisions,
  getAmzProductTrend,
  refreshAmzProductDetail,
  removeAmzLibraryItem,
} from '@/api/amz'
import type { AmzRevisionItem, AmzTrendPoint } from '@/api/amz'
import AmzTrendChart from '@/components/amz/AmzTrendChart.vue'
import AmzRevisionList from '@/components/amz/AmzRevisionList.vue'
import AmzCostPanel from '@/components/amz/AmzCostPanel.vue'
import VirtualSlideView from '@/components/slide/VirtualSlideView.vue'
import { useAmzSiteStore } from '@/stores'

const route = useRoute()
const router = useRouter()
const siteStore = useAmzSiteStore()
const toast = useToast()

const asin = computed(() => String(route.query.asin || '').trim().toUpperCase())
const siteId = computed(() => {
  const fromQuery = Number(route.query.site_id || 0)
  return fromQuery > 0 ? fromQuery : siteStore.siteId || 1
})

const detail = ref<Record<string, any> | null>(null)
const points = ref<AmzTrendPoint[]>([])
const revisions = ref<AmzRevisionItem[]>([])
const related = ref<Record<string, any>>({})
const loading = ref(false)
const relatedLoading = ref(true)
const error = ref('')
const inWatchlist = ref(false)
const busy = ref('')

const title = computed(() => String(detail.value?.title || '商品详情'))
const heroImage = computed(() => {
  const images = detail.value?.images
  if (Array.isArray(images) && images.length) return images[0]
  return detail.value?.image_url || ''
})
const posterImage = computed(() => detail.value?.image_url || heroImage.value)
/** 商品主图是方图且常有多张，竖版海报位需要按顺序可切换。 */
const imageList = computed<string[]>(() => {
  const raw = Array.isArray(detail.value?.images) ? detail.value!.images : []
  const cleaned = raw.filter((url: any) => typeof url === 'string' && url.trim())
  if (!cleaned.length) return posterImage.value ? [posterImage.value] : []
  return Array.from(new Set(cleaned)).slice(0, 8)
})
const activeImage = ref('')
const displayImage = computed(() => activeImage.value || posterImage.value)
watch(
  imageList,
  (list) => {
    activeImage.value = list[0] || ''
  },
  { immediate: true },
)
const amazonUrl = computed(
  () => String(detail.value?.product_url || `https://www.amazon.com/dp/${asin.value}`),
)
const rating = computed(() => Number(detail.value?.rating || 0))
const reviews = computed(() => Number(detail.value?.reviews || 0))
const price = computed(() => (detail.value?.price == null ? null : Number(detail.value.price)))
const priceText = computed(() => (price.value == null ? '—' : `$${price.value.toFixed(2)}`))
const bullets = computed<string[]>(() => (Array.isArray(detail.value?.bullets) ? detail.value!.bullets : []))
const attributes = computed<Record<string, any>>(() =>
  detail.value?.attributes && typeof detail.value.attributes === 'object' ? detail.value.attributes : {},
)
const aplusBlocks = computed<any[]>(() =>
  Array.isArray(detail.value?.aplus_blocks) ? detail.value!.aplus_blocks : [],
)
/** 采集到的 description 常是 A+ 图集的分页按钮文案，这类噪声不作为商品简介展示。 */
const description = computed(() => {
  const raw = String(detail.value?.description || '').trim()
  if (!raw || raw.length < 20) return ''
  if (/^(previous page\s*)?(next page\s*)+$/i.test(raw)) return ''
  if (/^(previous|next) page$/i.test(raw)) return ''
  return raw
})
const categoryText = computed(() => {
  const path = detail.value?.category_path
  if (Array.isArray(path) && path.length) return path.join(' › ')
  return String(detail.value?.category_name || '')
})

/** 详情页「搜索资源」的位置换成 1688：图搜 + 标题词搜。 */
const imageSearchUrl = computed(
  () =>
    `https://s.1688.com/youyuan/index.htm?tab=imageSearch${
      posterImage.value ? `&imageAddress=${encodeURIComponent(posterImage.value)}` : ''
    }`,
)
const keywordUrl = computed(() => {
  const raw = title.value === '商品详情' ? '' : title.value
  const cleaned = raw
    .replace(/\([^)]*\)/g, ' ')
    .replace(/["'“”‘’]/g, ' ')
    .replace(/[|,/\\·•\-–—:;]+/g, ' ')
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 10)
    .join(' ')
  return cleaned ? `https://s.1688.com/selloffer/offer_search.htm?keywords=${encodeURIComponent(cleaned)}` : ''
})

/** 右栏事实表：只放静态指标。 */
const facts = computed(() => {
  const d = detail.value || {}
  const rows: { label: string; value: string; num?: boolean }[] = []
  const push = (label: string, value: any, num = false) => {
    if (value === null || value === undefined || value === '' || value === 0) return
    rows.push({ label, value: String(value), num })
  }
  push('ASIN', d.asin, true)
  push('价格', priceText.value, true)
  push('评分', rating.value ? `${rating.value.toFixed(1)} / 5` : '', true)
  push('评论数', reviews.value ? reviews.value.toLocaleString() : '', true)
  push('大类排名', d.bsr_root ? `#${Number(d.bsr_root).toLocaleString()}` : '', true)
  push('大类', d.bsr_root_name)
  push('子类排名', d.bsr_sub ? `#${Number(d.bsr_sub).toLocaleString()}` : '', true)
  push('子类', d.bsr_sub_name)
  push('库存', d.stock ? Number(d.stock).toLocaleString() : '', true)
  push('最近采集', d.detail_fetched_at ? String(d.detail_fetched_at).slice(0, 16).replace('T', ' ') : '', true)
  return rows
})

/** 左栏「演职人员」的位置换成运营事实，与右栏事实表互补不重复。 */
const crewFacts = computed(() => {
  const d = detail.value || {}
  const rows: { label: string; value: string; num?: boolean }[] = []
  const push = (label: string, value: any, num = false) => {
    if (value === null || value === undefined || value === '' || value === 0) return
    rows.push({ label, value: String(value), num })
  }
  push('品牌', d.brand)
  push('卖家', d.seller)
  push('月销（库内）', d.sales_30d ? Number(d.sales_30d).toLocaleString() : '', true)
  push('上架天数', d.listed_days ? `${d.listed_days} 天` : '', true)
  push('首次入库', d.first_seen ? String(d.first_seen).slice(0, 10) : '', true)
  push('同类竞品', d.peer_count ? `${d.peer_count} 个` : '', true)
  return rows
})

const variants = computed(() => {
  const fromRelated = related.value?.variants
  if (fromRelated && Array.isArray(fromRelated.items) && fromRelated.items.length) return fromRelated
  const fromDetail = detail.value?.variations
  if (fromDetail && Array.isArray(fromDetail.items) && fromDetail.items.length) return fromDetail
  return {}
})
const variantItems = computed<any[]>(() => (Array.isArray(variants.value?.items) ? variants.value.items : []))
const adItems = computed<any[]>(() => (Array.isArray(related.value?.ads) ? related.value.ads : []))
const similarItems = computed<any[]>(() => (Array.isArray(related.value?.similar) ? related.value.similar : []))
// 来源标记：amazon 表示详情页区块实时解析，local 表示同细分类目本地采样兜底。
const adsFromAmazon = computed(() => related.value?.sources?.ads === 'amazon')
const similarFromAmazon = computed(() => related.value?.sources?.similar === 'amazon')

function money(value: any) {
  return value == null ? '—' : `$${Number(value).toFixed(2)}`
}

async function loadDetail() {
  if (!asin.value) {
    error.value = '缺少 ASIN 参数'
    return
  }
  loading.value = true
  error.value = ''
  try {
    const [info, trend, rev] = await Promise.all([
      getAmzProductDetail(asin.value, siteId.value),
      getAmzProductTrend(asin.value, 200).catch(() => ({ points: [] } as any)),
      getAmzProductRevisions(asin.value, 100).catch(() => ({ items: [] as AmzRevisionItem[] })),
    ])
    detail.value = info as any
    points.value = trend?.points || []
    revisions.value = rev?.items || []
    document.title = `${info?.title || asin.value} - AmzPilot`
  } catch (err: any) {
    error.value = err?.response?.data?.detail || err?.message || '商品详情加载失败'
  } finally {
    loading.value = false
  }
}

/** 横滑三区块单独加载：接口在采集高峰期可能变慢，不能拖住整个详情页。 */
async function loadRelated() {
  if (!asin.value) return
  relatedLoading.value = true
  try {
    const data = await getAmzProductRelated(asin.value, siteId.value, 20)
    related.value = (data as any) || {}
  } catch (err) {
    console.warn('[amz-product] related 加载失败', err)
    related.value = {}
  } finally {
    relatedLoading.value = false
  }
}

async function loadWatchlistState() {
  try {
    const resp = await getAmzLibrary('watchlist', siteId.value, 1, 30)
    inWatchlist.value = (resp?.items || []).some((item: any) => item.asin === asin.value)
  } catch {
    inWatchlist.value = false
  }
}

async function toggleWatchlist() {
  if (busy.value) return
  busy.value = 'watchlist'
  try {
    if (inWatchlist.value) {
      await removeAmzLibraryItem('watchlist', asin.value, siteId.value)
      inWatchlist.value = false
      toast.success('已移出自选库')
    } else {
      await addAmzLibraryItem('watchlist', asin.value, siteId.value)
      inWatchlist.value = true
      toast.success('已加入自选库，详情会自动排队采集')
    }
  } catch (err: any) {
    toast.error(err?.response?.data?.detail || '操作失败')
  } finally {
    busy.value = ''
  }
}

async function refreshDetail() {
  if (busy.value) return
  busy.value = 'refresh'
  try {
    await refreshAmzProductDetail(asin.value, siteId.value)
    toast.success('已进入详情采集队列')
  } catch (err: any) {
    toast.error(err?.response?.data?.detail || '刷新失败')
  } finally {
    busy.value = ''
  }
}

function openAmazon() {
  window.open(amazonUrl.value, '_blank', 'noopener')
}

function openVariant(item: any) {
  if (!item?.asin || item.asin === asin.value) return
  router.push({ path: '/amz/product', query: { asin: item.asin, site_id: String(siteId.value) } })
}

function openProduct(item: any) {
  if (!item?.asin) return
  router.push({ path: '/amz/product', query: { asin: item.asin, site_id: String(siteId.value) } })
}

function copyAsin() {
  navigator.clipboard
    .writeText(asin.value)
    .then(() => toast.success(`已复制 ASIN：${asin.value}`))
    .catch(() => toast.error('复制失败'))
}

watch(
  () => [asin.value, siteId.value],
  () => {
    detail.value = null
    points.value = []
    related.value = {}
    void loadDetail()
    void loadRelated()
    void loadWatchlistState()
  },
  { immediate: true },
)

</script>

<template>
  <div class="media-detail-root max-w-8xl mx-auto px-4">
    <template v-if="heroImage">
      <div class="vue-media-back vue-media-back-image absolute left-0 top-0 w-full h-96">
        <VImg class="h-96" position="top" :src="heroImage" cover />
      </div>
      <div class="vue-media-back vue-media-back-overlay absolute left-0 top-0 w-full h-96" />
    </template>

    <div class="media-page">
      <VAlert v-if="error" type="error" variant="tonal" class="mb-4" closable @click:close="error = ''">
        {{ error }}
        <template #append>
          <VBtn size="small" variant="text" @click="loadDetail">重试</VBtn>
        </template>
      </VAlert>

      <div class="media-header">
        <div class="media-poster">
          <div class="media-poster-frame">
            <VImg v-if="displayImage" :src="displayImage" class="media-poster-blur" cover />
            <VImg :src="displayImage" contain class="media-poster-img">
              <template #placeholder>
                <div class="w-full h-full">
                  <VSkeletonLoader class="media-poster-skeleton" />
                </div>
              </template>
            </VImg>
          </div>
          <div v-if="imageList.length > 1" class="media-poster-thumbs">
            <button
              v-for="img in imageList"
              :key="img"
              type="button"
              class="media-poster-thumb"
              :class="{ 'media-poster-thumb--active': img === displayImage }"
              @click="activeImage = img"
            >
              <VImg :src="img" cover class="media-poster-thumb-img" />
            </button>
          </div>
        </div>

        <div class="media-title">
          <div v-if="inWatchlist" class="media-status">
            <span class="media-status-badge">已在自选库</span>
          </div>
          <h1 class="d-flex flex-column flex-lg-row align-baseline justify-center justify-lg-start">
            <div class="align-self-center align-self-lg-end">{{ title }}</div>
            <div class="num text-lg align-self-center align-self-lg-end">（{{ asin }}）</div>
          </h1>
          <span class="media-attributes">
            <span class="num">{{ priceText }}</span>
            <span v-if="rating" class="mx-1">|</span>
            <span v-if="rating" class="num">★ {{ rating.toFixed(1) }}（{{ reviews }}）</span>
            <span v-if="categoryText" class="mx-1">|</span>
            <span v-if="categoryText">{{ categoryText }}</span>
          </span>
        </div>

        <div class="media-actions">
          <VBtn
            class="media-action-button media-action-button--primary"
            :color="inWatchlist ? 'error' : 'primary'"
            variant="flat"
            rounded="pill"
            :loading="busy === 'watchlist'"
            @click="toggleWatchlist"
          >
            <template #prepend>
              <VIcon :icon="inWatchlist ? 'mdi-heart' : 'mdi-heart-outline'" />
            </template>
            {{ inWatchlist ? '移出自选' : '加自选' }}
          </VBtn>

          <div class="media-action-secondary media-action-secondary--2">
            <VBtn variant="tonal" color="warning" class="media-action-button" rounded="pill">
              <template #prepend>
                <VIcon icon="mdi-magnify" />
              </template>
              搜 1688
              <VMenu activator="parent" close-on-content-click>
                <VList>
                  <VListItem :href="imageSearchUrl" target="_blank" rel="noreferrer">
                    <VListItemTitle>按主图搜货</VListItemTitle>
                  </VListItem>
                  <VListItem v-if="keywordUrl" :href="keywordUrl" target="_blank" rel="noreferrer">
                    <VListItemTitle>按标题搜货</VListItemTitle>
                  </VListItem>
                </VList>
              </VMenu>
            </VBtn>

            <VBtn variant="tonal" color="info" class="media-action-button" rounded="pill" @click="openAmazon">
              <template #prepend>
                <VIcon icon="mdi-shopping-outline" />
              </template>
              打开亚马逊
            </VBtn>

            <VBtn
              variant="tonal"
              color="success"
              class="media-action-button"
              rounded="pill"
              :loading="busy === 'refresh'"
              @click="refreshDetail"
            >
              <template #prepend>
                <VIcon icon="mdi-refresh" />
              </template>
              刷新详情
            </VBtn>
          </div>
        </div>
      </div>

      <div class="media-overview">
        <div class="media-overview-left">
          <h2 class="media-section-title">历史走势</h2>
          <div class="media-overview-card">
            <AmzTrendChart :points="points" :revisions="revisions" :loading="loading" />
          </div>

          <h2 class="media-section-title">商品概览</h2>
          <div class="media-overview-card">
            <p v-if="description">{{ description }}</p>
            <ul v-if="crewFacts.length" class="media-crew">
              <li v-for="fact in crewFacts" :key="fact.label">
                <span>{{ fact.label }}</span>
                <span :class="fact.num ? 'crew-name num' : 'crew-name'">{{ fact.value }}</span>
              </li>
            </ul>
            <div class="mt-6">
              <a class="mb-2 mr-2 inline-flex last:mr-0" :href="amazonUrl" target="_blank" rel="noopener noreferrer">
                <div class="media-source-link-chip inline-flex cursor-pointer items-center rounded-full border border-[var(--mp-border)] bg-[var(--mp-muted)] px-2.5 py-1 text-sm text-[var(--mp-fg)] transition hover:border-[var(--mp-input)] hover:bg-[var(--mp-list-row-hover)]">
                  <VIcon icon="mdi-link" size="16" />
                  <span class="ms-1">Amazon</span>
                </div>
              </a>
              <a
                v-if="keywordUrl"
                class="mb-2 mr-2 inline-flex last:mr-0"
                :href="keywordUrl"
                target="_blank"
                rel="noopener noreferrer"
              >
                <div class="media-source-link-chip inline-flex cursor-pointer items-center rounded-full border border-[var(--mp-border)] bg-[var(--mp-muted)] px-2.5 py-1 text-sm text-[var(--mp-fg)] transition hover:border-[var(--mp-input)] hover:bg-[var(--mp-list-row-hover)]">
                  <VIcon icon="mdi-link" size="16" />
                  <span class="ms-1">1688</span>
                </div>
              </a>
              <div class="mb-2 mr-2 inline-flex last:mr-0" @click="copyAsin">
                <div class="media-source-link-chip inline-flex cursor-pointer items-center rounded-full border border-[var(--mp-border)] bg-[var(--mp-muted)] px-2.5 py-1 text-sm text-[var(--mp-fg)] transition hover:border-[var(--mp-input)] hover:bg-[var(--mp-list-row-hover)]">
                  <VIcon icon="mdi-content-copy" size="16" />
                  <span class="ms-1">复制 ASIN</span>
                </div>
              </div>
            </div>
          </div>

          <template v-if="bullets.length">
            <h2 class="media-section-title">五点描述</h2>
            <div class="media-overview-card">
              <ul class="amz-detail-bullets">
                <li v-for="(line, index) in bullets" :key="index">{{ line }}</li>
              </ul>
            </div>
          </template>

          <template v-if="Object.keys(attributes).length">
            <h2 class="media-section-title">商品属性</h2>
            <div class="media-overview-card">
              <ul class="media-crew">
                <li v-for="(value, key) in attributes" :key="key">
                  <span>{{ key }}</span>
                  <span class="crew-name">{{ Array.isArray(value) ? value.join(' / ') : value }}</span>
                </li>
              </ul>
            </div>
          </template>

          <template v-if="aplusBlocks.length">
            <h2 class="media-section-title">A+ 图文</h2>
            <div class="media-overview-card amz-detail-aplus">
              <div v-for="(block, index) in aplusBlocks" :key="index" class="amz-detail-aplus__row">
                <VImg v-if="block.image || block.url" :src="block.image || block.url" cover class="amz-detail-aplus__img" />
                <p v-if="block.text">{{ block.text }}</p>
              </div>
            </div>
          </template>

          <template v-if="revisions.length">
            <h2 class="media-section-title">内容变更记录</h2>
            <div class="media-overview-card">
              <AmzRevisionList :items="revisions" />
            </div>
          </template>
        </div>

        <div class="media-overview-right">
          <div class="media-facts">
            <div v-if="rating" class="media-ratings">
              <VRating :model-value="rating" density="compact" length="5" class="ma-2" readonly />
            </div>
            <div v-for="fact in facts" :key="`fact-${fact.label}`" class="media-fact">
              <span>{{ fact.label }}</span>
              <span class="media-fact-value" :class="{ num: fact.num }">{{ fact.value }}</span>
            </div>
          </div>

          <div class="media-overview-card amz-cost-card">
            <AmzCostPanel :asin="asin" :title="title" :price-usd="price" @updated="loadDetail" />
          </div>
        </div>
      </div>

      <div v-if="variantItems.length">
        <VirtualSlideView
          :items="variantItems"
          :min-item-width="140"
          :item-gap="16"
          :loading="relatedLoading && !variantItems.length && !adItems.length && !similarItems.length"
          :get-item-key="(item: any) => item.asin"
        >
          <template #title>
            <h2 class="media-section-title">变体<span class="text-medium-emphasis text-body-2 ms-2">{{ variants.count }} 个</span></h2>
          </template>
          <template #item="{ item }">
            <div class="amz-rail-card" :class="{ 'amz-rail-card--active': item.selected }" @click="openVariant(item)">
              <VImg :src="item.image_url" cover class="amz-rail-card__img" />
              <div class="amz-rail-card__body">
                <div class="amz-rail-card__title">{{ (item.values || []).join(' · ') || item.asin }}</div>
                <div class="amz-rail-card__meta num">{{ money(item.price) }}</div>
              </div>
            </div>
          </template>
          <template #loading="{ itemWidth }">
            <div v-for="i in 6" :key="i" :style="{ width: `${itemWidth}px` }">
              <VCard class="outline-none overflow-hidden">
                <div style="padding-bottom: 100%"></div>
              </VCard>
            </div>
          </template>
        </VirtualSlideView>
      </div>

      <div v-if="adItems.length">
        <VirtualSlideView
          :items="adItems"
          :min-item-width="150"
          :item-gap="16"
          :loading="relatedLoading && !variantItems.length && !adItems.length && !similarItems.length"
          :get-item-key="(item: any) => item.asin"
        >
          <template #title>
            <h2 class="media-section-title">
              推荐
              <span class="text-medium-emphasis text-body-2 ms-2">{{ adsFromAmazon ? '亚马逊广告位' : '同细分类目 · 本地已采商品' }}</span>
            </h2>
          </template>
          <template #item="{ item }">
            <div class="amz-rail-card" @click="openProduct(item)">
              <VImg :src="item.image_url" cover class="amz-rail-card__img" />
              <div class="amz-rail-card__body">
                <div class="amz-rail-card__title">{{ item.title }}</div>
                <div class="amz-rail-card__meta num">
                  {{ money(item.price) }}
                  <span v-if="item.bsr_sub"> · #{{ Number(item.bsr_sub).toLocaleString() }}</span>
                </div>
              </div>
            </div>
          </template>
        </VirtualSlideView>
      </div>

      <div v-if="similarItems.length">
        <VirtualSlideView
          :items="similarItems"
          :min-item-width="150"
          :item-gap="16"
          :loading="relatedLoading && !variantItems.length && !adItems.length && !similarItems.length"
          :get-item-key="(item: any) => item.asin"
        >
          <template #title>
            <h2 class="media-section-title">
              相似产品
              <span class="text-medium-emphasis text-body-2 ms-2">{{ similarFromAmazon ? '亚马逊详情页相似位' : '同细分类目 · 价格相近' }}</span>
            </h2>
          </template>
          <template #item="{ item }">
            <div class="amz-rail-card" @click="openProduct(item)">
              <VImg :src="item.image_url" cover class="amz-rail-card__img" />
              <div class="amz-rail-card__body">
                <div class="amz-rail-card__title">{{ item.title }}</div>
                <div class="amz-rail-card__meta num">
                  {{ money(item.price) }}
                  <span v-if="item.rating"> · ★{{ Number(item.rating).toFixed(1) }}</span>
                </div>
              </div>
            </div>
          </template>
        </VirtualSlideView>
      </div>
    </div>
  </div>
</template>

<style lang="scss" scoped>
:global(.page-content-container > .main-content-wrapper:has(.media-detail-root)) {
  inline-size: 100% !important;
  min-inline-size: 0;
}

.vue-media-back {
  --media-backdrop-edge-opacity: 1;

  z-index: 0;
  pointer-events: none;
  background-image:
    linear-gradient(
      180deg,
      rgba(var(--v-theme-background), 0) 50%,
      rgba(var(--v-theme-background), var(--media-backdrop-edge-opacity)) 100%
    ),
    linear-gradient(
      0deg,
      rgba(var(--v-theme-background), 0) 80%,
      rgba(var(--v-theme-background), var(--media-backdrop-edge-opacity)) 100%
    ),
    linear-gradient(
      90deg,
      rgba(var(--v-theme-background), 0) 50%,
      rgba(var(--v-theme-background), var(--media-backdrop-edge-opacity)) 100%
    ),
    linear-gradient(
      270deg,
      rgba(var(--v-theme-background), 0) 50%,
      rgba(var(--v-theme-background), var(--media-backdrop-edge-opacity)) 100%
    );
  margin-block-start: calc(-70px - env(safe-area-inset-top));
}

.vue-media-back-image {
  background-image: none;
  filter: blur(2px);
  opacity: 0.55;
  /* 高度固定 384px，图片硬切边会在 header 下方留一道横线，用纵向 + 横向渐隐收掉。 */
  -webkit-mask-image:
    linear-gradient(to bottom, #000 0%, #000 55%, transparent 96%),
    linear-gradient(to right, transparent 0%, #000 6%, #000 94%, transparent 100%);
  mask-image:
    linear-gradient(to bottom, #000 0%, #000 55%, transparent 96%),
    linear-gradient(to right, transparent 0%, #000 6%, #000 94%, transparent 100%);
  -webkit-mask-composite: source-in;
  mask-composite: intersect;
}

.media-page {
  position: relative;
  z-index: 1;
  background-position: 50%;
  background-size: cover;
  margin-block-start: calc(-4rem - env(safe-area-inset-top));
  margin-inline: -1rem;
  padding-block: calc(4rem + env(safe-area-inset-top)) var(--mp-bottom-clearance);
  padding-inline: 1rem;
}

.media-header {
  display: flex;
  flex-direction: column;
  align-items: center;
  padding-block-start: 1rem;
}

@media (width >= 1280px) {
  .media-header {
    display: grid;
    grid-template-columns: auto minmax(0, 1fr) minmax(0, 26rem);
    align-items: flex-end;
    column-gap: 1rem;
  }
}

.media-poster {
  overflow: hidden;
  border: 1px solid var(--mp-border);
  border-radius: var(--app-surface-radius);
  box-shadow:
    0 1px 3px 0 rgba(0, 0, 0, 0.1),
    0 1px 2px -1px rgba(0, 0, 0, 0.1);
  inline-size: 8rem;
  background: var(--v-theme-surface);
  padding: 0.25rem;
}

/* 商品主图是方图，海报位是 2:3 竖版：底层同图模糊填充，上层 contain 完整显示。 */
.media-poster-frame {
  position: relative;
  aspect-ratio: 2 / 3;
  overflow: hidden;
  border-radius: calc(var(--app-surface-radius) - 2px);
  background: rgb(var(--v-theme-surface-variant));
}

.media-poster-blur {
  position: absolute;
  inset: 0;
  filter: blur(16px) saturate(1.15);
  opacity: 0.45;
  transform: scale(1.15);
}

.media-poster-img {
  position: relative;
  inline-size: 100%;
  block-size: 100%;
}

.media-poster-skeleton {
  inline-size: 100%;
  block-size: 100%;
  aspect-ratio: 2 / 3;
}

.media-poster-thumbs {
  display: flex;
  gap: 0.25rem;
  margin-block-start: 0.3125rem;
  overflow-x: auto;
  scrollbar-width: none;
}

.media-poster-thumbs::-webkit-scrollbar {
  display: none;
}

.media-poster-thumb {
  flex: 0 0 1.875rem;
  inline-size: 1.875rem;
  block-size: 1.875rem;
  overflow: hidden;
  border: 1px solid var(--mp-border);
  border-radius: 6px;
  background: rgb(var(--v-theme-surface));
  cursor: pointer;
  padding: 0;
}

.media-poster-thumb--active {
  border-color: rgb(var(--v-theme-primary));
  box-shadow: 0 0 0 1px rgb(var(--v-theme-primary));
}

.media-poster-thumb-img {
  inline-size: 100%;
  block-size: 100%;
}

@media (width >= 768px) {
  .media-poster {
    box-shadow: 0 20px 40px -12px rgba(0, 0, 0, 0.24);
    inline-size: 11rem;
  }
}

@media (width >= 1280px) {
  .media-poster {
    inline-size: 13rem;
    margin-inline-end: 1rem;
  }
}

.media-status-badge {
  display: inline-flex;
  align-items: center;
  border: 1px solid var(--mp-success-border);
  border-radius: 9999px;
  background: var(--mp-success-soft);
  color: var(--mp-success-fg);
  font-size: 0.75rem;
  font-weight: 600;
  line-height: 1.25rem;
  padding-inline: 0.625rem;
  white-space: nowrap;
}

.media-title {
  display: flex;
  flex: 1 1 0%;
  flex-direction: column;
  margin-block-start: 1rem;
  text-align: center;
}

@media (width >= 1280px) {
  .media-title {
    margin-block-start: 0;
    margin-inline-end: 1rem;
    text-align: start;
  }
}

.media-title > h1 {
  font-size: 1.5rem;
  font-weight: 600;
  line-height: 2rem;
}

@media (width >= 1280px) {
  .media-title > h1 {
    font-size: 1.75rem;
    line-height: 2.25rem;
  }
}

/* 商品标题远长于影视标题：正文级字号 + 四行，保证完整标题不出现省略号。 */
.media-title > h1 > div:first-child {
  display: -webkit-box;
  overflow: hidden;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 4;
  font-size: 1.375rem;
  line-height: 1.875rem;
}

@media (width >= 1280px) {
  .media-title > h1 > div:first-child {
    font-size: 1.375rem;
    line-height: 1.875rem;
  }
}

.media-attributes {
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 0.875rem;
  margin-block-start: 0.5rem;
}

.media-actions {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 0.5rem;
  margin-block-start: 1rem;
}

.media-action-secondary {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 0.5rem;
}

.media-overview {
  display: flex;
  flex-direction: column;
  padding-block: 2rem 1rem;
}

@media (width >= 1024px) {
  .media-overview {
    flex-direction: row;
    gap: 1.5rem;
  }

  .media-overview-left {
    flex: 1 1 0%;
    min-inline-size: 0;
  }

  .media-overview-right {
    flex: 0 0 20rem;
  }
}

.media-overview-card {
  padding: 1.25rem 1.5rem;
  border: 1px solid var(--mp-border);
  border-radius: var(--app-surface-radius);
  background: rgb(var(--v-theme-surface));
}

/* 左栏区块标题：与上方卡片留 1.5rem，与自身卡片留 0.75rem。 */
.media-section-title {
  margin-block: 1.5rem 0.75rem;
  font-size: 1.125rem;
  font-weight: 600;
  line-height: 1.75rem;
}

.media-overview-left > .media-section-title:first-child {
  margin-block-start: 0;
}

.media-overview-right > * + * {
  margin-block-start: 1rem;
}

.amz-cost-card {
  padding: 1rem;
}

.amz-cost-card :deep(.amz-cost) {
  gap: 0.5rem;
}

.amz-cost-card :deep(.amz-cost__head) {
  flex-wrap: wrap;
  gap: 0.375rem;
}

.amz-cost-card :deep(.amz-cost__confirmed) {
  flex-direction: column;
}

.amz-cost-card :deep(.amz-cost__thumb) {
  inline-size: 100%;
  block-size: auto;
  aspect-ratio: 1 / 1;
}

.amz-cost-card :deep(.amz-cost__item) {
  align-items: flex-start;
}

.media-overview-card + .media-overview-card {
  margin-block-start: 1rem;
}

.tagline {
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 0.875rem;
  margin-block-end: 0.5rem;
}

ul.media-crew {
  display: grid;
  gap: 1rem;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  margin-block-start: 1rem;
}

@media (width >= 640px) {
  ul.media-crew {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

ul.media-crew > li {
  display: flex;
  flex-direction: column;
  font-weight: 600;
}

.crew-name {
  font-weight: 400;
  color: rgb(var(--v-theme-on-surface-variant));
}

.media-facts {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
  padding: 1.25rem 1.5rem;
  border: 1px solid var(--mp-border);
  border-radius: var(--app-surface-radius);
  background: rgb(var(--v-theme-surface));
}

.media-fact {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 1rem;
  font-size: 0.875rem;
}

.media-fact > span:first-child {
  color: rgb(var(--v-theme-on-surface-variant));
}

.media-fact-value {
  text-align: end;
}

.amz-detail-bullets {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
  list-style: disc;
  padding-inline-start: 1.25rem;
}

.amz-detail-aplus {
  display: flex;
  flex-direction: column;
  gap: 1rem;
}

.amz-detail-aplus__img {
  width: 100%;
  aspect-ratio: 1464 / 600;
  max-height: 480px;
  border-radius: 8px;
}

.amz-detail-revision + .amz-detail-revision {
  border-block-start: 1px solid var(--mp-list-row-divider);
  margin-block-start: 0.75rem;
  padding-block-start: 0.75rem;
}

.amz-detail-revision__at {
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 0.75rem;
}

.amz-rail-card {
  display: flex;
  flex-direction: column;
  overflow: hidden;
  border: 1px solid var(--mp-border);
  border-radius: var(--app-surface-radius);
  background: rgb(var(--v-theme-surface));
  cursor: pointer;
  transition:
    border-color 0.2s ease,
    transform 0.2s ease;
}

.amz-rail-card:hover {
  border-color: var(--mp-input);
  transform: translateY(-2px);
}

.amz-rail-card--active {
  border-color: rgb(var(--v-theme-primary));
}

.amz-rail-card__img {
  aspect-ratio: 1 / 1;
  background: rgb(var(--v-theme-surface-variant));
}

.amz-rail-card__img--empty {
  background: rgb(var(--v-theme-surface-variant));
}

.amz-rail-card__body {
  padding: 0.5rem 0.625rem 0.75rem;
}

.amz-rail-card__title {
  display: -webkit-box;
  overflow: hidden;
  font-size: 0.8125rem;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  line-height: 1.25rem;
}

.amz-rail-card__meta {
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 0.75rem;
  margin-block-start: 0.25rem;
}
</style>
