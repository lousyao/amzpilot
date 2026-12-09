<script setup lang="ts">
/**
 * 浏览商品 —— 原生数据浏览。
 *
 * 🔴 2026-12-09 用户要求：放弃 iframe 嵌原生亚马逊页面，
 *    改为浏览【后端采集好的数据】：
 *    左侧是复刻亚马逊站点的类目树菜单，右侧是商品网格。
 */
import {
  collectCategoryTree,
  fetchCategoryChildren,
  fetchCategoryTree,
  fetchRankings,
  fetchSites,
  enqueueCategory,
  fetchStats,
  fetchEnrichStatus,
  startProductEnrich,
  prioritizeCategoryTarget,
  type CategoryTreeNode,
  type ProductItem,
} from '@/api/selection'
import CategoryTree from '@/components/selection/CategoryTree.vue'
import ProductDetailDrawer from '@/components/selection/ProductDetailDrawer.vue'
import AsinBadge from '@/components/common/AsinBadge.vue'
import StarRating from '@/components/common/StarRating.vue'

const tree = ref<CategoryTreeNode[]>([])
const items = ref<ProductItem[]>([])
const selected = ref<string | null>(null)
const loading = ref(false)
const treeLoading = ref(true)
const keyword = ref('')
const collecting = ref(false)
// 库统计：商品数（ASIN 去重）与快照条数
const stats = ref<Record<string, any>>({})
const expanding = ref<string | null>(null)
const toast = ref('')
const showToast = ref(false)

function notify(text: string) {
  toast.value = text
  showToast.value = true
  setTimeout(() => { showToast.value = false }, 2500)
}

// 商品详情抽屉
const detailOpen = ref(false)
const detailItem = ref<ProductItem | null>(null)
// 「优先采集类目」按钮的瞬时状态
const prioritizing = ref(false)

// 详情补全（品牌 / BSR / 包装尺寸）：后台慢速补，页面显示进度
const enrichStatus = ref<Record<string, any>>({})
let enrichTimer: ReturnType<typeof setInterval> | null = null

async function loadEnrichStatus() {
  try {
    enrichStatus.value = (await fetchEnrichStatus()) || {}
  } catch { /* 忽略 */ }
}

async function startEnrich() {
  try {
    await startProductEnrich(60)
    await loadEnrichStatus()
    notify('开始补全商品详情（每 5-9 秒一个，自动避开采集时段）')
  } catch (error: any) {
    notify(error?.message || '启动失败')
  }
}

/** 选中类目的名称与祖先路径（面包屑） */
const selectedPath = computed<string[]>(() => {
  if (!selected.value) return []
  const walk = (list: CategoryTreeNode[], chain: CategoryTreeNode[]): CategoryTreeNode[] => {
    for (const node of list) {
      const here = [...chain, node]
      if (node.id === selected.value) return here
      const found = walk(node.children || [], here)
      if (found.length) return found
    }
    return []
  }
  return walk(tree.value, []).map(n => n.name)
})


// 国家站点下拉（为未来多站点打基础）
const sites = ref<any[]>([])
const currentSite = ref<string>('us')
async function loadSites() {
  try {
    sites.value = ((await fetchSites()) || []).filter((s: any) => s.enabled)
    if (!sites.value.some((s: any) => s.key === currentSite.value) && sites.value.length) {
      currentSite.value = sites.value[0].key
    }
  } catch { /* 忽略 */ }
}

/** 树接口（后端提供全站子类目树） */
async function loadTree() {
  treeLoading.value = true
  try {
    tree.value = (await fetchCategoryTree()) || []
  } catch (error) {
    console.error('[browser] 加载类目树失败', error)
    tree.value = []
  } finally {
    treeLoading.value = false
  }
}

/** 商品列表 */
async function loadItems() {
  loading.value = true
  try {
    items.value =
      (await fetchRankings({ category_id: selected.value || undefined, limit: 120 })) || []
  } catch (error) {
    console.error('[browser] 加载商品失败', error)
    items.value = []
  } finally {
    loading.value = false
  }
}

const filteredItems = computed<ProductItem[]>(() => {
  const kw = keyword.value.trim().toLowerCase()
  if (!kw) return items.value
  return items.value.filter(
    (i) =>
      (i.title || '').toLowerCase().includes(kw) ||
      (i.asin || '').toLowerCase().includes(kw) ||
      (i.brand || '').toLowerCase().includes(kw),
  )
})

watch(selected, async (id) => {
  loadItems()
  if (!id) return
  // 浏览即预采集：只把当前类目缺评分/评价的商品插队，不扫全站；
  // 同一类目 10 分钟内只触发一次，避免来回点类目刷请求。
  const key = `amz_precollect_${id}`
  const last = Number(localStorage.getItem(key) || 0)
  if (Date.now() - last < 10 * 60 * 1000) return
  localStorage.setItem(key, String(Date.now()))
  try {
    const res: any = await enqueueCategory(id, 20)
    if (res?.queued) notify(`已把当前类目 ${res.queued} 个商品的详情加入补全队列`)
  } catch (error) {
    console.warn('[browser] 预采集当前类目失败', error)
  }
})

/** 把当前选中的类目置顶为「优先采集」 */
async function prioritizeSelected() {
  if (!selected.value) return
  prioritizing.value = true
  try {
    await prioritizeCategoryTarget(selected.value)
    await loadTree()
  } catch (error) {
    console.error('[browser] 置顶类目失败', error)
  } finally {
    prioritizing.value = false
  }
}

/** 按需展开某个类目的下一层（只抓这一页，几秒） */
async function expandNode(id: string) {
  if (expanding.value) return
  expanding.value = id
  try {
    const children = await fetchCategoryChildren(id)
    await loadTree()
    if (!children?.length) notify('该类目在亚马逊上没有下一层')
  } catch (error: any) {
    console.error('[browser] 展开子类目失败', error)
    notify(error?.message || '展开失败，可能是防风控冷却')
  } finally {
    expanding.value = null
  }
}

/** 打开商品详情 */
function openDetail(item: ProductItem) {
  detailItem.value = item
  detailOpen.value = true
}

/** 采集美国站类目（默认只展开一级：40 个顶层 + 约 500 个子类目，几分钟） */
async function collectTree() {
  collecting.value = true
  try {
    await collectCategoryTree(1)
    // 采集是后台任务，轮询一下让菜单尽快出现
    for (let i = 0; i < 40 && !tree.value.length; i += 1) {
      await new Promise(resolve => setTimeout(resolve, 3000))
      await loadTree()
    }
  } catch (error) {
    console.error('[browser] 触发类目采集失败', error)
  } finally {
    collecting.value = false
  }
}

onMounted(async () => {
  await loadSites()
  await loadTree()
  await loadItems()
  try {
    stats.value = (await fetchStats()) || {}
  } catch { /* 忽略 */ }
  await loadEnrichStatus()
  enrichTimer = setInterval(loadEnrichStatus, 5000)
})

onBeforeUnmount(() => {
  if (enrichTimer) clearInterval(enrichTimer)
})

function formatPrice(value?: number | null) {
  if (value === null || value === undefined) return '—'
  return `$${Number(value).toFixed(2)}`
}
</script>

<template>
  <div>
    <VSnackbar v-model="showToast" :timeout="2500" location="top" color="primary">{{ toast }}</VSnackbar>
    <div class="d-flex align-center justify-space-between mb-4 flex-wrap ga-2">
      <div style="min-width: 0">
        <h1 class="text-h5 font-weight-bold">浏览商品</h1>
        <p class="text-body-2 text-medium-emphasis mb-0 d-flex align-center ga-1 flex-wrap">
          <template v-if="selectedPath.length">
            <span>类目：</span>
            <template v-for="(name, i) in selectedPath" :key="i">
              <VIcon v-if="i" icon="mdi-chevron-right" size="14" />
              <span>{{ name }}</span>
            </template>
            <span class="mx-1">·</span>
          </template>
          <span>{{ filteredItems.length }} 个商品</span>
          <span v-if="stats.snapshots" class="text-medium-emphasis">
            · 本库 {{ stats.products ?? items.length }} 个 ASIN / {{ stats.snapshots }} 条采集快照
          </span>
          <VBtn
            v-if="selected"
            size="x-small"
            variant="tonal"
            color="primary"
            class="ms-2"
            prepend-icon="mdi-arrow-up-bold"
            :loading="prioritizing"
            @click="prioritizeSelected"
          >
            优先采集类目
          </VBtn>
        </p>
      </div>
      <div class="d-flex ga-2 align-center">
        <VBtn
          size="small"
          variant="tonal"
          color="secondary"
          prepend-icon="mdi-text-box-search-outline"
          :loading="enrichStatus.running"
          :disabled="enrichStatus.running"
          @click="startEnrich"
        >
          {{ enrichStatus.running ? `补详情 ${enrichStatus.done}/${enrichStatus.total}` : '补全商品详情' }}
        </VBtn>
        <VSelect
          v-model="currentSite"
          :items="sites.map((s: any) => ({ title: s.name, value: s.key }))"
          density="compact"
          hide-details
          variant="outlined"
          style="min-width: 9.5rem"
          prepend-inner-icon="mdi-earth"
          label="站点"
        />
        <VTextField
          v-model="keyword"
          density="compact"
          hide-details
          variant="outlined"
          placeholder="搜索当前类目内的商品"
          style="min-width: 14rem"
          clearable
          prepend-inner-icon="mdi-magnify"
        />
      </div>
    </div>

    <VProgressLinear v-if="treeLoading || loading" indeterminate color="primary" class="mb-4" />

    <div class="browse-layout">
      <div class="browse-tree">
        <CategoryTree v-model="selected" :nodes="tree" @expand="expandNode" />
      </div>

      <div class="browse-content">
        <div v-if="filteredItems.length" class="product-grid">
          <VCard v-for="item in filteredItems" :key="item.asin" class="product-card" @click="openDetail(item)">
            <div class="product-card__image">
              <span v-if="item.rank" class="product-card__rank">{{ item.rank }}</span>
              <img v-if="item.image_url" :src="item.image_url" :alt="item.title" loading="lazy" />
              <span v-else class="text-caption text-medium-emphasis">无图</span>
            </div>
            <VCardItem class="pb-1">
              <VCardTitle class="product-card__title">{{ item.title || item.asin }}</VCardTitle>
              <div class="mt-1">
                <AsinBadge :asin="item.asin" />
              </div>
            </VCardItem>
            <VCardText class="py-1 d-flex align-center justify-space-between">
              <span class="product-card__price">{{ formatPrice(item.price) }}</span>
              <span v-if="item.sales_30d" class="text-caption text-success num">{{ item.sales_30d }} 件/月</span>
              <span v-else-if="item.est_sales_30d" class="text-caption text-medium-emphasis num">估 {{ item.est_sales_30d }}</span>
            </VCardText>
            <VCardText class="pt-0 pb-2 d-flex flex-wrap ga-1">
              <StarRating :rating="item.rating" :reviews="item.reviews" :size="13" />
              <VChip v-if="item.stock === 0" size="x-small" variant="tonal" color="error">无货</VChip>
              <VChip v-else-if="item.stock && item.stock > 0" size="x-small" variant="tonal" color="warning">仅剩 {{ item.stock }}</VChip>
              <VChip v-if="item.category_name && item.category_name !== 'New Releases'" size="x-small" variant="tonal">{{ item.category_name }}</VChip>
            </VCardText>
          </VCard>
        </div>

        <!-- 还没有类目树：引导先采集美国站类目 -->
        <div v-else-if="!tree.length && !treeLoading" class="text-center text-medium-emphasis py-12">
          <VIcon icon="mdi-sitemap-outline" size="56" class="mb-2" />
          <div class="text-h6 mb-1">还没有类目数据</div>
          <div class="text-body-2 mb-4">采集亚马逊美国站的类目菜单，之后就能按类目浏览商品</div>
          <VBtn color="primary" :loading="collecting" prepend-icon="mdi-cloud-download-outline" @click="collectTree">
            采集美国站类目
          </VBtn>
        </div>

        <div v-else-if="!loading" class="text-center text-medium-emphasis py-12">
          <VIcon icon="mdi-package-variant" size="56" class="mb-2" />
          <div class="text-h6 mb-1">
            {{ selected ? '该类目暂无商品' : '暂无商品' }}
          </div>
          <div class="text-body-2">采集会按「采集类目」里启用的类目抓 New Releases 榜单</div>
        </div>
      </div>
    </div>

    <ProductDetailDrawer v-model="detailOpen" :product="detailItem" />
  </div>
</template>
