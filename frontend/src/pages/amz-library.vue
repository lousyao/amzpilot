// @ts-nocheck
<script setup lang="ts">
import { computed, onActivated, onDeactivated, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useToast } from 'vue-toastification'
import {
  addAmzLibraryItem,
  approveAmzPending,
  getAmzLibrary,
  rejectAmzPending,
  removeAmzLibraryItem,
  scanAmzSelection,
  type AmzLibraryItem,
  type AmzLibraryKind,
} from '@/api/amz'
import { useAmzSiteStore } from '@/stores'
import AmzDevCostDialog from '@/components/dialog/AmzDevCostDialog.vue'

const route = useRoute()
const router = useRouter()
const toast = useToast()
const siteStore = useAmzSiteStore()

const kind = computed<AmzLibraryKind>(() => (route.meta.libraryKind as AmzLibraryKind) || 'watchlist')

const config = computed(() => {
  switch (kind.value) {
    case 'selection':
      return {
        title: '选品库',
        eyebrow: 'PRODUCT SELECTION',
        icon: 'mdi-star-circle-outline',
        color: 'success',
        description: '按资源规则命中并在待确认里通过的商品；上架超过 90 天会自动移出。',
        empty: '还没有符合规则的选品。先到「待确认」跑一遍选品规则。',
        canAdd: false,
      }
    case 'pending':
      return {
        title: '待确认',
        eyebrow: 'PENDING REVIEW',
        icon: 'mdi-clipboard-check-outline',
        color: 'info',
        description: '按选品规则过滤出来的商品，点「详情」看完整信息，通过后进选品库。',
        empty: '还没有待确认商品。点右上角「跑选品规则」按资源规则扫描本地商品库。',
        canAdd: false,
      }
    case 'competitor':
      return {
        title: '竞品库',
        eyebrow: 'COMPETITOR TRACKING',
        icon: 'mdi-target',
        color: 'error',
        description: '手动维护竞品 ASIN，支持跟踪价格、大类/子类 BSR、评分和评论；本地未采集会排队抓取完整详情。',
        empty: '还没有竞品。输入 ASIN 即可加入，后台会从亚马逊采集完整详情。',
        canAdd: true,
      }
    default:
      return {
        title: '自选库',
        eyebrow: 'WATCHLIST',
        icon: 'mdi-bookmark-outline',
        color: 'warning',
        description: '手动添加关注商品，按 ASIN 去重；每天自动刷新 A+、五点、描述、评价和排名。',
        empty: '还没有自选商品。输入 ASIN 即可加入，后台会从亚马逊采集完整详情。',
        canAdd: true,
      }
  }
})

const items = ref<AmzLibraryItem[]>([])
const total = ref(0)
const page = ref(1)
const count = ref(24)
const loading = ref(false)
const addDialog = ref(false)
const adding = ref(false)
const asin = ref('')
const note = ref('')
const removingAsin = ref<string | null>(null)
const scanning = ref(false)
const actingAsin = ref<string | null>(null)
const loadError = ref('')
const isActive = ref(false)
const selected = ref<string[]>([])
const costDialog = ref(false)
let lastLoadKey = ''
let lastLoadAt = 0
let pollTimer: ReturnType<typeof setInterval> | null = null

const allSelected = computed(
  () => items.value.length > 0 && items.value.every(item => selected.value.includes(item.asin)),
)

function toggleSelect(asin: string) {
  selected.value = selected.value.includes(asin)
    ? selected.value.filter(item => item !== asin)
    : [...selected.value, asin]
}

function toggleAll() {
  selected.value = allSelected.value ? [] : items.value.map(item => item.asin)
}

function openCostDialog() {
  if (!selected.value.length) {
    toast.warning('先勾选要下载的 ASIN')
    return
  }
  costDialog.value = true
}

function detailLabel(status: AmzLibraryItem['detail_status']) {
  if (status === 'ready') return '详情已采集'
  if (status === 'pending') return '详情排队中'
  if (status === 'fetching') return '正在采集详情'
  if (status === 'failed') return '详情采集失败'
  return '未采集详情'
}

function detailColor(status: AmzLibraryItem['detail_status']) {
  if (status === 'ready') return 'success'
  if (status === 'failed') return 'error'
  return 'warning'
}

function imageSrc(url: string) {
  if (!url) return ''
  const base = (import.meta.env.VITE_API_BASE_URL || '/api/v1/').replace(/\/$/, '')
  return `${base}/amz/image?url=${encodeURIComponent(url)}`
}

function priceText(price: number | null) {
  return typeof price === 'number' && price > 0 ? `$${price.toFixed(2)}` : '价格待更新'
}

async function load(force = false) {
  // keepAlive 下四个库共用同一份 route，非当前实例一律不发请求，
  // 否则一次切换会被多个缓存实例重复触发，失败时就会刷出一片 Toast。
  if (!isActive.value || loading.value) return
  const loadKey = `${kind.value}|${page.value}|${siteStore.siteId || ''}`
  if (!force && loadKey === lastLoadKey && Date.now() - lastLoadAt < 1500) return

  loading.value = true
  loadError.value = ''
  try {
    const data = await getAmzLibrary(kind.value, siteStore.siteId || undefined, page.value, count.value)
    items.value = data.items || []
    total.value = data.total || 0
    lastLoadKey = loadKey
    lastLoadAt = Date.now()
  } catch (error: any) {
    const message = error?.response?.data?.detail || error?.message || '商品库加载失败'
    loadError.value = typeof message === 'string' ? message : '商品库加载失败'
    // 固定 toastId：同一个库连续失败只保留一条提示，不再堆满屏幕
    toast.error(loadError.value, { toastId: `amz-library-${kind.value}` })
  } finally {
    loading.value = false
  }
}

async function add() {
  const value = asin.value.trim().toUpperCase()
  if (value.length < 10) {
    toast.warning('请输入 10 位 ASIN')
    return
  }
  adding.value = true
  try {
    const result = await addAmzLibraryItem(kind.value, value, siteStore.siteId || undefined, note.value.trim())
    if (result.queued) {
      toast.info(result.message || '已加入，完整详情正在后台排队采集')
    } else {
      toast.success(result.message || `已加入${config.value.title}`)
    }
    addDialog.value = false
    asin.value = ''
    note.value = ''
    await load()
    startPolling()
  } catch (error: any) {
    toast.error(error?.response?.data?.detail || '加入失败')
  } finally {
    adding.value = false
  }
}

function startPolling() {
  if (pollTimer) return
  pollTimer = setInterval(async () => {
    const pending = items.value.some(item => item.detail_status === 'pending' || item.detail_status === 'fetching')
    if (!pending) {
      stopPolling()
      return
    }
    await load()
  }, 30000)
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

async function remove(item: AmzLibraryItem) {
  if (!window.confirm(`确定从${config.value.title}移出 ${item.asin}？`)) return
  removingAsin.value = item.asin
  try {
    await removeAmzLibraryItem(kind.value, item.asin, siteStore.siteId || undefined)
    toast.success('已移出')
    if (items.value.length === 1 && page.value > 1) page.value -= 1
    await load()
  } catch (error: any) {
    toast.error(error?.response?.data?.detail || '移出失败')
  } finally {
    removingAsin.value = null
  }
}

async function runSelectionScan(dryRun = false) {
  scanning.value = true
  try {
    const result = await scanAmzSelection({ dry_run: dryRun, limit: 3000, queue_limit: 20, site_id: siteStore.siteId || undefined })
    if (!result.success) {
      toast.warning(result.message || '规则没有跑起来')
      return
    }
    if (dryRun) {
      const known = (result as any).known || 0
      const fresh = (result as any).new ?? result.matched
      toast.info(
        `试跑命中 ${result.matched} 件 / 扫描 ${result.scanned} 件：新增 ${fresh} 件，已在库 ${known} 件，未写入`,
      )
    } else {
      toast.success(`命中 ${result.matched} 件，已进待确认；${result.queued || 0} 件排队抓详情`)
    }
    await load()
    if (!dryRun) startPolling()
  } catch (error: any) {
    toast.error(error?.response?.data?.detail || '选品规则执行失败')
  } finally {
    scanning.value = false
  }
}

async function approve(item: AmzLibraryItem) {
  actingAsin.value = item.asin
  try {
    await approveAmzPending(item.asin, siteStore.siteId || undefined)
    toast.success(`已通过，${item.asin} 进入选品库`)
    await load()
  } catch (error: any) {
    toast.error(error?.response?.data?.detail || '操作失败')
  } finally {
    actingAsin.value = null
  }
}

async function reject(item: AmzLibraryItem) {
  actingAsin.value = item.asin
  try {
    await rejectAmzPending(item.asin, siteStore.siteId || undefined)
    toast.info(`已拒绝 ${item.asin}，后续扫描不会再拉回`)
    await load()
  } catch (error: any) {
    toast.error(error?.response?.data?.detail || '操作失败')
  } finally {
    actingAsin.value = null
  }
}

function openProduct(item: AmzLibraryItem) {
  // 详情改成 MP 原生媒体详情那一套页面式布局，不再开抽屉卡片。
  router.push({
    path: '/amz/product',
    query: { asin: item.asin, site_id: String(item.site_id || siteStore.siteId || 1) },
  })
}

onMounted(() => {
  // 站点列表可能因为网络或缓存慢，绝不能阻塞首屏取数；siteId 就绪后 watch 会补一次
  void siteStore.loadSites().catch(() => null)
  isActive.value = true
  void load(true)
})

onActivated(() => {
  isActive.value = true
  void load()
  if (items.value.some(item => item.detail_status === 'pending' || item.detail_status === 'fetching')) {
    startPolling()
  }
})

onDeactivated(() => {
  // 缓存实例休眠后必须停掉轮询，否则会持续打接口
  isActive.value = false
  stopPolling()
})

onUnmounted(stopPolling)

watch(kind, () => {
  if (!isActive.value) return
  stopPolling()
  selected.value = []
  costDialog.value = false
  page.value = 1
  void load(true)
})
watch(page, () => void load())
// 右上角切换国家后，三库跟着换国家重新取数
watch(
  () => siteStore.siteId,
  (next, prev) => {
    if (!isActive.value || next === prev) return
    page.value = 1
    void load(true)
  },
)
</script>

<template>
  <div class="amz-library-page">
    <div class="amz-page-head">
      <div class="amz-page-head__main">
        <div class="amz-page-head__title">
          <VIcon :icon="config.icon" size="22" class="text-medium-emphasis" />
          <h1 class="text-h5 font-weight-bold ma-0">{{ config.title }}</h1>
          <VChip size="small" variant="tonal" color="warning">{{ siteStore.currentSiteName }}</VChip>
          <VChip size="small" variant="tonal">{{ total }} 件</VChip>
        </div>
        <p class="text-body-2 text-medium-emphasis mt-1 mb-0">{{ config.description }}</p>
      </div>
      <div class="amz-page-head__actions">
        <template v-if="kind === 'pending'">
          <VBtn variant="text" :loading="scanning" @click="runSelectionScan(true)">试跑</VBtn>
          <VBtn color="primary" prepend-icon="mdi-play-circle-outline" :loading="scanning" @click="runSelectionScan()">
            跑选品规则
          </VBtn>
        </template>
        <template v-if="kind === 'watchlist'">
          <VBtn
            variant="text"
            prepend-icon="mdi-checkbox-multiple-marked-outline"
            :disabled="!items.length"
            @click="toggleAll"
          >
            {{ allSelected ? '取消全选' : '全选' }}
          </VBtn>
          <VBtn
            color="success"
            prepend-icon="mdi-download"
            :disabled="!selected.length"
            @click="openCostDialog"
          >
            下载 ASIN<template v-if="selected.length">（{{ selected.length }}）</template>
          </VBtn>
        </template>
        <VBtn v-if="config.canAdd" color="primary" prepend-icon="mdi-plus" @click="addDialog = true">
          手动添加 ASIN
        </VBtn>
      </div>
    </div>

    <VCard class="amz-library-panel">
      <div class="amz-library-panel__toolbar">
        <div class="text-caption text-medium-emphasis">
          商品身份统一使用 ASIN；新增商品自动排队采集详情页，三个库每天刷新一次完整详情。
        </div>
        <VSpacer />
        <VBtn variant="text" prepend-icon="mdi-refresh" :loading="loading" @click="load(true)">刷新</VBtn>
      </div>

      <div v-if="loading && !items.length" class="d-flex justify-center py-14">
        <VProgressCircular indeterminate color="primary" />
      </div>

      <div v-else-if="loadError && !items.length" class="amz-library-empty">
        <VIcon icon="mdi-alert-circle-outline" size="52" color="error" />
        <div class="text-h6 font-weight-bold">列表加载失败</div>
        <div class="text-caption text-medium-emphasis">{{ loadError }}</div>
        <VBtn color="primary" variant="tonal" prepend-icon="mdi-refresh" @click="load(true)">重试</VBtn>
      </div>

      <div v-else-if="!items.length" class="amz-library-empty">
        <VIcon :icon="config.icon" size="52" />
        <div class="text-h6 font-weight-bold">{{ config.empty }}</div>
        <div class="text-caption text-medium-emphasis">
          输入 ASIN 即可加入；本地没有商品时，后台会从亚马逊详情页补全 A+、五点、描述和评价。
        </div>
        <VBtn v-if="config.canAdd" color="primary" variant="tonal" prepend-icon="mdi-plus" @click="addDialog = true">
          添加第一个商品
        </VBtn>
      </div>

      <div v-else class="amz-library-grid">
        <VCard v-for="item in items" :key="item.id" class="amz-library-card" hover>
          <div class="amz-library-card__media" @click="openProduct(item)">
            <VCheckboxBtn
              v-if="kind === 'watchlist'"
              :model-value="selected.includes(item.asin)"
              class="amz-library-card__check"
              color="primary"
              density="comfortable"
              hide-details
              @update:model-value="toggleSelect(item.asin)"
              @click.stop
            />
            <VImg v-if="item.image_url" :src="imageSrc(item.image_url)" contain>
              <template #error>
                <VIcon icon="mdi-package-variant-closed" size="38" />
              </template>
            </VImg>
            <VIcon v-else icon="mdi-package-variant-closed" size="38" />
            <VChip size="x-small" variant="flat" color="surface" class="amz-library-card__asin">
              {{ item.asin }}
            </VChip>
            <VChip
              size="x-small"
              variant="flat"
              :color="detailColor(item.detail_status)"
              class="amz-library-card__status"
            >
              {{ detailLabel(item.detail_status) }}
            </VChip>
          </div>
          <VCardText class="amz-library-card__body">
            <div class="amz-library-card__title" @click="openProduct(item)">{{ item.title || item.asin }}</div>
            <div class="amz-library-card__meta">
              <span class="amz-library-card__rating">★ {{ item.rating ? item.rating.toFixed(1) : '—' }}</span>
              <span>({{ item.reviews || 0 }})</span>
              <span class="amz-library-card__price">{{ priceText(item.price) }}</span>
            </div>
            <div v-if="item.note" class="amz-library-card__note">{{ item.note }}</div>
            <div class="amz-library-card__footer">
              <span class="text-caption text-medium-emphasis">{{ item.category_name || '类目待补全' }}</span>
              <div class="d-flex align-center ga-1">
                <VBtn size="small" variant="text" color="primary" @click="openProduct(item)">详情</VBtn>
                <template v-if="kind === 'pending'">
                  <VBtn
                    size="small"
                    variant="text"
                    color="success"
                    :loading="actingAsin === item.asin"
                    @click="approve(item)"
                  >
                    通过
                  </VBtn>
                  <VBtn
                    size="small"
                    variant="text"
                    color="error"
                    :loading="actingAsin === item.asin"
                    @click="reject(item)"
                  >
                    拒绝
                  </VBtn>
                </template>
                <VBtn
                  v-else
                  size="small"
                  variant="text"
                  color="error"
                  :loading="removingAsin === item.asin"
                  @click="remove(item)"
                >
                  移出
                </VBtn>
              </div>
            </div>
          </VCardText>
        </VCard>
      </div>

      <div v-if="total > count" class="d-flex justify-center py-5">
        <VPagination v-model="page" :length="Math.ceil(total / count)" :total-visible="7" />
      </div>
    </VCard>

    <VDialog v-model="addDialog" max-width="520">
      <VCard>
        <VCardTitle class="d-flex align-center ga-2">
          <VIcon :icon="config.icon" />
          加入{{ config.title }}
        </VCardTitle>
        <VCardText class="d-flex flex-column ga-4">
          <VTextField v-model="asin" label="ASIN" placeholder="例如 B089QZNWHT" autofocus @keydown.enter="add" />
          <VTextField v-model="note" label="备注（可选）" placeholder="例如：价格带、竞品原因" />
          <VAlert type="info" variant="tonal" density="compact">
            输入 ASIN 即可加入。本地库没有该商品不会拒绝：会先入队，再从亚马逊商品页采集
            A+、五点描述、详细描述和评价；已有商品也会在 24 小时内复用详情或补采。
          </VAlert>
        </VCardText>
        <VCardActions>
          <VSpacer />
          <VBtn variant="text" @click="addDialog = false">取消</VBtn>
          <VBtn color="primary" :loading="adding" @click="add">加入</VBtn>
        </VCardActions>
      </VCard>
    </VDialog>

    <AmzDevCostDialog
      v-if="kind === 'watchlist'"
      v-model="costDialog"
      :asins="selected"
      :site-id="siteStore.siteId || undefined"
    />
  </div>
</template>

<style scoped lang="scss">
.amz-library-page {
  padding: 20px;
}

.amz-page-head {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  align-items: flex-end;
  justify-content: space-between;
  margin-block-end: 16px;
}

.amz-page-head__main {
  min-inline-size: 0;
}

.amz-page-head__title {
  display: flex;
  gap: 8px;
  align-items: center;
}

.amz-page-head__actions {
  display: flex;
  flex: none;
  gap: 8px;
  align-items: center;
}

.amz-library-panel {
  padding: 4px 4px 10px;
  border-radius: 14px;
}

.amz-library-panel__toolbar {
  display: flex;
  align-items: center;
  padding: 10px 14px 2px;
}

.amz-library-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  padding: 56px 20px;
  color: rgb(var(--v-theme-on-surface-variant));
  text-align: center;
}

.amz-library-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(238px, 264px));
  justify-content: start;
  gap: 14px;
  padding: 14px;
}

.amz-library-card {
  overflow: hidden;
  border: var(--app-surface-border);
  border-radius: 12px;
}

.amz-library-card__media {
  position: relative;
  cursor: pointer;
  /* 商品图多带白色底，配 multiply 混合必须放在白底上，暗色主题下也保留白底图片区 */
  background: #fff;
}

.amz-library-card__media :deep(.v-img) {
  aspect-ratio: 1 / 1;
  padding: 8px;
  mix-blend-mode: multiply;
}

.amz-library-card__asin {
  position: absolute;
  inset-block-end: 8px;
  inset-inline-start: 8px;
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 10.5px;
}

.amz-library-card__status {
  position: absolute;
  inset-block-start: 8px;
  inset-inline-end: 8px;
  font-size: 10px;
}

.amz-library-card__check {
  position: absolute;
  inset-block-start: 2px;
  inset-inline-start: 4px;
  z-index: 2;
  background: rgb(var(--v-theme-surface));
  border-radius: 50%;
}

.amz-library-card__body {
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding-block: 10px !important;
}

.amz-library-card__title {
  display: -webkit-box;
  min-block-size: 2.7em;
  overflow: hidden;
  font-size: 13px;
  font-weight: 600;
  line-height: 1.35;
  cursor: pointer;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.amz-library-card__meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 11.5px;
}

.amz-library-card__rating {
  color: rgb(var(--v-theme-warning));
  font-weight: 700;
}

.amz-library-card__price {
  color: rgb(var(--v-theme-primary));
  font-weight: 800;
}

.amz-library-card__note {
  overflow: hidden;
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.amz-library-card__footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-block-start: auto;

  /* 类目名过长时先省略，不能把「通过/拒绝」按钮挤出卡片 */
  > span {
    flex: 1 1 auto;
    min-inline-size: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  > .d-flex {
    flex: none;
  }
}

.amz-library-card__footer .v-btn {
  flex: none;
  padding-inline: 6px;
}
</style>
