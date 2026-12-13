<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useToast } from 'vue-toastification'
import ProductCard from '@/components/amz/ProductCard.vue'
import { getAmzDiscover, getAmzDiscoverSources, type AmzDiscoverSource, type AmzProduct, type AmzSort } from '@/api/amz'
import { useDynamicHeaderTab } from '@/composables/useDynamicHeaderTab'
import { useAmzSiteStore } from '@/stores'

const toast = useToast()
const router = useRouter()
const { registerHeaderTab } = useDynamicHeaderTab()
const siteStore = useAmzSiteStore()

const sources = ref<AmzDiscoverSource[]>([])
const active = ref('')
const products = ref<AmzProduct[]>([])
const page = ref(1)
const total = ref(0)
const sort = ref<AmzSort>('reviews')
const loading = ref(false)
const ready = ref(false)

/** 详情只有一套页面式实现，全站统一跳 /amz/product。 */
function openDetail(product: AmzProduct) {
  if (!product?.asin) return
  router.push({ path: '/amz/product', query: { asin: product.asin, site_id: String(siteStore.siteId || 1) } })
}

const tabs = computed(() =>
  sources.value.map(source => ({
    title: source.name,
    tab: source.name,
  })),
)

const activeSource = computed(() => sources.value.find(source => source.name === active.value))
const canLoadMore = computed(() => products.value.length < total.value)

const sortOptions = [
  { title: '评价最多', value: 'reviews' },
  { title: '评分最高', value: 'rating' },
  { title: '价格从低到高', value: 'price_asc' },
  { title: '价格从高到低', value: 'price_desc' },
  { title: '最新入库', value: 'newest' },
]

registerHeaderTab({
  items: tabs,
  modelValue: active,
})

/** 记录已加载的站点，避免首个挂载与 siteId 就绪之间重复请求导致互相取消。 */
let sourcesSite: number | undefined
let sourcesLoading = false

async function loadSources(force = false) {
  const sid = siteStore.siteId || undefined
  // 同一站点的重复请求直接复用进行中的那次，否则两条并发会被请求优化器相互取消
  if (!force && sourcesLoading) return
  if (!force && sources.value.length && sourcesSite === sid) return
  sourcesLoading = true
  try {
    const data = await getAmzDiscoverSources(sid)
    sources.value = data || []
    sourcesSite = sid
    // 换国家后类目可能整套不同，重置到第一个大类
    if (sources.value.length && !sources.value.some(source => source.name === active.value)) {
      active.value = sources.value[0].name
    }
    ready.value = true
  } catch (error: any) {
    toast.error(error?.message || '探索类目加载失败', { toastId: 'amz-explore-sources' })
    ready.value = true
  } finally {
    sourcesLoading = false
  }
}

async function loadProducts(reset = false) {
  if (!active.value || loading.value) return
  if (reset) {
    page.value = 1
    products.value = []
    total.value = 0
  }

  loading.value = true
  try {
    const data = await getAmzDiscover(active.value, page.value, 30, sort.value, siteStore.siteId || undefined)
    total.value = data.total || 0
    products.value = reset ? data.items || [] : [...products.value, ...(data.items || [])]
    // 用实时总数回写当前大类的角标，避免顶部还显示旧快照的数量
    const hit = sources.value.find(source => source.name === active.value)
    if (hit && reset && data.total) hit.count = data.total
  } catch (error: any) {
    toast.error(error?.message || '商品加载失败', { toastId: 'amz-explore-products' })
  } finally {
    loading.value = false
  }
}

async function loadMore() {
  if (!canLoadMore.value || loading.value) return
  page.value += 1
  await loadProducts(false)
}

watch(active, value => {
  if (value && ready.value) void loadProducts(true)
})

watch(sort, () => {
  if (active.value) void loadProducts(true)
})

// 右上角切换国家后，探索按新国家重新拉类目和商品
watch(
  () => siteStore.siteId,
  async (next, prev) => {
    if (next === prev) return
    // 只清商品，类目交给 loadSources 按新站点覆盖；避免清空后并发互相取消
    products.value = []
    total.value = 0
    await loadSources()
    if (active.value) await loadProducts(true)
  },
)

// 从推荐页切过来时，上一个页面的在途请求可能把类目请求挤掉，
// 请求既不成功也不报错时骨架屏会一直转；3 秒兜底重试一次并选上第一个大类。
let rescueTimer: number | undefined

onMounted(() => {
  // loadSites 不能挡住首屏；类目本身不依赖站点列表就绪
  void siteStore.loadSites().catch(() => null)
  void (async () => {
    await loadSources()
    if (active.value) await loadProducts(true)
  })()
  rescueTimer = window.setTimeout(async () => {
    if (!ready.value) {
      await loadSources(true)
      if (active.value) await loadProducts(true)
    } else if (!active.value && sources.value.length) {
      active.value = sources.value[0].name
      await loadProducts(true)
    }
  }, 3000)
})

onBeforeUnmount(() => {
  if (rescueTimer) window.clearTimeout(rescueTimer)
})
</script>

<template>
  <div class="amz-explore">
    <header class="amz-page-head amz-explore__header">
      <div class="amz-page-head__main">
        <div class="amz-page-head__title">
          <VIcon icon="mdi-magnify" size="22" class="text-medium-emphasis" />
          <h1 class="text-h5 font-weight-bold ma-0">探索商品</h1>
        </div>
        <p class="text-body-2 text-medium-emphasis mt-1 mb-0">
          {{ activeSource ? `${activeSource.name} · ${activeSource.count} 件已采集商品` : '按 Amazon 一级大类浏览本地选品库' }}
        </p>
      </div>

      <div class="amz-explore__controls">
        <VChip variant="tonal" color="primary" prepend-icon="mdi-database-outline">
          {{ total || activeSource?.count || 0 }} 件
        </VChip>
        <VSelect
          v-model="sort"
          :items="sortOptions"
          item-title="title"
          item-value="value"
          density="compact"
          variant="outlined"
          hide-details
          class="amz-explore__sort"
        />
      </div>
    </header>

    <div v-if="!ready" class="amz-explore__grid">
      <VSkeletonLoader v-for="index in 8" :key="index" type="image,text" />
    </div>

    <div v-else-if="products.length" class="amz-explore__grid">
      <ProductCard v-for="product in products" :key="product.asin" :product="product" @select="openDetail" />
    </div>

    <VAlert v-else-if="!loading" variant="tonal" type="info" class="mt-4">
      当前类目暂无商品。
    </VAlert>

    <div class="amz-explore__load">
      <VBtn
        v-if="canLoadMore"
        color="primary"
        variant="tonal"
        :loading="loading"
        prepend-icon="mdi-chevron-down"
        @click="loadMore"
      >
        加载更多
      </VBtn>
      <span v-else-if="products.length" class="amz-explore__end">已加载全部 {{ total }} 件</span>
    </div>
  </div>
</template>

<style scoped lang="scss">
.amz-explore {
  padding-block-end: var(--mp-bottom-clearance);
}

.amz-explore__header {
  margin-block-end: 20px;
}

.amz-page-head {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  align-items: flex-end;
  justify-content: space-between;
}

.amz-page-head__main {
  min-inline-size: 0;
}

.amz-page-head__title {
  display: flex;
  gap: 8px;
  align-items: center;
}

.amz-explore__controls {
  display: flex;
  align-items: center;
  gap: 10px;
}

.amz-explore__sort {
  inline-size: 168px;
}

.amz-explore__grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(190px, 1fr));
  gap: 14px;
}

.amz-explore__load {
  display: flex;
  justify-content: center;
  padding-block: 28px 8px;
}

.amz-explore__end {
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 12px;
}

@media (max-width: 700px) {
  .amz-explore__header {
    align-items: flex-start;
    flex-direction: column;
  }

  .amz-explore__grid {
    grid-template-columns: repeat(auto-fill, minmax(155px, 1fr));
  }
}
</style>
