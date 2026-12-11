<script setup lang="ts">
import ProductCard from './ProductCard.vue'
import type { AmzProduct } from '@/api/amz'

defineProps<{
  title: string
  subtitle?: string
  products: AmzProduct[]
  loading?: boolean
}>()

const emit = defineEmits<{ select: [AmzProduct] }>()
</script>

<template>
  <section class="amz-product-rail">
    <header class="amz-product-rail__header">
      <div>
        <h2 class="amz-product-rail__title">{{ title }}</h2>
        <p v-if="subtitle" class="amz-product-rail__subtitle">{{ subtitle }}</p>
      </div>
      <span class="amz-product-rail__count">{{ products.length }} 件</span>
    </header>

    <div v-if="loading" class="amz-product-rail__track">
      <VCard v-for="index in 5" :key="index" class="amz-product-rail__skeleton">
        <VSkeletonLoader type="image" />
        <VSkeletonLoader type="text" />
      </VCard>
    </div>

    <div v-else-if="products.length" class="amz-product-rail__track">
      <ProductCard
        v-for="product in products"
        :key="product.asin"
        :product="product"
        class="amz-product-rail__card"
        @select="p => emit('select', p)"
      />
    </div>

    <VAlert v-else variant="tonal" density="compact" type="info">当前分区暂无商品</VAlert>
  </section>
</template>

<style scoped lang="scss">
.amz-product-rail {
  margin-block-end: 30px;
}

.amz-product-rail__header {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  margin-block-end: 12px;
}

.amz-product-rail__title {
  font-size: 19px;
  font-weight: 800;
  letter-spacing: -0.01em;
}

.amz-product-rail__subtitle {
  margin-block-start: 3px;
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 12px;
}

.amz-product-rail__count {
  flex: none;
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 12px;
}

.amz-product-rail__track {
  display: grid;
  grid-auto-flow: column;
  grid-auto-columns: minmax(190px, 220px);
  gap: 14px;
  overflow-x: auto;
  padding-block: 4px 14px;
  scroll-snap-type: inline proximity;
}

.amz-product-rail__track::-webkit-scrollbar {
  block-size: 8px;
}

.amz-product-rail__track::-webkit-scrollbar-thumb {
  border-radius: 999px;
  background: rgba(var(--v-border-color), 0.35);
}

.amz-product-rail__card {
  scroll-snap-align: start;
}

.amz-product-rail__skeleton {
  padding: 12px;
}
</style>
