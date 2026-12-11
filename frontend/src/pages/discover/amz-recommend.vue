<script setup lang="ts">
import { onActivated, onMounted, ref, watch } from 'vue'
import { useToast } from 'vue-toastification'
import ProductRail from '@/components/amz/ProductRail.vue'
import ProductDetailDrawer from '@/components/amz/ProductDetailDrawer.vue'
import { getAmzHome, type AmzProduct, type AmzSection } from '@/api/amz'
import { useAmzSiteStore } from '@/stores'

const toast = useToast()
const siteStore = useAmzSiteStore()
const sections = ref<AmzSection[]>([])
const total = ref(0)
const loading = ref(true)
const selectedProduct = ref<AmzProduct | null>(null)
const detailOpen = ref(false)

/** 采集在后台持续增长，隔一段时间回到本页要重新取数，避免一直看旧榜单。 */
const REFRESH_INTERVAL_MS = 60_000
let lastLoadedAt = 0

function openDetail(product: AmzProduct) {
  selectedProduct.value = product
  detailOpen.value = true
}

async function loadHome(force = false) {
  if (!force && Date.now() - lastLoadedAt < REFRESH_INTERVAL_MS) return
  loading.value = sections.value.length === 0
  try {
    const data = await getAmzHome(10, siteStore.siteId || undefined)
    sections.value = data.sections || []
    total.value = data.total || 0
    lastLoadedAt = Date.now()
  } catch (error: any) {
    toast.error(error?.message || '商品推荐加载失败', { toastId: 'amz-recommend-load' })
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  // 站点列表不能阻塞首屏；siteId 就绪后 watch 会按新值补一次
  void siteStore.loadSites().catch(() => null)
  void loadHome(true)
})

// 组件被 keepAlive 缓存，切回来时按节流重新取数
onActivated(() => {
  void loadHome()
})

// 右上角切换国家后，推荐跟着换国家
watch(
  () => siteStore.siteId,
  (next, prev) => {
    if (next === prev) return
    void loadHome(true)
  },
)
</script>

<template>
  <div class="amz-recommend">
    <div class="amz-page-head">
      <div class="amz-page-head__main">
        <div class="amz-page-head__title">
          <VIcon icon="mdi-compass-outline" size="22" class="text-medium-emphasis" />
          <h1 class="text-h5 font-weight-bold ma-0">今日选品推荐</h1>
        </div>
        <p class="text-body-2 text-medium-emphasis mt-1 mb-0">
          从本地已采集的 {{ total || '—' }} 件{{ siteStore.currentSiteName }}商品中，按热销、高分、性价比与上新维度筛选。
        </p>
      </div>
      <div class="amz-page-head__actions">
        <VBtn color="primary" variant="flat" prepend-icon="mdi-magnify" to="/discover">去探索</VBtn>
      </div>
    </div>

    <template v-if="loading">
      <ProductRail title="正在读取本地选品库" :products="[]" loading />
      <ProductRail title="正在生成推荐" :products="[]" loading />
    </template>

    <template v-else>
      <ProductRail
        v-for="section in sections"
        :key="section.key"
        :title="section.title"
        :subtitle="section.subtitle"
        :products="section.products"
        @select="openDetail"
      />
    </template>

    <ProductDetailDrawer v-model="detailOpen" :product="selectedProduct" />
  </div>
</template>

<style scoped lang="scss">
.amz-recommend {
  padding-block-end: var(--mp-bottom-clearance);
}

.amz-page-head {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  align-items: flex-end;
  justify-content: space-between;
  margin-block-end: 24px;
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
</style>
