<script setup lang="ts">
/**
 * 浏览商品 —— 原生数据浏览。
 *
 * 🔴 2026-12-09 用户要求：放弃 iframe 嵌原生亚马逊页面，
 *    改为浏览【后端采集好的数据】：
 *    左侧是复刻亚马逊站点的类目树菜单，右侧是商品网格。
 */
import { fetchCategoryTree, fetchRankings, fetchSites, type CategoryTreeNode, type ProductItem } from '@/api/selection'
import CategoryTree from '@/components/selection/CategoryTree.vue'

const tree = ref<CategoryTreeNode[]>([])
const items = ref<ProductItem[]>([])
const selected = ref<string | null>(null)
const loading = ref(false)
const treeLoading = ref(true)
const keyword = ref('')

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

watch(selected, loadItems)

onMounted(async () => {
  await loadSites()
  await loadTree()
  await loadItems()
})

function formatPrice(value?: number | null) {
  if (value === null || value === undefined) return '—'
  return `$${Number(value).toFixed(2)}`
}
</script>

<template>
  <div>
    <div class="d-flex align-center justify-space-between mb-4 flex-wrap ga-2">
      <div>
        <h1 class="text-h5 font-weight-bold">浏览商品</h1>
        <p class="text-body-2 text-medium-emphasis mb-0">
          浏览后端采集好的数据 · 共 {{ items.length }} 个商品
        </p>
      </div>
      <div class="d-flex ga-2 align-center">
        <VSelect
          v-model="currentSite"
          :items="sites.map((s: any) => ({ title: s.name, value: s.key }))"
          density="compact"
          hide-details
          style="min-width: 10rem"
          prepend-inner-icon="mdi-earth"
          label="站点"
        />
        <VTextField
          v-model="keyword"
          density="compact"
          hide-details
          placeholder="搜索当前类目内的商品"
          style="min-width: 14rem"
          clearable
        />
      </div>
    </div>

    <VProgressLinear v-if="treeLoading || loading" indeterminate color="primary" class="mb-4" />

    <div class="browse-layout">
      <div class="browse-tree">
        <CategoryTree v-model="selected" :nodes="tree" />
      </div>

      <div class="browse-content">
        <div v-if="filteredItems.length" class="product-grid">
          <VCard v-for="item in filteredItems" :key="item.asin" class="product-card">
            <div class="product-card__image">
              <span v-if="item.rank" class="product-card__rank">{{ item.rank }}</span>
              <img v-if="item.image_url" :src="item.image_url" :alt="item.title" loading="lazy" />
              <span v-else class="text-caption text-medium-emphasis">无图</span>
            </div>
            <VCardItem class="pb-1">
              <VCardTitle class="product-card__title">{{ item.title || item.asin }}</VCardTitle>
            </VCardItem>
            <VCardText class="py-1 d-flex align-center justify-space-between">
              <span class="product-card__price">{{ formatPrice(item.price) }}</span>
              <span v-if="item.sales_30d" class="text-caption text-success num">{{ item.sales_30d }} 件/月</span>
              <span v-else-if="item.est_sales_30d" class="text-caption text-medium-emphasis num">估 {{ item.est_sales_30d }}</span>
            </VCardText>
            <VCardText class="pt-0 pb-2 d-flex flex-wrap ga-1">
              <VChip v-if="item.rating" size="x-small" variant="tonal" color="warning">★ {{ item.rating.toFixed(1) }}</VChip>
              <VChip v-if="item.stock === 0" size="x-small" variant="tonal" color="error">无货</VChip>
              <VChip v-else-if="item.stock && item.stock > 0" size="x-small" variant="tonal" color="warning">仅剩 {{ item.stock }}</VChip>
              <VChip v-if="item.category_name" size="x-small" variant="tonal">{{ item.category_name }}</VChip>
            </VCardText>
          </VCard>
        </div>

        <div v-else-if="!loading" class="text-center text-medium-emphasis py-12">
          <VIcon icon="mdi-web" size="64" class="mb-4" />
          <div class="text-h6 mb-1">该类目暂无商品</div>
          <div class="text-body-2">先在「运行记录」页触发一次采集</div>
        </div>
      </div>
    </div>
  </div>
</template>
