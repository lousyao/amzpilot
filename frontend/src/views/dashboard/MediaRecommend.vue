<script setup lang="ts">
/**
 * 仪表盘「推荐商品」：直接读亚马逊美国站的 Best Sellers / New Releases 榜单。
 *
 * 和前身（TMDB 推荐媒体）保持同样的轮播骨架与快照恢复，
 * 但商品图是白底方图，所以版式改成「左图 + 右信息 + 底部缩略条」。
 */
import type { NativeStandaloneMenuBinding } from '@/native/standalone'
import { addAmzLibraryItem, getAmzBoardRecommend, type AmzBoardKey, type AmzBoardProduct } from '@/api/amz'
import DashboardRetryButton from '@/components/misc/DashboardRetryButton.vue'
import { useDashboardSnapshot } from '@/composables/useDashboardSnapshot'
import { useAmzSiteStore } from '@/stores'
import { useI18n } from 'vue-i18n'
import { useToast } from 'vue-toastification'

const { t } = useI18n()
const toast = useToast()
const siteStore = useAmzSiteStore()

const SOURCE_STORAGE_KEY = 'AMZ_DASHBOARD_BOARD_SOURCE'
const SLIDE_COUNT = 10
const AUTOPLAY_INTERVAL = 8000
const apiBase = (import.meta.env.VITE_API_BASE_URL || '/api/v1/').replace(/\/$/, '')

interface BoardSource {
  key: AmzBoardKey
  title: string
  icon: string
}

const sources: BoardSource[] = [
  { key: 'bestsellers', title: 'Best Sellers 热销榜', icon: 'mdi-trending-up' },
  { key: 'new-releases', title: 'New Releases 新品榜', icon: 'mdi-new-box' },
]

const storedSource = localStorage.getItem(SOURCE_STORAGE_KEY) as AmzBoardKey | null
const selectedKey = ref<AmzBoardKey>(
  storedSource && sources.some(source => source.key === storedSource) ? storedSource : 'bestsellers',
)

const snapshots = new Map(
  sources.map(source => [source.key, useDashboardSnapshot<AmzBoardProduct[]>(`amz-board-v1:${source.key}`)]),
)
const initialSnapshot = snapshots.get(selectedKey.value)?.readSnapshot()
const products = shallowRef<AmzBoardProduct[]>(initialSnapshot?.value ?? [])
const hasSnapshot = ref(Boolean(initialSnapshot))
const activeIndex = ref(0)
const loading = ref(!initialSnapshot)
const loadFailed = ref(false)
const isHovered = ref(false)
const isFocusWithin = ref(false)
const touchStartX = ref<number | null>(null)
const addingAsin = ref('')
let requestId = 0
let autoplayTimer: number | null = null
let isComponentActive = false

const selectedSource = computed(() => sources.find(source => source.key === selectedKey.value) ?? sources[0])
const activeProduct = computed(() => products.value[activeIndex.value])

/** 走本地代理拿图，避免 Amazon 图床的防盗链和跨域。 */
function imageSrc(url?: string) {
  return url ? `${apiBase}/amz/image?url=${encodeURIComponent(url)}` : ''
}

function priceText(value?: number | null) {
  return value === null || value === undefined ? '—' : `$${Number(value).toFixed(2)}`
}

function reviewText(value?: number | null) {
  const reviews = Number(value || 0)
  if (reviews >= 1000000) return `${(reviews / 1000000).toFixed(1).replace('.0', '')}M`
  if (reviews >= 1000) return `${(reviews / 1000).toFixed(1).replace('.0', '')}K`
  return String(reviews)
}

function starIcons(value?: number | null) {
  const rating = Number(value || 0)
  return Array.from({ length: 5 }, (_, index) => {
    if (rating >= index + 1) return 'mdi-star'
    if (rating >= index + 0.5) return 'mdi-star-half-full'
    return 'mdi-star-outline'
  })
}

/** 以当前来源加载榜单；快照先顶上，成功响应再覆盖。 */
async function loadBoard(key = selectedKey.value) {
  const currentRequestId = ++requestId
  const cached = snapshots.get(key)?.readSnapshot()?.value

  if (cached?.length) {
    products.value = cached
    hasSnapshot.value = true
    activeIndex.value = 0
    loading.value = false
    loadFailed.value = false
    resumeAutoplayIfReady()
  }

  if (!cached?.length) hasSnapshot.value = false
  loading.value = !cached?.length
  loadFailed.value = false
  try {
    const result = await getAmzBoardRecommend(key, SLIDE_COUNT, siteStore.siteId || undefined)
    if (currentRequestId !== requestId) return

    const items = (result?.products ?? []).filter(item => item.asin && item.title)
    snapshots.get(key)?.writeSnapshot(items)
    products.value = items
    hasSnapshot.value = true
    activeIndex.value = 0
    if (!items.length) loadFailed.value = true
  } catch (error) {
    if (currentRequestId !== requestId) return
    console.error(error)
    loadFailed.value = true
    if (!cached?.length) products.value = []
  } finally {
    if (currentRequestId === requestId) {
      loading.value = false
      resumeAutoplayIfReady()
    }
  }
}

function selectSource(source: BoardSource) {
  if (selectedKey.value === source.key) return
  selectedKey.value = source.key
  localStorage.setItem(SOURCE_STORAGE_KEY, source.key)
  void loadBoard(source.key)
}

function openOnAmazon(product = activeProduct.value) {
  if (!product?.url) return
  window.open(product.url, '_blank', 'noopener,noreferrer')
}

/** 直接加入自选库，后台会排队采详情。 */
async function addToWatchlist(product = activeProduct.value) {
  if (!product?.asin || addingAsin.value) return
  addingAsin.value = product.asin
  try {
    await addAmzLibraryItem('watchlist', product.asin, siteStore.siteId || undefined)
    toast.success(`已加入自选库：${product.asin}`)
  } catch (error: any) {
    toast.error(error?.response?.data?.detail || '加入自选库失败')
  } finally {
    addingAsin.value = ''
  }
}

function showPrevious() {
  if (products.value.length < 2) return
  activeIndex.value = (activeIndex.value - 1 + products.value.length) % products.value.length
}

function showNext() {
  if (products.value.length < 2) return
  activeIndex.value = (activeIndex.value + 1) % products.value.length
}

function showSlide(index: number) {
  activeIndex.value = index
}

function handleTouchStart(event: TouchEvent) {
  touchStartX.value = event.changedTouches[0]?.clientX ?? null
}

function handleTouchEnd(event: TouchEvent) {
  if (touchStartX.value === null) return
  const deltaX = (event.changedTouches[0]?.clientX ?? touchStartX.value) - touchStartX.value
  touchStartX.value = null
  if (Math.abs(deltaX) < 48) return
  if (deltaX > 0) showPrevious()
  else showNext()
}

function handleFocusOut(event: FocusEvent) {
  const card = event.currentTarget as HTMLElement | null
  const nextTarget = event.relatedTarget as Node | null
  if (card && nextTarget && card.contains(nextTarget)) return
  isFocusWithin.value = false
}

function startAutoplay() {
  stopAutoplay()
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
  autoplayTimer = window.setInterval(() => {
    if (!isHovered.value && !isFocusWithin.value) showNext()
  }, AUTOPLAY_INTERVAL)
}

function stopAutoplay() {
  if (!autoplayTimer) return
  window.clearInterval(autoplayTimer)
  autoplayTimer = null
}

function resumeAutoplayIfReady() {
  if (isComponentActive && !loading.value && autoplayTimer === null) startAutoplay()
}

function activateAutoplay() {
  isComponentActive = true
  resumeAutoplayIfReady()
}

function deactivateAutoplay() {
  isComponentActive = false
  stopAutoplay()
}

onMounted(async () => {
  activateAutoplay()
  localStorage.setItem(SOURCE_STORAGE_KEY, selectedKey.value)
  await loadBoard()
  resumeAutoplayIfReady()
})

onActivated(activateAutoplay)
onDeactivated(deactivateAutoplay)
onBeforeUnmount(() => {
  requestId += 1
  deactivateAutoplay()
})

watch(
  () => siteStore.siteId,
  () => {
    if (siteStore.siteId) void loadBoard()
  },
)

const nativeSourceMenu = computed<NativeStandaloneMenuBinding>(() => ({
  key: 'amz-board-source',
  title: '选择榜单来源',
  items: action =>
    sources.map(source =>
      action(source.key, {
        title: source.title,
        icon: source.icon,
        selected: source.key === selectedKey.value,
        invoke: () => selectSource(source),
      }),
    ),
}))
</script>

<template>
  <VCard
    class="dashboard-recommend amz-board dashboard-grid-adaptive-size dashboard-grid-fill dashboard-grid-no-drag"
    :class="{ 'is-loading': loading }"
    @mouseenter="isHovered = true"
    @mouseleave="isHovered = false"
    @focusin="isFocusWithin = true"
    @focusout="handleFocusOut"
    @touchstart.passive="handleTouchStart"
    @touchend.passive="handleTouchEnd"
  >
    <div class="amz-board__inner">
      <div class="amz-board__head">
        <div class="amz-board__label">
          <VIcon icon="mdi-shopping-outline" size="18" color="primary" />
          <span>推荐商品</span>
        </div>

        <div class="amz-board__tools">
          <DashboardRetryButton v-if="loadFailed" deferred :label="t('dashboard.staleData')" @retry="loadBoard()" />
          <VMenu location="bottom end" :native-menu="nativeSourceMenu">
            <template #activator="{ props: menuProps }">
              <VBtn
                v-bind="menuProps"
                class="amz-board__source"
                variant="tonal"
                size="small"
                rounded="pill"
                color="primary"
                append-icon="mdi-chevron-down"
              >
                <VIcon :icon="selectedSource.icon" size="16" start />
                {{ selectedSource.title }}
              </VBtn>
            </template>
            <VList density="compact" max-height="320">
              <VListItem
                v-for="source in sources"
                :key="source.key"
                :active="source.key === selectedKey"
                :prepend-icon="source.icon"
                :title="source.title"
                @click="selectSource(source)"
              />
            </VList>
          </VMenu>
        </div>
      </div>

      <template v-if="loading && !products.length">
        <div class="amz-board__skeleton">
          <VSkeletonLoader type="image" class="amz-board__skeleton-media" />
          <VSkeletonLoader type="article" />
        </div>
      </template>

      <template v-else-if="products.length">
        <div class="amz-board__main">
          <div class="amz-board__media" @click="openOnAmazon()">
            <VImg :key="activeProduct?.asin || 'board-empty'" :src="imageSrc(activeProduct?.image_url)" contain eager>
              <template #error>
                <VIcon icon="mdi-package-variant-closed" size="40" />
              </template>
            </VImg>
            <span v-if="activeProduct?.rank" class="amz-board__rank">#{{ activeProduct.rank }}</span>
          </div>

          <div class="amz-board__info">
            <div class="amz-board__board">
              <span class="amz-board__group">{{ activeProduct?.category }}</span>
              <span class="amz-board__from">{{ selectedSource.title }} · 美国站</span>
            </div>
            <h3 class="amz-board__title" :title="activeProduct?.title">{{ activeProduct?.title }}</h3>
            <div class="amz-board__price-row">
              <span class="amz-board__price">{{ priceText(activeProduct?.price) }}</span>
              <span class="amz-board__rating">
                <VIcon v-for="(icon, index) in starIcons(activeProduct?.rating)" :key="index" :icon="icon" size="14" />
                <span class="amz-board__rating-value">{{ activeProduct?.rating ? activeProduct.rating.toFixed(1) : '—' }}</span>
                <span class="amz-board__reviews">({{ reviewText(activeProduct?.reviews) }})</span>
              </span>
            </div>
            <div class="amz-board__asin">
              <span>{{ activeProduct?.asin }}</span>
            </div>
            <div class="amz-board__actions">
              <VBtn size="small" variant="flat" color="primary" prepend-icon="mdi-open-in-new" @click="openOnAmazon()">
                在亚马逊打开
              </VBtn>
              <VBtn
                size="small"
                variant="tonal"
                color="primary"
                prepend-icon="mdi-bookmark-plus-outline"
                :loading="addingAsin === activeProduct?.asin"
                @click="addToWatchlist()"
              >
                自选库
              </VBtn>
            </div>
          </div>
        </div>

        <div v-if="products.length > 1" class="amz-board__strip">
          <button
            v-for="(item, index) in products"
            :key="item.asin"
            type="button"
            class="amz-board__thumb"
            :class="{ 'is-active': activeIndex === index }"
            :aria-label="`第 ${index + 1} 个商品`"
            @click="showSlide(index)"
          >
            <VImg :src="imageSrc(item.image_url)" cover>
              <template #error>
                <VIcon icon="mdi-package-variant-closed" size="18" />
              </template>
            </VImg>
          </button>
          <div class="amz-board__nav">
            <VBtn icon="mdi-chevron-left" size="x-small" variant="text" @click="showPrevious" />
            <VBtn icon="mdi-chevron-right" size="x-small" variant="text" @click="showNext" />
          </div>
        </div>
      </template>

      <div v-else class="amz-board__empty">
        <VIcon icon="mdi-shopping-off-outline" size="34" />
        <span>{{ loadFailed ? '榜单加载失败，稍后重试' : '榜单暂无商品' }}</span>
      </div>
    </div>
  </VCard>
</template>

<style scoped>
.amz-board {
  position: relative;
  aspect-ratio: 2 / 1;
  block-size: auto;
  min-block-size: 0;
  overflow: hidden;
}

.amz-board__inner {
  display: flex;
  block-size: 100%;
  flex-direction: column;
  gap: 0.7rem;
  padding: 1rem 1.1rem;
}

.amz-board__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
}

.amz-board__label {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  color: rgb(var(--v-theme-on-surface));
  font-size: 0.92rem;
  font-weight: 650;
}

.amz-board__tools {
  display: flex;
  align-items: center;
  gap: 0.35rem;
  min-inline-size: 0;
}

.amz-board__source {
  max-inline-size: 15rem;
  text-transform: none;
}

.amz-board__main {
  display: grid;
  flex: 1 1 auto;
  gap: 1rem;
  grid-template-columns: minmax(0, 168px) minmax(0, 1fr);
  min-block-size: 0;
}

.amz-board__media {
  position: relative;
  display: grid;
  place-items: center;
  align-self: center;
  border: 1px solid rgba(var(--v-border-color), 0.22);
  border-radius: 12px;
  aspect-ratio: 1 / 1;
  background: #fff;
  block-size: auto;
  cursor: pointer;
  inline-size: 100%;
  min-block-size: 0;
}

.amz-board__media .v-img {
  block-size: 100%;
  inline-size: 100%;
  padding: 0.5rem;
}

.amz-board__rank {
  position: absolute;
  border-radius: 999px;
  background: rgb(var(--v-theme-primary));
  color: #fff;
  font-size: 0.7rem;
  font-weight: 700;
  inset-block-start: 0.5rem;
  inset-inline-start: 0.5rem;
  padding: 0.1rem 0.45rem;
}

.amz-board__info {
  display: flex;
  min-inline-size: 0;
  flex-direction: column;
  gap: 0.35rem;
  justify-content: center;
}

.amz-board__board {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.4rem;
}

.amz-board__group {
  border-radius: 999px;
  background: rgba(var(--v-theme-primary), 0.12);
  color: rgb(var(--v-theme-primary));
  font-size: 0.7rem;
  font-weight: 700;
  letter-spacing: 0.02em;
  padding: 0.08rem 0.5rem;
}

.amz-board__from {
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 0.7rem;
  letter-spacing: 0.04em;
}

.amz-board__title {
  display: -webkit-box;
  overflow: hidden;
  margin: 0;
  color: rgb(var(--v-theme-on-surface));
  font-size: 0.95rem;
  font-weight: 600;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 3;
  line-height: 1.4;
}

.amz-board__price-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.6rem;
}

.amz-board__price {
  color: rgb(var(--v-theme-primary));
  font-size: 1.3rem;
  font-weight: 800;
}

.amz-board__rating {
  display: inline-flex;
  align-items: center;
  gap: 0.1rem;
  color: rgb(var(--v-theme-warning));
  font-size: 0.78rem;
}

.amz-board__rating-value {
  margin-inline-start: 0.2rem;
  color: rgb(var(--v-theme-on-surface));
  font-weight: 700;
}

.amz-board__reviews {
  color: rgb(var(--v-theme-on-surface-variant));
  font-weight: 400;
}

.amz-board__asin {
  color: rgb(var(--v-theme-on-surface-variant));
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 0.72rem;
}

.amz-board__actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.4rem;
  margin-block-start: 0.2rem;
}

.amz-board__strip {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  min-block-size: 40px;
}

.amz-board__thumb {
  overflow: hidden;
  border: 1.5px solid rgba(var(--v-border-color), 0.28);
  border-radius: 8px;
  background: #fff;
  block-size: 38px;
  cursor: pointer;
  flex: 0 0 38px;
  inline-size: 38px;
  opacity: 0.65;
  padding: 1px;
  transition:
    opacity 0.15s ease,
    border-color 0.15s ease;
}

.amz-board__thumb.is-active {
  border-color: rgb(var(--v-theme-primary));
  opacity: 1;
}

.amz-board__nav {
  display: flex;
  align-items: center;
  margin-inline-start: auto;
}

.amz-board__skeleton {
  display: grid;
  flex: 1 1 auto;
  gap: 1rem;
  grid-template-columns: 168px minmax(0, 1fr);
}

.amz-board__skeleton-media {
  border-radius: 12px;
}

.amz-board__empty {
  display: flex;
  flex: 1 1 auto;
  align-items: center;
  justify-content: center;
  color: var(--mp-muted-fg);
  flex-direction: column;
  gap: 0.6rem;
}

@media (max-width: 740px) {
  .amz-board {
    aspect-ratio: auto;
    inline-size: 100%;
    max-inline-size: 100%;
    min-block-size: 420px;
  }

  .amz-board__main {
    grid-template-columns: minmax(0, 1fr);
  }

  .amz-board__media {
    max-block-size: 200px;
  }
}
</style>
