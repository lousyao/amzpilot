<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useToast } from 'vue-toastification'
import { useAmzSiteStore } from '@/stores'
import ProductCard from '@/components/amz/ProductCard.vue'
import ProductDetailDrawer from '@/components/amz/ProductDetailDrawer.vue'
import CategoryTreeConfig from '@/components/amz/CategoryTreeConfig.vue'
import {
  getAmzCategories,
  getAmzCollectionProducts,
  getAmzRuns,
  getAmzSites,
  startAmzCollection,
  updateAmzCategory,
  updateAmzCategoryBatch,
  type AmzCategory,
  type AmzCategoryTreeNode,
  type AmzCollectionProduct,
  type AmzProduct,
  type AmzRun,
  type AmzSite,
} from '@/api/amz'

const route = useRoute()
const router = useRouter()
const toast = useToast()
const siteStore = useAmzSiteStore()
const sites = ref<AmzSite[]>([])
const selectedSiteId = ref<number | null>(null)
const runs = ref<AmzRun[]>([])
const categories = ref<AmzCategory[]>([])
const products = ref<AmzCollectionProduct[]>([])
const productTotal = ref(0)
const loading = ref(true)
const actionLoading = ref('')
const maxCategories = ref(50)
const categorySearch = ref('')
const polling = ref<number | null>(null)
const wasRunning = ref(false)
const activeView = ref<'overview' | 'config'>('overview')
const expandedNodes = ref<Set<string>>(new Set())
const busyNodeId = ref<string | null>(null)
const selectedProduct = ref<AmzProduct | null>(null)
const detailOpen = ref(false)
// 首屏加载站点时会改变 selectedSiteId，此阶段不触发 watch 的重复请求。
let syncingSiteSelection = false

/** 路由切换时被全局请求优化器取消的请求不应作为页面错误提示。 */
function isCanceledRequest(error: any) {
  return error?.code === 'ERR_CANCELED' || error?.name === 'CanceledError' || error?.message === 'canceled'
}

/** 同步站点筛选到 URL；放在数据请求之后，避免 query 导航打断当前页面加载。 */
async function syncSiteQuery(siteId: number) {
  if (String(route.query.site || '') === String(siteId)) return
  await router.replace({ query: { ...route.query, site: String(siteId) } })
}

const selectedSite = computed(() => sites.value.find(item => item.id === selectedSiteId.value) || null)
const runningRun = computed(() => runs.value.find(run => run.status === 'running') || null)
const leafCategories = computed(() => categories.value.filter(item => item.is_leaf))
const enabledLeaves = computed(() => leafCategories.value.filter(item => item.is_collect_enabled))
const skippedLeaves = computed(() => leafCategories.value.filter(item => !item.is_collect_enabled))
const topLevelCount = computed(() => categories.value.filter(item => item.level === 0).length)
const pinnedCount = computed(() => leafCategories.value.filter(item => item.pinned_until).length)

const categoryTree = computed<AmzCategoryTreeNode[]>(() => {
  const byNode = new Map<string, AmzCategoryTreeNode>()
  for (const item of categories.value) {
    byNode.set(item.node_id, { ...item, children: [] })
  }
  const roots: AmzCategoryTreeNode[] = []
  for (const item of categories.value) {
    const node = byNode.get(item.node_id)
    if (!node) continue
    const parent = item.parent_node_id ? byNode.get(item.parent_node_id) : null
    if (parent && parent.node_id !== node.node_id) parent.children.push(node)
    else roots.push(node)
  }
  const sortNodes = (nodes: AmzCategoryTreeNode[]) => {
    nodes.sort((a, b) => a.level - b.level || a.name.localeCompare(b.name))
    nodes.forEach(node => sortNodes(node.children))
  }
  sortNodes(roots)
  return roots
})

const filteredTree = computed<AmzCategoryTreeNode[]>(() => {
  const keyword = categorySearch.value.trim().toLowerCase()
  if (!keyword) return categoryTree.value
  const filterNodes = (nodes: AmzCategoryTreeNode[]): AmzCategoryTreeNode[] =>
    nodes.flatMap(node => {
      const children = filterNodes(node.children)
      const matched =
        node.name.toLowerCase().includes(keyword) || node.node_id.includes(keyword)
      if (!matched && !children.length) return []
      return [{ ...node, children }]
    })
  return filterNodes(categoryTree.value)
})

const treeExpanded = computed(() => {
  if (categorySearch.value.trim()) {
    return new Set(categories.value.map(item => item.node_id))
  }
  return expandedNodes.value
})

const treeSummary = computed(() => ({
  nodes: categories.value.length,
  leaves: leafCategories.value.length,
  enabled: enabledLeaves.value.length,
  skipped: skippedLeaves.value.length,
  pinned: pinnedCount.value,
}))

function findCategory(nodeId: string) {
  return categories.value.find(item => item.node_id === nodeId)
}

function descendants(nodeId: string): AmzCategory[] {
  const childrenMap = new Map<string, AmzCategory[]>()
  for (const item of categories.value) {
    if (!item.parent_node_id) continue
    const list = childrenMap.get(item.parent_node_id) || []
    list.push(item)
    childrenMap.set(item.parent_node_id, list)
  }
  const result: AmzCategory[] = []
  const queue = [...(childrenMap.get(nodeId) || [])]
  const visited = new Set<string>()
  while (queue.length) {
    const item = queue.shift()!
    if (visited.has(item.node_id)) continue
    visited.add(item.node_id)
    result.push(item)
    queue.push(...(childrenMap.get(item.node_id) || []))
  }
  return result
}

function setCategoryEnabledLocally(nodeId: string, enabled: boolean) {
  const root = findCategory(nodeId)
  if (root) root.is_collect_enabled = enabled
  for (const item of descendants(nodeId)) item.is_collect_enabled = enabled
}

function expandAll() {
  expandedNodes.value = new Set(categories.value.filter(item => !item.is_leaf).map(item => item.node_id))
}

function collapseAll() {
  expandedNodes.value = new Set()
}

function toggleOpen(nodeId: string) {
  const next = new Set(expandedNodes.value)
  if (next.has(nodeId)) next.delete(nodeId)
  else next.add(nodeId)
  expandedNodes.value = next
}

async function toggleTreeCategory(node: AmzCategoryTreeNode, enabled: boolean) {
  if (busyNodeId.value) return
  busyNodeId.value = node.node_id
  try {
    await updateAmzCategoryBatch({
      site_id: selectedSiteId.value || undefined,
      node_ids: [node.node_id],
      is_collect_enabled: enabled,
      include_descendants: true,
    })
    setCategoryEnabledLocally(node.node_id, enabled)
    toast.success(enabled ? `已恢复采集：${node.name} 及其子目录` : `已跳过：${node.name} 及其子目录`)
  } catch (error: any) {
    toast.error(error?.message || '类目采集设置失败')
  } finally {
    busyNodeId.value = null
  }
}

async function toggleAllCategories(enabled: boolean) {
  if (!selectedSiteId.value) return
  actionLoading.value = enabled ? 'enable-all' : 'skip-all'
  try {
    await updateAmzCategoryBatch({
      site_id: selectedSiteId.value,
      is_collect_enabled: enabled,
      all: true,
    })
    for (const item of categories.value) item.is_collect_enabled = enabled
    toast.success(enabled ? '已恢复全部类目采集' : '已跳过全部类目采集')
  } catch (error: any) {
    toast.error(error?.message || '批量设置失败')
  } finally {
    actionLoading.value = ''
  }
}

function openDetail(product: AmzProduct) {
  selectedProduct.value = product
  detailOpen.value = true
}

const productCards = computed<AmzProduct[]>(() =>
  products.value.map(item => ({
    asin: item.asin,
    title: item.title,
    image_url: item.image_url,
    price: item.price,
    rating: item.rating,
    reviews: item.reviews,
    category: item.category_name,
    url: item.product_url,
    bsr_root: null,
    bsr_sub: null,
    bsr_root_name: '',
    bsr_sub_name: '',
    listed_days: null,
    first_seen: null,
    last_seen: item.last_seen,
  })),
)

function statusColor(status: AmzRun['status']) {
  if (status === 'success') return 'success'
  if (status === 'partial') return 'warning'
  if (status === 'failed') return 'error'
  return 'info'
}

function statusText(status: AmzRun['status']) {
  return {
    running: '运行中',
    success: '完成',
    partial: '部分完成',
    failed: '失败',
  }[status]
}

function formatTime(value: string | null) {
  return value ? value.slice(0, 19).replace('T', ' ') : '—'
}

async function loadSites() {
  sites.value = await getAmzSites()
  const querySite = Number(route.query.site)
  if (querySite && sites.value.some(item => item.id === querySite)) {
    selectedSiteId.value = querySite
  } else if (!selectedSiteId.value && sites.value.length) {
    // 没有 URL 指定站点时，跟随右上角选择的当前国家
    const preferred = siteStore.siteId
    selectedSiteId.value =
      preferred && sites.value.some(item => item.id === preferred) ? preferred : sites.value[0].id
  }
}

async function loadRuns() {
  runs.value = await getAmzRuns(selectedSiteId.value || undefined, 20)
}

async function loadCategories() {
  categories.value = await getAmzCategories(selectedSiteId.value || undefined)
  if (!expandedNodes.value.size) {
    expandedNodes.value = new Set(
      categories.value.filter(item => item.level === 0).map(item => item.node_id),
    )
  }
}

async function loadProducts() {
  const data = await getAmzCollectionProducts(selectedSiteId.value || undefined, 12)
  products.value = data.items || []
  productTotal.value = data.total || 0
}

async function loadAll() {
  loading.value = true
  syncingSiteSelection = true
  try {
    await loadSites()
    if (!selectedSiteId.value) return
    maxCategories.value = Number(selectedSite.value?.settings?.max_categories_per_run || maxCategories.value)
    await Promise.all([loadRuns(), loadCategories(), loadProducts()])
    wasRunning.value = Boolean(runningRun.value)
  } catch (error: any) {
    if (!isCanceledRequest(error)) toast.error(error?.message || '采集数据加载失败')
  } finally {
    syncingSiteSelection = false
    loading.value = false
  }
  if (selectedSiteId.value) await syncSiteQuery(selectedSiteId.value)
}

async function pollTick() {
  if (!selectedSiteId.value) return
  try {
    await loadSites()
    await loadRuns()
    const hasRunning = Boolean(runningRun.value)
    if (wasRunning.value && !hasRunning) {
      await Promise.all([loadCategories(), loadProducts()])
      toast.info('采集运行已结束，数据已刷新')
    }
    wasRunning.value = hasRunning
  } catch {
    // 轮询失败不打断页面
  }
}

async function startRun(mode: 'tree' | 'products' | 'full') {
  if (!selectedSiteId.value) {
    toast.warning('请先选择站点')
    return
  }
  if (mode !== 'tree' && !leafCategories.value.length) {
    toast.warning('还没有叶子类目，请先同步类目树')
    return
  }
  actionLoading.value = mode
  try {
    await startAmzCollection({
      site_id: selectedSiteId.value,
      mode,
      max_categories: mode === 'tree' ? undefined : maxCategories.value,
    })
    toast.success('采集任务已提交到后台')
    await loadRuns()
    wasRunning.value = true
  } catch (error: any) {
    toast.error(error?.message || '采集任务启动失败')
  } finally {
    actionLoading.value = ''
  }
}

async function pinCategory(item: AmzCategoryTreeNode) {
  const current = findCategory(item.node_id)
  if (!current) return
  const nextPin = current.pinned_until ? 0 : 3
  busyNodeId.value = item.node_id
  try {
    const result = await updateAmzCategory(current.id, { pin_days: nextPin })
    current.pinned_until = result.pinned_until ?? null
    item.pinned_until = current.pinned_until
    toast.success(nextPin ? '已置顶 3 天' : '已取消置顶')
  } catch (error: any) {
    toast.error(error?.message || '置顶设置失败')
  } finally {
    busyNodeId.value = null
  }
}

watch(selectedSiteId, async (value, oldValue) => {
  if (!value || value === oldValue || syncingSiteSelection) return
  // 页面内切站点等同于全局切国家，右上角按钮跟着变
  siteStore.setSite(value)
  maxCategories.value = Number(selectedSite.value?.settings?.max_categories_per_run || 50)
  loading.value = true
  try {
    await Promise.all([loadRuns(), loadCategories(), loadProducts()])
  } finally {
    loading.value = false
  }
  await syncSiteQuery(value)
})

/** 右上角切换国家时，采集页跟随到该国站点 */
function handleGlobalSiteChange(event: Event) {
  const id = Number((event as CustomEvent<{ siteId?: number }>).detail?.siteId)
  if (!id) return
  if (sites.value.some(item => item.id === id)) selectedSiteId.value = id
}

onMounted(async () => {
  window.addEventListener('amz-site-changed', handleGlobalSiteChange)
  await loadAll()
  polling.value = window.setInterval(pollTick, 5000)
})

onUnmounted(() => {
  window.removeEventListener('amz-site-changed', handleGlobalSiteChange)
  if (polling.value) window.clearInterval(polling.value)
})
</script>

<template>
  <div class="amz-collection-page">
    <div class="amz-page-head">
      <div class="amz-page-head__title">
        <VIcon icon="mdi-database-arrow-down-outline" size="22" class="text-medium-emphasis" />
        <h1 class="text-h5 font-weight-bold ma-0">采集</h1>
      </div>
      <div class="amz-page-head__actions">
        <VBtn color="info" variant="tonal" prepend-icon="mdi-file-tree" :loading="actionLoading === 'tree'" @click="startRun('tree')">
          同步类目树
        </VBtn>
        <VBtn color="warning" variant="tonal" prepend-icon="mdi-package-variant" :loading="actionLoading === 'products'" @click="startRun('products')">
          采集叶子商品
        </VBtn>
        <VBtn color="primary" variant="flat" prepend-icon="mdi-play" :loading="actionLoading === 'full'" @click="startRun('full')">
          全量采集
        </VBtn>
      </div>
    </div>

    <div class="amz-collection-page__toolbar">
      <VSelect
        v-model="selectedSiteId"
        :items="sites"
        item-title="name"
        item-value="id"
        label="采集站点"
        density="comfortable"
        hide-details
        style="max-width: 220px"
      />
      <VTextField
        v-model.number="maxCategories"
        type="number"
        min="1"
        label="本次最多叶子类目"
        density="comfortable"
        hide-details
        style="max-width: 190px"
      />
      <VChip v-if="runningRun" color="info" variant="tonal" prepend-icon="mdi-progress-clock">
        运行中 · {{ runningRun.message || '准备中' }}
      </VChip>
      <VChip v-else color="success" variant="tonal" prepend-icon="mdi-check-circle-outline">
        空闲
      </VChip>
      <VSpacer />
      <VBtn variant="text" prepend-icon="mdi-refresh" :loading="loading" @click="loadAll">刷新</VBtn>
    </div>

    <div class="amz-collection-page__view-tabs">
      <VTabs v-model="activeView" density="compact" color="primary" show-arrows>
        <VTab value="overview" prepend-icon="mdi-view-dashboard-outline">运行概览</VTab>
        <VTab value="config" prepend-icon="mdi-file-tree-outline">采集配置</VTab>
      </VTabs>
    </div>

    <div v-if="loading" class="d-flex justify-center py-12">
      <VProgressCircular indeterminate color="primary" />
    </div>

    <template v-else>
      <template v-if="activeView === 'overview'">
        <VRow class="mb-4">
          <VCol cols="12" sm="6" md="3">
            <VCard variant="tonal" color="info" class="pa-4 h-100">
              <div class="text-caption">类目节点</div>
              <div class="text-h4 font-weight-bold mt-1">{{ categories.length }}</div>
              <div class="text-caption mt-1">一级大类 {{ topLevelCount }} 个</div>
            </VCard>
          </VCol>
          <VCol cols="12" sm="6" md="3">
            <VCard variant="tonal" color="warning" class="pa-4 h-100">
              <div class="text-caption">叶子类目</div>
              <div class="text-h4 font-weight-bold mt-1">{{ leafCategories.length }}</div>
              <div class="text-caption mt-1">采集中 {{ enabledLeaves.length }} · 跳过 {{ skippedLeaves.length }}</div>
            </VCard>
          </VCol>
          <VCol cols="12" sm="6" md="3">
            <VCard variant="tonal" color="success" class="pa-4 h-100">
              <div class="text-caption">已采商品</div>
              <div class="text-h4 font-weight-bold mt-1">{{ productTotal }}</div>
              <div class="text-caption mt-1">MP 主库去重 ASIN</div>
            </VCard>
          </VCol>
          <VCol cols="12" sm="6" md="3">
            <VCard variant="tonal" color="secondary" class="pa-4 h-100">
              <div class="text-caption">置顶类目</div>
              <div class="text-h4 font-weight-bold mt-1">{{ pinnedCount }}</div>
              <div class="text-caption mt-1">有效期 3 天</div>
            </VCard>
          </VCol>
        </VRow>

        <VCard class="pa-5">
          <div class="text-h6 font-weight-bold mb-4">最近采集运行</div>
          <div v-if="!runs.length" class="text-medium-emphasis pa-4">还没有采集记录。</div>
          <div v-else class="amz-run-list">
            <div v-for="run in runs" :key="run.id" class="amz-run-row">
              <div class="d-flex align-center justify-space-between ga-2">
                <div class="d-flex align-center ga-2">
                  <VChip size="x-small" :color="statusColor(run.status)" variant="flat">
                    {{ statusText(run.status) }}
                  </VChip>
                  <span class="text-caption font-weight-medium">{{ run.kind === 'full' ? '全量' : run.kind === 'tree' ? '类目树' : '商品' }}</span>
                  <span class="text-caption text-medium-emphasis">{{ run.trigger === 'schedule' ? '定时' : '手动' }}</span>
                </div>
                <span class="text-caption text-medium-emphasis">{{ formatTime(run.started_at) }}</span>
              </div>
              <div class="text-body-2 mt-1">{{ run.message || '—' }}</div>
              <div class="text-caption text-medium-emphasis mt-1">
                节点 {{ run.categories_total }} · 叶子 {{ run.categories_ok }} · 商品 {{ run.products_total }}
              </div>
            </div>
          </div>
        </VCard>

        <VCard class="pa-5 mt-4">
          <div class="d-flex align-center justify-space-between mb-4">
            <div>
              <div class="text-h6 font-weight-bold">最近入库商品</div>
              <div class="text-caption text-medium-emphasis mt-1">来自 MP 主库 amz_products，点击卡片查看详情。</div>
            </div>
            <VChip color="success" variant="tonal">{{ productTotal }} 件</VChip>
          </div>
          <div v-if="!productCards.length" class="text-medium-emphasis pa-4">
            还没有入库商品。同步类目树后执行「采集叶子商品」或「全量采集」。
          </div>
          <div v-else class="amz-product-grid">
            <ProductCard
              v-for="product in productCards"
              :key="product.asin"
              :product="product"
              @select="openDetail"
            />
          </div>
        </VCard>
      </template>

      <template v-else>
        <VCard class="pa-5">
          <div class="amz-config-head">
            <div>
              <div class="text-h6 font-weight-bold">目录树采集配置</div>
              <div class="text-caption text-medium-emphasis mt-1">
                开关控制采集或跳过。父级开关连带全部子目录；采集器只入底叶子商品，父级商品由叶子汇总。
              </div>
            </div>
            <div class="amz-config-head__actions">
              <VTextField
                v-model="categorySearch"
                density="compact"
                hide-details
                prepend-inner-icon="mdi-magnify"
                placeholder="搜索类目 / node ID"
                clearable
                style="inline-size: 220px"
              />
              <VBtn size="small" variant="text" prepend-icon="mdi-unfold-more-horizontal" @click="expandAll">
                展开
              </VBtn>
              <VBtn size="small" variant="text" prepend-icon="mdi-unfold-less-horizontal" @click="collapseAll">
                收起
              </VBtn>
            </div>
          </div>

          <div class="amz-config-summary">
            <VChip size="small" variant="tonal" color="info">节点 {{ treeSummary.nodes }}</VChip>
            <VChip size="small" variant="tonal" color="warning">叶子 {{ treeSummary.leaves }}</VChip>
            <VChip size="small" variant="tonal" color="success">采集中 {{ treeSummary.enabled }}</VChip>
            <VChip size="small" variant="tonal" color="error">已跳过 {{ treeSummary.skipped }}</VChip>
            <VChip size="small" variant="tonal" color="secondary">置顶 {{ treeSummary.pinned }}</VChip>
            <VSpacer />
            <VBtn
              size="small"
              color="success"
              variant="tonal"
              prepend-icon="mdi-check-all"
              :loading="actionLoading === 'enable-all'"
              @click="toggleAllCategories(true)"
            >
              全部采集
            </VBtn>
            <VBtn
              size="small"
              color="error"
              variant="tonal"
              prepend-icon="mdi-cancel"
              :loading="actionLoading === 'skip-all'"
              @click="toggleAllCategories(false)"
            >
              全部跳过
            </VBtn>
          </div>

          <div v-if="!filteredTree.length" class="pa-8 text-center text-medium-emphasis">
            还没有类目。先点击「同步类目树」。
          </div>
          <div v-else class="amz-config-tree-scroll">
            <div class="amz-config-tree-head">
              <span class="amz-config-tree-head__name">类目</span>
              <span class="amz-config-tree-head__count">商品</span>
              <span class="amz-config-tree-head__switch">采集</span>
            </div>
            <CategoryTreeConfig
              :nodes="filteredTree"
              :expanded="treeExpanded"
              :busy-node-id="busyNodeId"
              @toggle-open="toggleOpen"
              @toggle="toggleTreeCategory"
              @pin="pinCategory"
            />
          </div>
        </VCard>
      </template>
    </template>

    <ProductDetailDrawer v-model="detailOpen" :product="selectedProduct" />
  </div>
</template>

<style scoped lang="scss">
.amz-collection-page {
  padding-block-end: var(--mp-bottom-clearance);
}

.amz-page-head {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  align-items: center;
  justify-content: space-between;
  margin-block-end: 18px;
}

.amz-page-head__title {
  display: flex;
  gap: 8px;
  align-items: center;
}

.amz-page-head__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.amz-collection-page__toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-block-end: 20px;
}

.amz-collection-page__view-tabs {
  margin-block-end: 18px;
  border-block-end: 1px solid rgba(var(--v-border-color), 0.3);
}

.amz-config-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 18px;
  margin-block-end: 16px;
}

.amz-config-head__actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.amz-config-summary {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  margin-block-end: 12px;
  padding: 9px 12px;
  border: 1px solid rgba(var(--v-border-color), 0.28);
  border-radius: 10px;
  background: rgba(var(--v-theme-surface-variant), 0.28);
}

.amz-config-tree-scroll {
  max-height: 640px;
  overflow-y: auto;
  padding-inline-end: 4px;
}

.amz-config-tree-head {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 3.4rem 3.6rem;
  gap: 8px;
  padding: 7px 10px;
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.05em;
  border-block-end: 1px solid rgba(var(--v-border-color), 0.3);
}

.amz-config-tree-head__name {
  padding-inline-start: 30px;
}

.amz-config-tree-head__count,
.amz-config-tree-head__switch {
  text-align: end;
}

.amz-category-list {
  max-height: 520px;
  overflow-y: auto;
  padding-right: 4px;
}

.amz-category-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto;
  align-items: center;
  gap: 8px;
  padding: 9px 0;
  border-block-end: 1px solid rgba(var(--v-border-color), 0.3);
}

.amz-run-list {
  max-height: 540px;
  overflow-y: auto;
}

.amz-run-row {
  padding: 11px 0;
  border-block-end: 1px solid rgba(var(--v-border-color), 0.3);
}

.amz-product-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(190px, 1fr));
  gap: 14px;
}
</style>
