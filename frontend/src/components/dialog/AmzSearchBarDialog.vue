// @ts-nocheck
<script setup lang="ts">
import { VDialog, VMenu } from 'vuetify/components'
import { useDisplay } from 'vuetify'
import { useRouter } from 'vue-router'
import { useToast } from 'vue-toastification'
import { searchAmzProducts, type AmzSearchItem, type AmzSearchResponse } from '@/api/amz'
import type { NativePanelSource } from '@/native/registry'
import { useAmzSiteStore } from '@/stores'

const props = withDefaults(
  defineProps<{
    modelValue: boolean
    showActivator?: boolean
  }>(),
  { showActivator: false },
)

const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  close: []
}>()

const display = useDisplay()
const toast = useToast()
const router = useRouter()
const siteStore = useAmzSiteStore()
const query = ref('')
const source = ref<'all' | 'local' | 'amazon'>('all')
const loading = ref(false)
const searched = ref(false)
const errorMessage = ref('')
const result = ref<AmzSearchResponse | null>(null)
const nativeInputRef = ref<HTMLInputElement | null>(null)
const textFieldRef = ref<{ focus: () => void } | null>(null)

const dialog = computed({
  get: () => props.modelValue,
  set: value => emit('update:modelValue', value),
})

const searchOverlay = computed(() => (display.mdAndUp.value ? VMenu : VDialog))
const searchOverlayProps = computed(() =>
  display.mdAndUp.value
    ? {
        closeOnContentClick: false,
        location: 'bottom start' as const,
        offset: 8,
        scrollStrategy: 'reposition' as const,
      }
    : { fullscreen: true, maxWidth: '44rem', scrollable: true },
)

const sourceOptions = [
  { value: 'all' as const, label: '全部', icon: 'mdi-magnify' },
  { value: 'amazon' as const, label: '亚马逊美国站', icon: 'mdi-amazon' },
  { value: 'local' as const, label: '本地采集库', icon: 'mdi-database-search-outline' },
]

const shortcutLabel = computed(() =>
  /Mac|iPhone|iPad/i.test(navigator.platform) ? '⌘K' : 'Ctrl K',
)

const groups = computed(() => {
  if (!result.value) return []
  return [
    {
      key: 'local',
      title: '本地采集库',
      subtitle: '已采集到本地的商品，不需要登录 Amazon 即可搜索',
      ...result.value.local,
    },
    {
      key: 'amazon',
      title: '亚马逊美国站',
      subtitle: '通过站点 Cookie 实时搜索 Amazon US',
      ...result.value.amazon,
    },
  ].filter(group => source.value === 'all' || source.value === group.key)
    .filter(group => !group.skipped)
})

const hasResults = computed(() => groups.value.some(group => group.items.length > 0))

function imageSrc(url: string) {
  if (!url) return ''
  const base = (import.meta.env.VITE_API_BASE_URL || '/api/v1/').replace(/\/$/, '')
  return `${base}/amz/image?url=${encodeURIComponent(url)}`
}

function priceText(price: number | null) {
  return typeof price === 'number' && price > 0 ? `$${price.toFixed(2)}` : '价格待更新'
}

function ratingText(item: AmzSearchItem) {
  return item.rating ? item.rating.toFixed(1) : '—'
}

function reviewText(item: AmzSearchItem) {
  const reviews = item.reviews || 0
  if (reviews >= 1000000) return `${(reviews / 1000000).toFixed(1).replace('.0', '')}M`
  if (reviews >= 1000) return `${(reviews / 1000).toFixed(1).replace('.0', '')}K`
  return String(reviews)
}

function focusSearchInput() {
  nextTick(() => {
    if (display.mdAndUp.value) nativeInputRef.value?.focus()
    else textFieldRef.value?.focus()
  })
}

async function runSearch(overrideSource?: 'all' | 'local' | 'amazon') {
  const keyword = query.value.trim()
  if (!keyword) {
    focusSearchInput()
    return
  }
  if (overrideSource) source.value = overrideSource
  loading.value = true
  errorMessage.value = ''
  searched.value = true
  try {
    result.value = await searchAmzProducts(keyword, source.value, siteStore.siteId || undefined)
    if (result.value.amazon.error && result.value.local.total === 0) {
      errorMessage.value = result.value.amazon.error
    }
  } catch (error: any) {
    result.value = null
    errorMessage.value = error?.response?.data?.detail || error?.message || '搜索失败'
  } finally {
    loading.value = false
  }
}

async function copyAsin(asin: string) {
  try {
    await navigator.clipboard.writeText(asin)
    toast.success(`已复制 ASIN：${asin}`)
  } catch {
    toast.error('复制失败，请手动选择 ASIN')
  }
}

function openProduct(item: AmzSearchItem) {
  // 本地采集到的商品走站内详情页，和推荐/探索/三库保持同一套详情；
  // 只有本地库没有的亚马逊远程结果才开外链（站内没有它的详情数据）。
  if (item.source === 'local' && item.asin) {
    router.push({ path: '/amz/product', query: { asin: item.asin, site_id: String(siteStore.siteId || 1) } })
    emit('update:modelValue', false)
    return
  }
  if (!item.url) return
  window.open(item.url, '_blank', 'noopener,noreferrer')
}

function nativePanel(): NativePanelSource {
  return {
    id: 'amz-product-search',
    title: '商品搜索',
    sections: [
      {
        id: 'amz-search-sources',
        title: '搜索来源',
        items: [
          {
            id: 'amz-search-local',
            title: '搜索本地采集库',
            subtitle: query.value.trim() || '输入标题或 ASIN',
            icon: 'mdi-database-search-outline',
            primary: true,
            enabled: Boolean(query.value.trim()),
            invoke: () => runSearch('local'),
          },
          {
            id: 'amz-search-amazon',
            title: '搜索亚马逊美国站',
            subtitle: query.value.trim() || '输入标题或 ASIN',
            icon: 'mdi-amazon',
            primary: true,
            enabled: Boolean(query.value.trim()),
            invoke: () => runSearch('amazon'),
          },
        ],
      },
    ],
  }
}

function nativeSearchPage(): NativePanelSource {
  return nativePanel()
}

defineExpose({ focusSearchInput, nativePanel, nativeSearchPage })
</script>

<template>
  <component :is="searchOverlay" v-model="dialog" v-bind="searchOverlayProps">
    <template v-if="showActivator" #activator="{ props: activatorProps }">
      <IconBtn
        v-if="!display.mdAndUp.value"
        v-bind="activatorProps"
        class="search-icon-trigger"
        aria-label="搜索商品标题或 ASIN"
      >
        <VIcon icon="mdi-magnify" />
      </IconBtn>
      <div v-else v-bind="activatorProps" class="search-desktop-activator">
        <div class="search-input-wrapper">
          <VIcon icon="mdi-magnify" size="22" class="search-input-icon" />
          <input
            ref="nativeInputRef"
            id="global-amz-search"
            v-model="query"
            type="text"
            class="search-native-input"
            aria-label="搜索商品标题或 ASIN"
            placeholder="搜索商品标题 / ASIN"
            @keydown.enter="runSearch()"
            @keydown.escape.stop="dialog = false"
          />
          <kbd class="search-shortcut-badge">{{ shortcutLabel }}</kbd>
        </div>
      </div>
    </template>

    <VCard class="amz-search-dialog" :class="{ 'amz-search-dialog--dropdown': display.mdAndUp.value }">
      <div class="amz-search-head">
        <div class="amz-search-title">
          <VIcon icon="mdi-package-variant-closed" size="24" />
          <div>
            <div class="text-h6 font-weight-bold">商品搜索</div>
            <div class="text-caption text-medium-emphasis">按标题或 ASIN，搜索 Amazon 美国站与本地采集库</div>
          </div>
        </div>
        <IconBtn v-if="!display.mdAndUp.value" @click="dialog = false">
          <VIcon icon="mdi-close" />
        </IconBtn>
      </div>

      <div class="amz-search-controls">
        <VTextField
          ref="textFieldRef"
          v-model="query"
          autofocus
          dense
          hide-details
          variant="outlined"
          prepend-inner-icon="mdi-magnify"
          placeholder="输入商品标题或 ASIN，例如 B089QZNWHT"
          @keydown.enter="runSearch()"
        >
          <template #append-inner>
            <VBtn size="small" color="primary" :loading="loading" @click="runSearch()">搜索</VBtn>
          </template>
        </VTextField>
        <div class="amz-source-row">
          <VBtn
            v-for="option in sourceOptions"
            :key="option.value"
            size="small"
            :variant="source === option.value ? 'flat' : 'tonal'"
            :color="source === option.value ? 'primary' : 'default'"
            :prepend-icon="option.icon"
            @click="source = option.value"
          >
            {{ option.label }}
          </VBtn>
        </div>
      </div>

      <VDivider />

      <VProgressLinear v-if="loading" indeterminate color="primary" height="3" />

      <div class="amz-search-results">
        <VAlert v-if="errorMessage" type="warning" variant="tonal" density="compact" class="mb-3">
          {{ errorMessage }}
        </VAlert>

        <div v-if="!searched" class="amz-search-placeholder">
          <VIcon icon="mdi-magnify" size="40" />
          <span>输入标题或 ASIN 后回车，也可以直接点击来源按钮搜索。</span>
        </div>

        <div v-else-if="!loading && !hasResults" class="amz-search-placeholder">
          <VIcon icon="mdi-package-variant-closed" size="40" />
          <span>没有找到商品。可以换关键词，或先到采集页补充本地商品。</span>
        </div>

        <section v-for="group in groups" v-else :key="group.key" class="amz-result-group">
          <div class="amz-result-group__head">
            <div>
              <div class="font-weight-bold">{{ group.title }}</div>
              <div class="text-caption text-medium-emphasis">{{ group.subtitle }}</div>
            </div>
            <VChip size="small" variant="tonal" :color="group.key === 'local' ? 'success' : 'warning'">
              {{ group.total }} 件
            </VChip>
          </div>
          <VAlert v-if="group.error" type="warning" variant="tonal" density="compact" class="mb-2">
            {{ group.error }}
          </VAlert>
          <VList v-if="group.items.length" class="amz-result-list">
            <VListItem
              v-for="item in group.items"
              :key="`${group.key}-${item.asin}`"
              class="amz-result-item"
              @click="openProduct(item)"
            >
              <template #prepend>
                <div class="amz-result-image">
                  <VImg v-if="item.image_url" :src="imageSrc(item.image_url)" contain>
                    <template #error>
                      <VIcon icon="mdi-package-variant-closed" />
                    </template>
                  </VImg>
                  <VIcon v-else icon="mdi-package-variant-closed" />
                </div>
              </template>
              <VListItemTitle class="amz-result-title">{{ item.title }}</VListItemTitle>
              <VListItemSubtitle class="amz-result-meta">
                <button class="amz-asin" @click.stop="copyAsin(item.asin)">
                  {{ item.asin }}
                  <VIcon icon="mdi-content-copy" size="13" />
                </button>
                <span class="amz-stars">★ {{ ratingText(item) }}</span>
                <span>({{ reviewText(item) }})</span>
                <span class="amz-price">{{ priceText(item.price) }}</span>
                <span v-if="item.category" class="amz-category">{{ item.category }}</span>
              </VListItemSubtitle>
              <template #append>
                <VIcon icon="mdi-open-in-new" size="18" />
              </template>
            </VListItem>
          </VList>
        </section>
      </div>
    </VCard>
  </component>
</template>

<style scoped lang="scss">
.amz-search-dialog {
  inline-size: min(780px, calc(100vw - 28px));
  overflow: hidden;
}

.amz-search-dialog--dropdown {
  max-block-size: min(72vh, 720px);
}

.amz-search-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 18px 20px 10px;
}

.amz-search-title {
  display: flex;
  align-items: center;
  gap: 10px;
}

.amz-search-controls {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 6px 20px 14px;
}

.amz-source-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.amz-search-results {
  max-block-size: min(56vh, 560px);
  padding: 14px 20px 18px;
  overflow-y: auto;
}

.amz-search-placeholder {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  padding: 40px 12px;
  color: rgb(var(--v-theme-on-surface-variant));
  text-align: center;
}

.amz-result-group {
  margin-block-end: 18px;
}

.amz-result-group__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-block-end: 8px;
}

.amz-result-list {
  background: transparent;
}

.amz-result-item {
  padding-inline: 0;
  border-radius: 10px;
  cursor: pointer;
}

.amz-result-item:hover {
  background: rgba(var(--v-theme-primary), 0.06);
}

.amz-result-image {
  display: flex;
  align-items: center;
  justify-content: center;
  inline-size: 58px;
  block-size: 58px;
  margin-inline-end: 12px;
  overflow: hidden;
  background: #fff;
  border-radius: 8px;
}

.amz-result-image :deep(.v-img) {
  inline-size: 100%;
  block-size: 100%;
  mix-blend-mode: multiply;
}

.amz-result-title {
  display: -webkit-box;
  overflow: hidden;
  font-size: 13px;
  font-weight: 600;
  line-height: 1.35;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.amz-result-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  margin-block-start: 5px;
  font-size: 11.5px;
}

.amz-asin {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 1px 5px;
  color: rgb(var(--v-theme-primary));
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  background: rgba(var(--v-theme-primary), 0.08);
  border: 0;
  border-radius: 4px;
  cursor: copy;
}

.amz-stars {
  color: rgb(var(--v-theme-warning));
  font-weight: 700;
}

.amz-price {
  color: rgb(var(--v-theme-primary));
  font-weight: 800;
}

.amz-category {
  max-inline-size: 160px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
