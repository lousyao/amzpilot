<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useToast } from 'vue-toastification'
import ProductRail from '@/components/amz/ProductRail.vue'
import ProductDetailDrawer from '@/components/amz/ProductDetailDrawer.vue'
import { getAmzHome, type AmzProduct, type AmzSection } from '@/api/amz'

const toast = useToast()
const sections = ref<AmzSection[]>([])
const total = ref(0)
const loading = ref(true)
const selectedProduct = ref<AmzProduct | null>(null)
const detailOpen = ref(false)

function openDetail(product: AmzProduct) {
  selectedProduct.value = product
  detailOpen.value = true
}

async function loadHome() {
  loading.value = true
  try {
    const data = await getAmzHome(10)
    sections.value = data.sections || []
    total.value = data.total || 0
  } catch (error: any) {
    toast.error(error?.message || '商品推荐加载失败')
  } finally {
    loading.value = false
  }
}

onMounted(loadHome)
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
          从本地已采集的 {{ total || '—' }} 件美国站商品中，按热销、高分、性价比与上新维度筛选。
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
