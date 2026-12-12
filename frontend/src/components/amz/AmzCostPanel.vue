<script setup lang="ts">
/**
 * 1688 货源成本面板（详情抽屉内）。
 *
 * 只对选品库 / 自选库 / 竞品库的商品开放：这三个库以外的 ASIN 后端会拒绝取数，
 * 面板里只给「去 1688 手动搜」的入口。
 */
import { computed, ref, watch } from 'vue'
import { useToast } from 'vue-toastification'
import {
  confirmAmzCost,
  getAmzCostDetail,
  getAmzCostSummary,
  matchAmzCost,
  rejectAmzCostOffer,
  type AmzCostDetail,
  type AmzCostOffer,
  type AmzCostSummary,
} from '@/api/amz'

const props = defineProps<{
  asin: string
  title?: string | null
  priceUsd?: number | null
}>()

const emit = defineEmits<{ updated: [] }>()
const toast = useToast()

const detail = ref<AmzCostDetail | null>(null)
const summary = ref<AmzCostSummary | null>(null)
const loading = ref(false)
const matching = ref(false)
const saving = ref(false)
const manualPrice = ref<number | null>(null)
const freight = ref<number | null>(null)

const inScope = computed(() => Boolean(detail.value?.in_scope))
const cost = computed(() => detail.value?.cost || null)
const offers = computed<AmzCostOffer[]>(() => detail.value?.offers || [])
const libraryLabel = computed(() => {
  const kind = detail.value?.library
  if (kind === 'selection') return '选品库'
  if (kind === 'watchlist') return '自选库'
  if (kind === 'competitor') return '竞品库'
  return ''
})

const imageSearchUrl = computed(
  () => `https://s.1688.com/youyuan/index.htm?tab=imageSearch`,
)
/**
 * 1688 文本搜索的关键词：ASIN 是亚马逊的商品编码，1688 上没有这个编号，
 * 拿它去搜必然搜不到东西。这里从亚马逊标题剥出可检索的词，取前 10 个。
 */
const searchKeyword = computed(() => {
  const raw = (props.title || '').trim()
  if (!raw) return ''
  const cleaned = raw
    .replace(/[（(][^)）]*[)）]/g, ' ')
    .replace(/["'’“”]/g, ' ')
    .replace(/[,，、;；:：|/\\]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
  return cleaned.split(' ').filter(Boolean).slice(0, 10).join(' ')
})
const keywordUrl = computed(() =>
  searchKeyword.value
    ? `https://s.1688.com/selloffer/offer_search.htm?keywords=${encodeURIComponent(searchKeyword.value)}`
    : '',
)

const grossMargin = computed(() => {
  const price = Number(props.priceUsd || 0)
  const unit = Number(cost.value?.cost_usd || 0)
  if (!price || !unit) return null
  return ((price - unit) / price) * 100
})

async function loadSummary() {
  try {
    summary.value = await getAmzCostSummary()
  } catch (error: any) {
    summary.value = null
    console.warn('[amz-cost] summary 读取失败', error?.response?.status, error?.message)
  }
}

async function load() {
  if (!props.asin) return
  loading.value = true
  await loadSummary()
  try {
    detail.value = await getAmzCostDetail(props.asin)
  } catch (error: any) {
    detail.value = null
    toast.error(error?.response?.data?.detail || '1688 成本读取失败')
  } finally {
    loading.value = false
  }
}

async function runMatch() {
  if (!props.asin) return
  matching.value = true
  try {
    const result = await matchAmzCost(props.asin)
    toast.success(`已取到 ${result.offers} 条 1688 候选货源`)
    await load()
    emit('updated')
  } catch (error: any) {
    toast.error(error?.response?.data?.detail || '1688 取数失败')
  } finally {
    matching.value = false
  }
}

async function useOffer(offer: AmzCostOffer) {
  saving.value = true
  try {
    await confirmAmzCost(props.asin, {
      offer_id: offer.offer_id,
      cost_cny: offer.price_cny ?? undefined,
      freight_cny: freight.value ?? undefined,
    })
    toast.success('成本已确认')
    await load()
    emit('updated')
  } catch (error: any) {
    toast.error(error?.response?.data?.detail || '确认失败')
  } finally {
    saving.value = false
  }
}

async function useManual() {
  if (!manualPrice.value) {
    toast.warning('先填采购单价（元）')
    return
  }
  saving.value = true
  try {
    await confirmAmzCost(props.asin, {
      cost_cny: Number(manualPrice.value),
      freight_cny: freight.value ?? undefined,
    })
    toast.success('成本已确认（手动）')
    await load()
    emit('updated')
  } catch (error: any) {
    toast.error(error?.response?.data?.detail || '确认失败')
  } finally {
    saving.value = false
  }
}

async function ignore(offer: AmzCostOffer) {
  try {
    await rejectAmzCostOffer(props.asin, offer.offer_id)
    detail.value = detail.value
      ? { ...detail.value, offers: detail.value.offers.filter(item => item.offer_id !== offer.offer_id) }
      : detail.value
  } catch (error: any) {
    toast.error(error?.response?.data?.detail || '忽略失败')
  }
}

function yuan(value?: number | null) {
  if (value === null || value === undefined) return '—'
  return `¥${Number(value).toFixed(2)}`
}

function usd(value?: number | null) {
  if (value === null || value === undefined) return '—'
  return `$${Number(value).toFixed(2)}`
}

watch(
  () => props.asin,
  () => {
    manualPrice.value = null
    freight.value = null
    void load()
  },
  { immediate: true },
)
</script>

<template>
  <div class="amz-cost">
    <div class="amz-cost__head">
      <span class="amz-cost__title">
        <VIcon icon="mdi-factory" size="16" />
        1688 货源成本
      </span>
      <VChip v-if="libraryLabel" size="x-small" variant="tonal" color="warning">{{ libraryLabel }}</VChip>
      <VSpacer />
      <VBtn
        v-if="inScope"
        size="x-small"
        variant="tonal"
        color="primary"
        prepend-icon="mdi-image-search"
        :loading="matching"
        @click="runMatch"
      >
        以图搜货
      </VBtn>
    </div>

    <div v-if="summary" class="amz-cost__status">
      <span class="amz-cost__muted">
        今日配额 {{ summary.quota_used }}/{{ summary.quota }}
        · 三库 {{ summary.library_total }} 件 · 已取数 {{ summary.matched }} · 已确认 {{ summary.confirmed }}
      </span>
      <VChip v-if="!summary.has_cookie" size="x-small" variant="tonal" color="warning">未配置 1688 Cookie</VChip>
      <VChip v-if="summary.site_error" size="x-small" variant="tonal" color="error" :title="summary.site_error">
        风控/异常
      </VChip>
    </div>

    <VProgressLinear v-if="loading" indeterminate color="primary" class="mb-2" />

    <div v-if="!inScope" class="amz-cost__hint">
      1688 只采集选品库 / 自选库 / 竞品库的商品。把该 ASIN 加入其中一个库后即可取数。
      <div class="mt-2 d-flex ga-2">
        <VChip size="x-small" variant="tonal" :href="imageSearchUrl" target="_blank" rel="noreferrer">
          打开 1688 图搜
        </VChip>
        <VChip
          v-if="keywordUrl"
          size="x-small"
          variant="tonal"
          :href="keywordUrl"
          target="_blank"
          rel="noreferrer"
        >
          按标题搜 1688
        </VChip>
      </div>
    </div>

    <template v-else>
      <div v-if="cost" class="amz-cost__confirmed">
        <VImg
          v-if="cost.offer_image"
          :src="cost.offer_image"
          class="amz-cost__thumb"
          cover
        />
        <div class="amz-cost__confirmed-main">
          <div class="amz-cost__line">
            <strong>{{ yuan(cost.cost_cny) }}</strong>
            <span class="amz-cost__muted">≈ {{ usd(cost.cost_usd) }}</span>
            <VChip
              size="x-small"
              :color="cost.status === 'confirmed' ? 'success' : 'grey'"
              variant="tonal"
            >
              {{ cost.status === 'confirmed' ? '已确认' : '待确认' }}
            </VChip>
            <VChip v-if="grossMargin !== null" size="x-small" variant="tonal" color="info">
              毛利率 {{ grossMargin.toFixed(1) }}%
            </VChip>
          </div>
          <a
            v-if="cost.offer_url"
            class="amz-cost__link"
            :href="cost.offer_url"
            target="_blank"
            rel="noreferrer"
          >
            {{ cost.offer_title || '打开 1688 货源' }}
          </a>
          <div v-else class="amz-cost__muted">手动填价，无关联货源链接</div>
        </div>
      </div>

      <div v-if="offers.length" class="amz-cost__list">
        <div v-for="offer in offers" :key="offer.offer_id" class="amz-cost__item">
          <VImg v-if="offer.image" :src="offer.image" class="amz-cost__thumb" cover />
          <div class="amz-cost__item-main">
            <a class="amz-cost__item-title" :href="offer.url" target="_blank" rel="noreferrer">
              {{ offer.title || offer.offer_id }}
            </a>
            <div class="amz-cost__item-meta">
              <span class="amz-cost__price">{{ yuan(offer.price_cny) }}</span>
              <span v-if="offer.moq" class="amz-cost__muted">起订 {{ offer.moq }}</span>
              <span v-if="offer.score !== null" class="amz-cost__muted">相似度 {{ offer.score }}</span>
            </div>
          </div>
          <div class="amz-cost__item-actions">
            <VBtn size="x-small" variant="flat" color="primary" :loading="saving" @click="useOffer(offer)">
              用这个价
            </VBtn>
            <VBtn size="x-small" variant="text" @click="ignore(offer)">忽略</VBtn>
          </div>
        </div>
      </div>

      <div v-else-if="!loading" class="amz-cost__hint">
        还没有候选货源。点「以图搜货」让内置浏览器去 1688 抓一轮，或直接手填单价。
      </div>

      <div class="amz-cost__manual">
        <VTextField
          v-model.number="manualPrice"
          type="number"
          density="compact"
          hide-details
          label="采购单价（元）"
          prefix="¥"
          class="amz-cost__field"
        />
        <VTextField
          v-model.number="freight"
          type="number"
          density="compact"
          hide-details
          label="头程运费（元）"
          prefix="¥"
          class="amz-cost__field"
        />
        <VBtn size="small" variant="tonal" color="success" :loading="saving" @click="useManual">
          手填并确认
        </VBtn>
      </div>
    </template>
  </div>
</template>

<style scoped lang="scss">
.amz-cost {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 14px;
  border: 1px solid var(--app-surface-border);
  border-radius: var(--app-surface-radius);
  background: rgba(var(--v-theme-on-surface), 0.03);
}

.amz-cost__head {
  display: flex;
  align-items: center;
  gap: 8px;
}

.amz-cost__title {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: rgb(var(--v-theme-on-surface));
  font-size: 13px;
  font-weight: 700;
}

.amz-cost__status {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.amz-cost__hint {
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 12px;
  line-height: 1.6;
}

.amz-cost__confirmed {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  padding: 10px;
  border-radius: 10px;
  background: rgba(var(--v-theme-success), 0.08);
}

.amz-cost__confirmed-main {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.amz-cost__line {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: 15px;
}

.amz-cost__muted {
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 12px;
}

.amz-cost__link,
.amz-cost__item-title {
  overflow: hidden;
  color: rgb(var(--v-theme-primary));
  font-size: 12px;
  text-decoration: none;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.amz-cost__list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.amz-cost__item {
  display: flex;
  gap: 10px;
  align-items: center;
  padding: 8px;
  border-radius: 10px;
  background: rgba(var(--v-theme-on-surface), 0.04);
}

.amz-cost__item-main {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.amz-cost__item-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
}

.amz-cost__price {
  color: rgb(var(--v-theme-warning));
  font-weight: 700;
}

.amz-cost__item-actions {
  display: flex;
  flex-shrink: 0;
  gap: 4px;
  align-items: center;
}

.amz-cost__thumb {
  flex-shrink: 0;
  width: 46px;
  height: 46px;
  border-radius: 8px;
  background: #fff;
}

.amz-cost__manual {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.amz-cost__field {
  max-width: 150px;
}
</style>
