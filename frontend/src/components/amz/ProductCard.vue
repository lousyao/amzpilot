<script setup lang="ts">
import { computed, ref } from 'vue'
import { useToast } from 'vue-toastification'
import type { AmzProduct } from '@/api/amz'

const props = defineProps<{
  product: AmzProduct
}>()

const emit = defineEmits<{ select: [AmzProduct] }>()

const toast = useToast()
const imageError = ref(false)
const apiBase = (import.meta.env.VITE_API_BASE_URL || '/api/v1/').replace(/\/$/, '')

const imageSrc = computed(() => `${apiBase}/amz/image?url=${encodeURIComponent(props.product.image_url)}`)

const priceText = computed(() => {
  const price = props.product.price
  return typeof price === 'number' && price > 0 ? `$${price.toFixed(2)}` : '价格待更新'
})

const ratingValue = computed(() => Number(props.product.rating || 0))

const reviewText = computed(() => {
  const reviews = props.product.reviews || 0
  if (reviews >= 1000000) return `${(reviews / 1000000).toFixed(1).replace('.0', '')}M`
  if (reviews >= 1000) return `${(reviews / 1000).toFixed(1).replace('.0', '')}K`
  return `${reviews}`
})

const starIcons = computed(() =>
  Array.from({ length: 5 }, (_, index) => {
    if (ratingValue.value >= index + 1) return 'mdi-star'
    if (ratingValue.value >= index + 0.5) return 'mdi-star-half-full'
    return 'mdi-star-outline'
  }),
)

const ratingText = computed(() => (ratingValue.value ? ratingValue.value.toFixed(1) : '—'))

function openProduct() {
  emit('select', props.product)
}

async function copyAsin() {
  try {
    await navigator.clipboard.writeText(props.product.asin)
    toast.success(`已复制 ASIN：${props.product.asin}`)
  } catch {
    toast.error('复制失败，请手动选择 ASIN')
  }
}
</script>

<template>
  <VCard class="amz-product-card" hover @click="openProduct">
    <div class="amz-product-card__media">
      <VImg
        v-if="!imageError"
        :src="imageSrc"
        :alt="product.title"
        class="amz-product-card__image"
        contain
        @error="imageError = true"
      />
      <div v-else class="amz-product-card__image amz-product-card__image-fallback">
        <VIcon icon="mdi-package-variant-closed" size="42" />
      </div>
      <VChip
        class="amz-product-card__asin"
        size="x-small"
        variant="flat"
        color="surface"
        prepend-icon="mdi-content-copy"
        @click.stop="copyAsin"
      >
        {{ product.asin }}
        <VTooltip activator="parent" location="top">点击复制 ASIN</VTooltip>
      </VChip>
    </div>

    <VCardText class="amz-product-card__body">
      <div class="amz-product-card__title">{{ product.title }}</div>

      <div class="amz-product-card__rating">
        <span class="amz-product-card__stars">
          <VIcon v-for="(icon, index) in starIcons" :key="index" :icon="icon" size="14" />
        </span>
        <span class="amz-product-card__rating-value">{{ ratingText }}</span>
        <span class="amz-product-card__reviews">({{ reviewText }})</span>
      </div>

      <div class="amz-product-card__footer">
        <span class="amz-product-card__price">{{ priceText }}</span>
        <span class="amz-product-card__category">{{ product.category }}</span>
      </div>
    </VCardText>
  </VCard>
</template>

<style scoped lang="scss">
.amz-product-card {
  overflow: hidden;
  cursor: pointer;
  transition:
    transform 0.2s ease,
    box-shadow 0.2s ease;
}

.amz-product-card:hover {
  transform: translateY(-2px);
}

.amz-product-card__media {
  position: relative;
  padding: 10px;
  background: #fff;
}

.amz-product-card__image {
  aspect-ratio: 1 / 1;
  border-radius: 8px;
  mix-blend-mode: multiply;
}

.amz-product-card__image-fallback {
  display: flex;
  align-items: center;
  justify-content: center;
  color: rgb(var(--v-theme-on-surface-variant));
  background: rgb(var(--v-theme-surface-variant));
  mix-blend-mode: normal;
}

.amz-product-card__asin {
  position: absolute;
  inset-block-end: 8px;
  inset-inline-start: 8px;
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 11px;
  letter-spacing: 0.02em;
  opacity: 0.86;
}

.amz-product-card__body {
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding-block: 10px !important;
}

.amz-product-card__title {
  display: -webkit-box;
  min-block-size: 2.7em;
  overflow: hidden;
  color: rgb(var(--v-theme-on-surface));
  font-size: 13px;
  font-weight: 600;
  line-height: 1.35;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.amz-product-card__rating {
  display: flex;
  align-items: center;
  flex-wrap: nowrap;
  gap: 4px;
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 11.5px;
  white-space: nowrap;
}

.amz-product-card__stars {
  display: inline-flex;
  flex: none;
  gap: 0;
  color: rgb(var(--v-theme-warning));
}

.amz-product-card__rating-value {
  color: rgb(var(--v-theme-on-surface));
  font-weight: 700;
}

.amz-product-card__reviews {
  margin-inline-start: 2px;
}

.amz-product-card__footer {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  margin-block-start: auto;
}

.amz-product-card__price {
  color: rgb(var(--v-theme-primary));
  font-size: 16px;
  font-weight: 800;
}

.amz-product-card__category {
  max-inline-size: 55%;
  overflow: hidden;
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
