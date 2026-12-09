<script setup lang="ts">
/**
 * New Releases 榜单 —— 主图 + 销量 + 单价 + 基础信息。
 */
import {
  addWatchItem,
  fetchRankings,
  fetchSelection,
  fetchWatchlist,
  type ProductItem,
} from '@/api/selection'
import AsinBadge from '@/components/common/AsinBadge.vue'
import StarRating from '@/components/common/StarRating.vue'
import ProductDetailDrawer from '@/components/selection/ProductDetailDrawer.vue'

const items = ref<ProductItem[]>([])
const loading = ref(true)
const sortBy = ref('rank')
const categoryId = ref('')
const keyword = ref('')

const categories = ref<any[]>([])

const sorted = computed(() => {
  const list = [...items.value]
  switch (sortBy.value) {
    case 'price_asc': return list.sort((a, b) => (a.price ?? 1e9) - (b.price ?? 1e9))
    case 'price_desc': return list.sort((a, b) => (b.price ?? 0) - (a.price ?? 0))
    case 'sales': return list.sort((a, b) => (b.sales_30d ?? b.est_sales_30d ?? 0) - (a.sales_30d ?? a.est_sales_30d ?? 0))
    case 'rating': return list.sort((a, b) => (b.rating ?? 0) - (a.rating ?? 0))
    case 'score': return list.sort((a, b) => (b.score ?? 0) - (a.score ?? 0))
    default: return list.sort((a, b) => (a.rank ?? 1e9) - (b.rank ?? 1e9))
  }
})

const filtered = computed(() => {
  const kw = keyword.value.trim().toLowerCase()
  if (!kw) return sorted.value
  return sorted.value.filter(
    (i) =>
      (i.title || '').toLowerCase().includes(kw) ||
      (i.asin || '').toLowerCase().includes(kw) ||
      (i.brand || '').toLowerCase().includes(kw),
  )
})

const addedAsins = ref<Set<string>>(new Set())
// 榜单单品详情抽屉（和浏览商品共用同一个组件）
const detailOpen = ref(false)
const detailItem = ref<ProductItem | null>(null)

function openDetail(item: ProductItem) {
  detailItem.value = item
  detailOpen.value = true
}
const toast = ref('')
const showToast = ref(false)

/** 加入选品库（榜单 → 选品库联动） */
async function addToWatch(item: ProductItem) {
  try {
    await addWatchItem({
      asin: item.asin,
      title: item.title,
      source: 'ranking',
      price: item.price ?? null,
      rating: item.rating ?? null,
      image_url: item.image_url,
    })
    addedAsins.value = new Set([
      ...addedAsins.value,
      String(item.asin || '').toUpperCase(),
    ])
    toast.value = `已加入选品库：${item.asin}`
    showToast.value = true
    setTimeout(() => { showToast.value = false }, 2500)
  } catch (error: any) {
    toast.value = error?.message || '加入失败'
    showToast.value = true
    setTimeout(() => { showToast.value = false }, 3000)
  }
}

async function load() {
  loading.value = true
  try {
    items.value = (await fetchRankings({ category_id: categoryId.value || undefined, limit: 200 })) || []
  } catch (error) {
    console.error('[rankings] 加载失败', error)
  } finally {
    loading.value = false
  }
}

/** 拉取选品库里已有的 ASIN，保证刷新后按钮仍是「已加入选品库」 */
async function loadWatchState() {
  try {
    const list = (await fetchWatchlist()) || []
    addedAsins.value = new Set((list as any[]).map((w) => String(w.asin || '').toUpperCase()))
  } catch (error) {
    console.warn('[rankings] 选品库状态加载失败', error)
  }
}

onMounted(async () => {
  await Promise.all([load(), loadWatchState()])
  try {
    const { fetchCategories } = await import('@/api/selection')
    categories.value = (await fetchCategories()) || []
  } catch { /* 忽略 */ }
})
</script>

<template>
  <div>
    <VSnackbar v-model="showToast" :timeout="2500" location="top" color="success">{{ toast }}</VSnackbar>
    <div class="d-flex align-center justify-space-between mb-4 flex-wrap ga-2">
      <div>
        <h1 class="text-h5 font-weight-bold">New Releases 榜单</h1>
        <p class="text-body-2 text-medium-emphasis mb-0">共 {{ filtered.length }} 个商品</p>
      </div>
      <div class="d-flex ga-2 align-center">
        <VSelect
          v-model="categoryId"
          :items="[{ title: '全部类目', value: '' }, ...categories.map((c: any) => ({ title: c.name, value: c.id }))]"
          density="compact"
          hide-details
          style="min-width: 12rem"
          @update:model-value="load"
        />
        <VSelect
          v-model="sortBy"
          :items="[
            { title: '榜单排名', value: 'rank' },
            { title: '优选得分', value: 'score' },
            { title: '近30天销量', value: 'sales' },
            { title: '价格从低到高', value: 'price_asc' },
            { title: '价格从高到低', value: 'price_desc' },
            { title: '评分', value: 'rating' },
          ]"
          density="compact"
          hide-details
          style="min-width: 10rem"
        />
        <VTextField
          v-model="keyword"
          density="compact"
          hide-details
          placeholder="搜索标题 / ASIN / 品牌"
          style="min-width: 12rem"
          clearable
        />
      </div>
    </div>

    <VProgressLinear v-if="loading" indeterminate color="primary" class="mb-4" />

    <div v-if="filtered.length" class="product-grid">
      <VCard
        v-for="item in filtered"
        :key="item.asin"
        class="product-card product-card--clickable"
        @click="openDetail(item)"
      >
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
          <span class="product-card__price">{{ item.price != null ? `$${item.price.toFixed(2)}` : '—' }}</span>
          <span v-if="item.sales_30d" class="text-caption text-success num">{{ item.sales_30d }} 件/月</span>
          <span v-else-if="item.est_sales_30d" class="text-caption text-medium-emphasis num">估 {{ item.est_sales_30d }}</span>
        </VCardText>
        <VCardText class="pt-0 pb-2 d-flex flex-wrap ga-1 align-center">
          <StarRating :rating="item.rating" :reviews="item.reviews" :size="13" />
          <VChip v-if="item.category_name && item.category_name !== 'New Releases'" size="x-small" variant="tonal">{{ item.category_name }}</VChip>
          <VChip v-if="item.stock === 0" size="x-small" variant="tonal" color="error">无货</VChip>
          <VChip v-else-if="item.stock && item.stock > 0" size="x-small" variant="tonal" color="warning">
            仅剩 {{ item.stock }}
          </VChip>
        </VCardText>
        <VCardText class="pt-0 pb-2">
          <VBtn
            size="x-small"
            :variant="addedAsins.has(item.asin) ? 'flat' : 'tonal'"
            :color="addedAsins.has(item.asin) ? 'success' : 'primary'"
            block
            :prepend-icon="addedAsins.has(item.asin) ? 'mdi-check-circle' : 'mdi-bookmark-plus-outline'"
            :disabled="addedAsins.has(item.asin)"
            @click.stop="addToWatch(item)"
          >
            {{ addedAsins.has(item.asin) ? '已加入选品库' : '加入选品库' }}
          </VBtn>
        </VCardText>
      </VCard>
    </div>

    <div v-else-if="!loading" class="text-center text-medium-emphasis py-12">
      <VIcon icon="mdi-package-variant" size="64" class="mb-4" />
      <div class="text-h6 mb-1">暂无数据</div>
      <div class="text-body-2">点右上角「立即采集」抓取 Amazon New Releases 榜单</div>
    </div>

    <ProductDetailDrawer v-model="detailOpen" :product="detailItem" />
  </div>
</template>

<style scoped>
.product-card--clickable {
  cursor: pointer;
  transition: box-shadow 0.15s ease, transform 0.15s ease;
}
.product-card--clickable:hover {
  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.12);
  transform: translateY(-2px);
}
</style>
