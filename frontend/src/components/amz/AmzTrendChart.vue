<script setup lang="ts">
/**
 * 单品历史走势，排版对齐卖家精灵 / Keepa：
 *
 * - 主图：价格、券后价、Prime 价、划列价（左轴） + 大类 BSR（右轴，反向、阶梯）
 * - 次图：评分（左轴 1–5） / 评分数（右轴，正向累计），逐点散点 + 悬停读数
 * - x 轴日期 + 卖家改动标记（标题 / 亮点 / 五点）
 *
 * 数据全部来自本地快照，不联网取历史；没有的维度不画、不补零。
 */
import { computed, ref } from 'vue'
import type { AmzRevisionItem, AmzTrendPoint } from '@/api/amz'

const props = defineProps<{
  points: AmzTrendPoint[]
  revisions?: AmzRevisionItem[]
  loading?: boolean
}>()

const emit = defineEmits<{ 'select-revision': [AmzRevisionItem] }>()

type RangeKey = 7 | 30 | 90 | 180 | 365 | 0
type MainKey = 'price' | 'coupon' | 'prime' | 'list' | 'bsr'
type SubKey = 'rating' | 'reviews'

const W = 1000
const H = 230
const H_SUB = 90
const PAD = { top: 10, right: 10, bottom: 14, left: 10 }

const rangeDays = ref<RangeKey>(0)
const visible = ref<Record<MainKey | SubKey, boolean>>({
  price: true,
  coupon: true,
  prime: true,
  list: true,
  bsr: true,
  rating: true,
  reviews: true,
})
const hoverIndex = ref<number | null>(null)

const ranges: Array<{ key: RangeKey; label: string }> = [
  { key: 7, label: '7天' },
  { key: 30, label: '1个月' },
  { key: 90, label: '3个月' },
  { key: 180, label: '6个月' },
  { key: 365, label: '最近一年' },
  { key: 0, label: '全部' },
]

const filtered = computed<AmzTrendPoint[]>(() => {
  const items = props.points || []
  if (!rangeDays.value || !items.length) return items
  const cutoff = Date.now() - rangeDays.value * 86400000
  const kept = items.filter(item => {
    const at = item.captured_at ? Date.parse(item.captured_at) : NaN
    return Number.isNaN(at) ? true : at >= cutoff
  })
  return kept.length >= 2 ? kept : items.slice(-2)
})

const count = computed(() => filtered.value.length)

function num(value: number | null | undefined): number | null {
  if (value === null || value === undefined) return null
  const parsed = Number(value)
  return Number.isFinite(parsed) && parsed > 0 ? parsed : null
}

/* ---------------- 主图数据 ---------------- */

const priceValues = computed(() =>
  filtered.value
    .flatMap(point => [num(point.price), num(point.coupon_price), num(point.prime_price), num(point.list_price)])
    .filter((v): v is number => v !== null),
)

const bsrField = computed<'bsr_root' | 'bsr_sub' | null>(() => {
  if (filtered.value.some(p => num(p.bsr_root) !== null)) return 'bsr_root'
  if (filtered.value.some(p => num(p.bsr_sub) !== null)) return 'bsr_sub'
  return null
})
const bsrLabel = computed(() => (bsrField.value === 'bsr_sub' ? '子类 BSR' : '大类 BSR'))

function bsrValue(point: AmzTrendPoint): number | null {
  return bsrField.value === 'bsr_root' ? num(point.bsr_root) : num(point.bsr_sub)
}

const bsrValues = computed(() =>
  filtered.value.map(p => bsrValue(p)).filter((v): v is number => v !== null),
)

const hasPrice = computed(() => filtered.value.some(p => num(p.price) !== null))
const hasCoupon = computed(() => filtered.value.some(p => num(p.coupon_price) !== null))
const hasPrime = computed(() => filtered.value.some(p => num(p.prime_price) !== null))
const hasList = computed(() => filtered.value.some(p => num(p.list_price) !== null))
const hasBsr = computed(() => bsrValues.value.length > 0)
const hasRating = computed(() => filtered.value.some(p => num(p.rating) !== null))
const hasReviews = computed(() => filtered.value.some(p => num(p.reviews) !== null))

function domainOf(values: number[], padRatio: number, floor = 0) {
  if (!values.length) return null
  const min = Math.min(...values)
  const max = Math.max(...values)
  const mid = (min + max) / 2
  const span = max - min
  if (span / (mid || 1) < 0.1) {
    const half = mid * 0.1
    return { min: Math.max(floor, mid - half), max: mid + half }
  }
  const pad = span * padRatio
  return { min: Math.max(floor, min - pad), max: max + pad }
}

const priceDomain = computed(() => domainOf(priceValues.value, 0.12, 0))
const bsrDomain = computed(() => domainOf(bsrValues.value, 0.15, 1))
const reviewDomain = computed(() =>
  domainOf(
    filtered.value.map(p => num(p.reviews)).filter((v): v is number => v !== null),
    0.12,
    0,
  ),
)

function xOf(index: number): number {
  const usable = W - PAD.left - PAD.right
  if (count.value <= 1) return PAD.left + usable / 2
  return PAD.left + (index / (count.value - 1)) * usable
}

function yLeft(value: number, domain: { min: number; max: number } | null, height = H): number {
  if (!domain) return height - PAD.bottom
  const usable = height - PAD.top - PAD.bottom
  const ratio = (value - domain.min) / (domain.max - domain.min || 1)
  return PAD.top + (1 - ratio) * usable
}

function yRight(value: number, domain: { min: number; max: number } | null, height = H): number {
  if (!domain) return height - PAD.bottom
  const usable = height - PAD.top - PAD.bottom
  const ratio = (value - domain.min) / (domain.max - domain.min || 1)
  return PAD.top + ratio * usable
}

function pathOf(getter: (p: AmzTrendPoint) => number | null, y: (v: number) => number, step = false): string {
  const parts: string[] = []
  let prevY: string | null = null
  let started = false
  filtered.value.forEach((point, index) => {
    const value = getter(point)
    if (value === null) {
      // 没有数据就断开，绝不跨着空缺连成一条“看起来连续”的线
      started = false
      prevY = null
      return
    }
    const x = xOf(index).toFixed(1)
    const yy = y(value).toFixed(1)
    if (!started) {
      parts.push(`M${x},${yy}`)
      started = true
    } else if (step && prevY !== null) {
      parts.push(`L${x},${prevY} L${x},${yy}`)
    } else {
      parts.push(`L${x},${yy}`)
    }
    prevY = yy
  })
  return parts.join(' ')
}

const pricePath = computed(() => pathOf(p => num(p.price), v => yLeft(v, priceDomain.value)))
const couponPath = computed(() => pathOf(p => num(p.coupon_price), v => yLeft(v, priceDomain.value)))
const primePath = computed(() => pathOf(p => num(p.prime_price), v => yLeft(v, priceDomain.value)))
const listPath = computed(() => pathOf(p => num(p.list_price), v => yLeft(v, priceDomain.value)))
const bsrPath = computed(() => pathOf(bsrValue, v => yRight(v, bsrDomain.value), true))

/** 价格族散点：某些维度只在个别天有值，单靠折线会看不见 */
function draftDots(kind: 'coupon' | 'prime' | 'list') {
  const getter =
    kind === 'coupon' ? (p: AmzTrendPoint) => num(p.coupon_price)
    : kind === 'prime' ? (p: AmzTrendPoint) => num(p.prime_price)
    : (p: AmzTrendPoint) => num(p.list_price)
  const dots: Array<{ x: number; y: number }> = []
  filtered.value.forEach((point, index) => {
    const value = getter(point)
    if (value === null) return
    dots.push({ x: xOf(index), y: yLeft(value, priceDomain.value) })
  })
  return dots
}

const priceArea = computed(() => {
  if (!pricePath.value || priceValues.value.length < 2) return ''
  // 价格有断档时面积会跨段闭合，直接不画
  if ((pricePath.value.match(/M/g) || []).length > 1) return ''
  const firstIndex = filtered.value.findIndex(p => num(p.price) !== null)
  let lastIndex = -1
  filtered.value.forEach((p, i) => {
    if (num(p.price) !== null) lastIndex = i
  })
  if (firstIndex < 0 || lastIndex < 0) return ''
  const base = H - PAD.bottom
  return `${pricePath.value} L${xOf(lastIndex).toFixed(1)},${base} L${xOf(firstIndex).toFixed(1)},${base} Z`
})

/* ---------------- 次图：评分 / 评分数 ---------------- */

/** 评分不会低于 1 分，轴固定 1–5，否则 4.2 挤在顶上完全看不出波动 */
const ratingDomain = { min: 1, max: 5 }

const ratingPath = computed(() =>
  pathOf(
    p => (num(p.rating) === null ? null : Math.max(1, Math.min(5, Number(p.rating)))),
    v => yLeft(v, ratingDomain, H_SUB),
  ),
)
/** 评分数是累计计数，正向轴：涨了就往上走 */
const reviewsPath = computed(() => pathOf(p => num(p.reviews), v => yLeft(v, reviewDomain.value, H_SUB)))

/** 次图散点：每个快照一个点，短区间也能看出“哪天涨了多少” */
function subDots(kind: SubKey) {
  const dots: Array<{ x: number; y: number; index: number }> = []
  filtered.value.forEach((point, index) => {
    if (kind === 'rating') {
      const value = num(point.rating)
      if (value === null) return
      dots.push({ x: xOf(index), y: yLeft(Math.max(1, Math.min(5, value)), ratingDomain, H_SUB), index })
      return
    }
    const value = num(point.reviews)
    if (value === null) return
    dots.push({ x: xOf(index), y: yLeft(value, reviewDomain.value, H_SUB), index })
  })
  return dots
}

const ratingDots = computed(() => subDots('rating'))
const reviewDots = computed(() => subDots('reviews'))

/* ---------------- 刻度 ---------------- */

const priceTicks = computed(() => {
  const domain = priceDomain.value
  if (!domain) return []
  const unique = new Set(priceValues.value)
  if (unique.size <= 1) {
    const value = priceValues.value[0]
    return [{ value, y: yLeft(value, domain) }]
  }
  return Array.from({ length: 5 }, (_, i) => {
    const value = domain.min + ((domain.max - domain.min) / 4) * i
    return { value, y: yLeft(value, domain) }
  })
})

const bsrTicks = computed(() => {
  const domain = bsrDomain.value
  if (!domain) return []
  return Array.from({ length: 5 }, (_, i) => {
    const value = domain.min + ((domain.max - domain.min) / 4) * i
    return { value, y: yRight(value, domain) }
  })
})

const ratingTicks = [5, 4, 3, 2, 1].map(value => ({ value, y: yLeft(value, ratingDomain, H_SUB) }))

const reviewsTicks = computed(() => {
  const domain = reviewDomain.value
  if (!domain) return []
  return [0, 1, 2].map(i => {
    const value = domain.min + ((domain.max - domain.min) / 2) * i
    return { value, y: yLeft(value, domain, H_SUB) }
  })
})

const xTicks = computed(() => {
  const total = count.value
  if (!total) return []
  const picks = total <= 3
    ? Array.from({ length: total }, (_, i) => i)
    : [0, Math.round((total - 1) / 3), Math.round(((total - 1) * 2) / 3), total - 1]
  return [...new Set(picks)].map(index => ({
    index,
    x: xOf(index),
    label: (filtered.value[index]?.captured_at || '').slice(5, 10).replace('-', '/'),
  }))
})

/** 卖家改动标记：落到最接近的快照索引上 */
const marks = computed(() => {
  const items = props.revisions || []
  if (!items.length || count.value < 2) return []
  const result: Array<{ x: number; labels: string[]; item: AmzRevisionItem; day: string }> = []
  items.forEach(item => {
    const day = (item.captured_at || '').slice(0, 10)
    let index = filtered.value.findIndex(p => (p.captured_at || '').slice(0, 10) === day)
    if (index < 0) {
      // 改动当天可能没有快照（改完才采），退到最近的一天
      let best = -1
      let bestDiff = Infinity
      filtered.value.forEach((p, i) => {
        const at = Date.parse(p.captured_at || '')
        const target = Date.parse(item.captured_at || '')
        if (Number.isNaN(at) || Number.isNaN(target)) return
        const diff = Math.abs(at - target)
        if (diff < bestDiff) {
          bestDiff = diff
          best = i
        }
      })
      index = best
    }
    if (index < 0) return
    result.push({
      x: xOf(index),
      labels: [...new Set(item.changes.map(change => change.label))],
      item,
      day,
    })
  })
  return result
})

const hoverPoint = computed(() => {
  if (hoverIndex.value === null) return null
  const point = filtered.value[hoverIndex.value]
  if (!point) return null
  return {
    x: xOf(hoverIndex.value),
    at: (point.captured_at || '').replace('T', ' ').slice(0, 16),
    price: num(point.price),
    coupon: num(point.coupon_price),
    couponText: point.coupon_text || '',
    prime: num(point.prime_price),
    list: num(point.list_price),
    bsr: bsrValue(point),
    rating: num(point.rating),
    reviews: num(point.reviews),
  }
})

function onMove(event: MouseEvent) {
  const plot = event.currentTarget as HTMLElement
  const rect = plot.getBoundingClientRect()
  if (!rect.width || count.value < 2) return
  const usable = W - PAD.left - PAD.right
  const ratio = ((event.clientX - rect.left) / rect.width) * W
  const index = Math.round(((ratio - PAD.left) / usable) * (count.value - 1))
  hoverIndex.value = Math.min(count.value - 1, Math.max(0, index))
}

function fmtPrice(value: number | null | undefined) {
  if (value === null || value === undefined) return '—'
  return `$${Number(value).toFixed(2)}`
}

function fmtNum(value: number | null | undefined) {
  if (value === null || value === undefined) return '—'
  return Math.round(Number(value)).toLocaleString('en-US')
}
</script>

<template>
  <div class="amz-trend">
    <div class="amz-trend__toolbar">
      <div class="amz-trend__legend">
        <button
          v-if="hasPrice"
          type="button"
          class="amz-trend__legend-item"
          :class="{ 'amz-trend__legend-item--off': !visible.price }"
          @click="visible.price = !visible.price"
        >
          <span class="amz-trend__swatch amz-trend__swatch--price" />价格
        </button>
        <button
          v-if="hasCoupon"
          type="button"
          class="amz-trend__legend-item"
          :class="{ 'amz-trend__legend-item--off': !visible.coupon }"
          @click="visible.coupon = !visible.coupon"
        >
          <span class="amz-trend__swatch amz-trend__swatch--coupon" />券后价
        </button>
        <button
          v-if="hasPrime"
          type="button"
          class="amz-trend__legend-item"
          :class="{ 'amz-trend__legend-item--off': !visible.prime }"
          @click="visible.prime = !visible.prime"
        >
          <span class="amz-trend__swatch amz-trend__swatch--prime" />Prime 价
        </button>
        <button
          v-if="hasList"
          type="button"
          class="amz-trend__legend-item"
          :class="{ 'amz-trend__legend-item--off': !visible.list }"
          @click="visible.list = !visible.list"
        >
          <span class="amz-trend__swatch amz-trend__swatch--list" />划列价
        </button>
        <button
          v-if="hasBsr"
          type="button"
          class="amz-trend__legend-item"
          :class="{ 'amz-trend__legend-item--off': !visible.bsr }"
          @click="visible.bsr = !visible.bsr"
        >
          <span class="amz-trend__swatch amz-trend__swatch--bsr" />{{ bsrLabel }}
        </button>
        <button
          v-if="hasRating"
          type="button"
          class="amz-trend__legend-item"
          :class="{ 'amz-trend__legend-item--off': !visible.rating }"
          @click="visible.rating = !visible.rating"
        >
          <span class="amz-trend__swatch amz-trend__swatch--rating" />评分
        </button>
        <button
          v-if="hasReviews"
          type="button"
          class="amz-trend__legend-item"
          :class="{ 'amz-trend__legend-item--off': !visible.reviews }"
          @click="visible.reviews = !visible.reviews"
        >
          <span class="amz-trend__swatch amz-trend__swatch--reviews" />评分数
        </button>
      </div>
      <div class="amz-trend__ranges">
        <button
          v-for="item in ranges"
          :key="item.key"
          type="button"
          class="amz-trend__range"
          :class="{ 'amz-trend__range--active': rangeDays === item.key }"
          @click="rangeDays = item.key"
        >
          {{ item.label }}
        </button>
      </div>
    </div>

    <div v-if="!count" class="amz-trend__empty">
      {{ loading ? '加载中…' : '还没有历史快照，采集 2 天以上才有曲线' }}
    </div>

    <template v-else>
      <div class="amz-trend__canvas">
        <div class="amz-trend__axis amz-trend__axis--left" :style="{ height: `${H}px` }">
          <span
            v-for="(tick, index) in priceTicks"
            :key="`pl${index}`"
            :style="{ top: `${(tick.y / H) * 100}%` }"
          >
            {{ fmtPrice(tick.value) }}
          </span>
        </div>

        <div class="amz-trend__plot" :style="{ height: `${H}px` }" @mousemove="onMove" @mouseleave="hoverIndex = null">
          <svg :viewBox="`0 0 ${W} ${H}`" preserveAspectRatio="none" class="amz-trend__svg">
            <defs>
              <linearGradient id="amzTrendArea" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stop-color="rgb(var(--v-theme-primary))" stop-opacity="0.16" />
                <stop offset="100%" stop-color="rgb(var(--v-theme-primary))" stop-opacity="0" />
              </linearGradient>
            </defs>

            <line
              v-for="(tick, index) in priceTicks"
              :key="`g${index}`"
              :x1="PAD.left"
              :y1="tick.y"
              :x2="W - PAD.right"
              :y2="tick.y"
              class="amz-trend__grid"
              vector-effect="non-scaling-stroke"
            />

            <path v-if="visible.price && priceArea" :d="priceArea" fill="url(#amzTrendArea)" />

            <path
              v-if="hasList && visible.list"
              :d="listPath"
              class="amz-trend__line amz-trend__line--list"
              vector-effect="non-scaling-stroke"
            />
            <path
              v-if="hasPrice && visible.price"
              :d="pricePath"
              class="amz-trend__line amz-trend__line--price"
              vector-effect="non-scaling-stroke"
            />
            <path
              v-if="hasCoupon && visible.coupon"
              :d="couponPath"
              class="amz-trend__line amz-trend__line--coupon"
              vector-effect="non-scaling-stroke"
            />
            <path
              v-if="hasPrime && visible.prime"
              :d="primePath"
              class="amz-trend__line amz-trend__line--prime"
              vector-effect="non-scaling-stroke"
            />
            <template v-if="hasList && visible.list">
              <circle
                v-for="(point, index) in draftDots('list')"
                :key="`ld${index}`"
                :cx="point.x"
                :cy="point.y"
                r="2"
                class="amz-trend__dot amz-trend__dot--list"
                vector-effect="non-scaling-stroke"
              />
            </template>
            <template v-if="hasCoupon && visible.coupon">
              <circle
                v-for="(point, index) in draftDots('coupon')"
                :key="`cd${index}`"
                :cx="point.x"
                :cy="point.y"
                r="2.4"
                class="amz-trend__dot amz-trend__dot--coupon"
                vector-effect="non-scaling-stroke"
              />
            </template>
            <template v-if="hasPrime && visible.prime">
              <circle
                v-for="(point, index) in draftDots('prime')"
                :key="`pd${index}`"
                :cx="point.x"
                :cy="point.y"
                r="2.2"
                class="amz-trend__dot amz-trend__dot--prime"
                vector-effect="non-scaling-stroke"
              />
            </template>
            <path
              v-if="hasBsr && visible.bsr"
              :d="bsrPath"
              class="amz-trend__line amz-trend__line--bsr"
              vector-effect="non-scaling-stroke"
            />

            <g
              v-for="(mark, index) in marks"
              :key="`m${index}`"
              class="amz-trend__mark"
              @click="emit('select-revision', mark.item)"
            >
              <line
                :x1="mark.x"
                :y1="PAD.top"
                :x2="mark.x"
                :y2="H - PAD.bottom"
                class="amz-trend__mark-line"
                vector-effect="non-scaling-stroke"
              />
              <circle :cx="mark.x" :cy="PAD.top + 4" r="3.5" class="amz-trend__mark-dot" vector-effect="non-scaling-stroke" />
            </g>

            <line
              v-if="hoverPoint"
              :x1="hoverPoint.x"
              :y1="PAD.top"
              :x2="hoverPoint.x"
              :y2="H - PAD.bottom"
              class="amz-trend__cursor"
              vector-effect="non-scaling-stroke"
            />
          </svg>

          <div
            v-if="hoverPoint"
            class="amz-trend__tooltip"
            :style="{ left: `${(hoverPoint.x / W) * 100}%` }"
          >
            <div class="amz-trend__tooltip-time">{{ hoverPoint.at }}</div>
            <div v-if="hoverPoint.price !== null" class="amz-trend__tooltip-row">
              <span class="amz-trend__swatch amz-trend__swatch--price" />{{ fmtPrice(hoverPoint.price) }}
            </div>
            <div v-if="hoverPoint.coupon !== null" class="amz-trend__tooltip-row">
              <span class="amz-trend__swatch amz-trend__swatch--coupon" />{{ fmtPrice(hoverPoint.coupon) }}
              <span class="amz-trend__tooltip-note">{{ hoverPoint.couponText }}</span>
            </div>
            <div v-if="hoverPoint.prime !== null" class="amz-trend__tooltip-row">
              <span class="amz-trend__swatch amz-trend__swatch--prime" />Prime {{ fmtPrice(hoverPoint.prime) }}
            </div>
            <div v-if="hoverPoint.list !== null" class="amz-trend__tooltip-row">
              <span class="amz-trend__swatch amz-trend__swatch--list" />划列 {{ fmtPrice(hoverPoint.list) }}
            </div>
            <div v-if="hoverPoint.bsr !== null" class="amz-trend__tooltip-row">
              <span class="amz-trend__swatch amz-trend__swatch--bsr" />BSR #{{ fmtNum(hoverPoint.bsr) }}
            </div>
            <div v-if="hoverPoint.rating !== null" class="amz-trend__tooltip-row">
              ★ {{ Number(hoverPoint.rating).toFixed(1) }}
              <span v-if="hoverPoint.reviews !== null">· {{ fmtNum(hoverPoint.reviews) }} 评</span>
            </div>
          </div>
        </div>

        <div v-if="hasBsr" class="amz-trend__axis amz-trend__axis--right" :style="{ height: `${H}px` }">
          <span
            v-for="(tick, index) in bsrTicks"
            :key="`br${index}`"
            :style="{ top: `${(tick.y / H) * 100}%` }"
          >
            #{{ fmtNum(tick.value) }}
          </span>
        </div>
      </div>

      <div v-if="hasRating || hasReviews" class="amz-trend__canvas amz-trend__canvas--sub">
        <div class="amz-trend__axis amz-trend__axis--left" :style="{ height: `${H_SUB}px` }">
          <span
            v-for="tick in ratingTicks"
            :key="`rt${tick.value}`"
            :style="{ top: `${(tick.y / H_SUB) * 100}%` }"
          >
            {{ tick.value }}
          </span>
        </div>
        <div
          class="amz-trend__plot"
          :style="{ height: `${H_SUB}px` }"
          @mousemove="onMove"
          @mouseleave="hoverIndex = null"
        >
          <svg :viewBox="`0 0 ${W} ${H_SUB}`" preserveAspectRatio="none" class="amz-trend__svg">
            <line
              v-for="tick in ratingTicks"
              :key="`rg${tick.value}`"
              :x1="PAD.left"
              :y1="tick.y"
              :x2="W - PAD.right"
              :y2="tick.y"
              class="amz-trend__grid"
              vector-effect="non-scaling-stroke"
            />
            <path
              v-if="hasRating && visible.rating"
              :d="ratingPath"
              class="amz-trend__line amz-trend__line--rating"
              vector-effect="non-scaling-stroke"
            />
            <path
              v-if="hasReviews && visible.reviews"
              :d="reviewsPath"
              class="amz-trend__line amz-trend__line--reviews"
              vector-effect="non-scaling-stroke"
            />
            <template v-if="hasRating && visible.rating">
              <circle
                v-for="dot in ratingDots"
                :key="`rd${dot.index}`"
                :cx="dot.x"
                :cy="dot.y"
                :r="hoverIndex === dot.index ? 3.4 : 2.2"
                class="amz-trend__dot amz-trend__dot--rating"
                vector-effect="non-scaling-stroke"
              />
            </template>
            <template v-if="hasReviews && visible.reviews">
              <circle
                v-for="dot in reviewDots"
                :key="`vd${dot.index}`"
                :cx="dot.x"
                :cy="dot.y"
                :r="hoverIndex === dot.index ? 3.4 : 2.2"
                class="amz-trend__dot amz-trend__dot--reviews"
                vector-effect="non-scaling-stroke"
              />
            </template>
            <line
              v-if="hoverPoint"
              :x1="hoverPoint.x"
              :y1="0"
              :x2="hoverPoint.x"
              :y2="H_SUB"
              class="amz-trend__cursor"
              vector-effect="non-scaling-stroke"
            />
          </svg>
        </div>
        <div v-if="hasReviews" class="amz-trend__axis amz-trend__axis--right" :style="{ height: `${H_SUB}px` }">
          <span
            v-for="(tick, index) in reviewsTicks"
            :key="`rv${index}`"
            :style="{ top: `${(tick.y / H_SUB) * 100}%` }"
          >
            {{ fmtNum(tick.value) }}
          </span>
        </div>
      </div>

      <div class="amz-trend__footer">
        <span
          v-for="tick in xTicks"
          :key="tick.index"
          :style="{ left: `${(tick.x / W) * 100}%` }"
        >
          {{ tick.label }}
        </span>
      </div>

      <div class="amz-trend__note">
        共 {{ count }} 个快照日 · 上：价格族与 BSR（右轴反向）；下：评分 / 评分数
        <span v-if="marks.length" class="amz-trend__note-mark">· 圆点为卖家改动（点击查看前后对比）</span>
      </div>
    </template>
  </div>
</template>

<style scoped lang="scss">
.amz-trend {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.amz-trend__toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  justify-content: space-between;
}

.amz-trend__legend {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  align-items: center;
}

.amz-trend__legend-item {
  display: inline-flex;
  gap: 5px;
  align-items: center;
  padding: 2px 7px;
  border: 0;
  border-radius: 8px;
  background: rgba(var(--v-theme-on-surface), 0.06);
  color: rgb(var(--v-theme-on-surface));
  cursor: pointer;
  font-size: 11px;
}

.amz-trend__legend-item--off {
  opacity: 0.35;
}

.amz-trend__swatch {
  display: inline-block;
  inline-size: 8px;
  block-size: 8px;
  border-radius: 50%;
}

.amz-trend__swatch--price {
  background: rgb(var(--v-theme-primary));
}

.amz-trend__swatch--coupon {
  background: rgb(var(--v-theme-success));
}

.amz-trend__swatch--prime {
  background: rgb(var(--v-theme-info));
}

.amz-trend__swatch--list {
  background: rgba(var(--v-theme-on-surface), 0.4);
}

.amz-trend__swatch--bsr {
  background: rgb(var(--v-theme-warning));
}

.amz-trend__swatch--rating {
  background: #f0a020;
}

.amz-trend__swatch--reviews {
  background: rgb(var(--v-theme-secondary));
}

.amz-trend__ranges {
  display: flex;
  flex-wrap: wrap;
  gap: 2px;
  padding: 2px;
  border-radius: 8px;
  background: rgba(var(--v-theme-on-surface), 0.06);
}

.amz-trend__range {
  padding: 2px 7px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: rgb(var(--v-theme-on-surface-variant));
  cursor: pointer;
  font-size: 11px;
  white-space: nowrap;
}

.amz-trend__range--active {
  background: rgb(var(--v-theme-primary));
  color: #fff;
}

.amz-trend__canvas {
  display: grid;
  grid-template-columns: 46px minmax(0, 1fr) 56px;
  align-items: stretch;
}

.amz-trend__canvas--sub {
  margin-block-start: 6px;
  padding-block-start: 6px;
  border-block-start: 1px dashed rgba(var(--v-theme-on-surface), 0.12);
}

.amz-trend__plot {
  position: relative;
  min-inline-size: 0;
}

.amz-trend__svg {
  display: block;
  inline-size: 100%;
  block-size: 100%;
}

.amz-trend__grid {
  stroke: rgba(var(--v-theme-on-surface), 0.09);
  stroke-dasharray: 3 4;
  stroke-width: 1;
}

.amz-trend__line {
  fill: none;
  stroke-width: 1.7;
  stroke-linejoin: round;
}

.amz-trend__line--price {
  stroke: rgb(var(--v-theme-primary));
}

.amz-trend__line--coupon {
  stroke: rgb(var(--v-theme-success));
  stroke-dasharray: 5 3;
}

.amz-trend__line--prime {
  stroke: rgb(var(--v-theme-info));
  stroke-dasharray: 2 3;
}

.amz-trend__line--list {
  stroke: rgba(var(--v-theme-on-surface), 0.35);
  stroke-dasharray: 3 4;
  stroke-width: 1.2;
}

.amz-trend__line--bsr {
  stroke: rgb(var(--v-theme-warning));
  stroke-dasharray: 4 3;
}

.amz-trend__line--rating {
  stroke: #f0a020;
  stroke-width: 1.6;
}

.amz-trend__line--reviews {
  stroke: rgb(var(--v-theme-secondary));
  stroke-width: 1.4;
}

.amz-trend__dot--coupon {
  fill: rgb(var(--v-theme-success));
}

.amz-trend__dot--prime {
  fill: rgb(var(--v-theme-info));
}

.amz-trend__dot--list {
  fill: rgba(var(--v-theme-on-surface), 0.35);
}

.amz-trend__dot--rating {
  fill: #f0a020;
}

.amz-trend__dot--reviews {
  fill: rgb(var(--v-theme-secondary));
}

.amz-trend__cursor {
  stroke: rgba(var(--v-theme-on-surface), 0.3);
  stroke-width: 1;
}

.amz-trend__mark {
  cursor: pointer;
}

.amz-trend__mark-line {
  stroke: rgba(var(--v-theme-error), 0.3);
  stroke-dasharray: 2 3;
  stroke-width: 1;
}

.amz-trend__mark-dot {
  fill: rgb(var(--v-theme-error));
}

.amz-trend__axis {
  position: relative;
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 10px;
  font-variant-numeric: tabular-nums;
  pointer-events: none;
}

.amz-trend__axis span {
  position: absolute;
  transform: translateY(-50%);
  white-space: nowrap;
}

.amz-trend__axis--left span {
  right: 0;
}

.amz-trend__axis--right span {
  left: 0;
}

.amz-trend__tooltip {
  position: absolute;
  top: 0;
  z-index: 2;
  padding: 6px 8px;
  border-radius: 8px;
  background: rgba(var(--v-theme-surface), 0.97);
  box-shadow: 0 4px 14px rgba(0, 0, 0, 0.18);
  color: rgb(var(--v-theme-on-surface));
  font-size: 11px;
  pointer-events: none;
  transform: translateX(-50%);
  white-space: nowrap;
}

.amz-trend__tooltip-time {
  margin-block-end: 2px;
  color: rgb(var(--v-theme-on-surface-variant));
}

.amz-trend__tooltip-row {
  display: flex;
  gap: 5px;
  align-items: center;
}

.amz-trend__tooltip-note {
  max-inline-size: 150px;
  overflow: hidden;
  color: rgb(var(--v-theme-on-surface-variant));
  text-overflow: ellipsis;
}

.amz-trend__footer {
  position: relative;
  margin-inline: 46px 56px;
  block-size: 14px;
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 10px;
}

.amz-trend__footer span {
  position: absolute;
  transform: translateX(-50%);
  white-space: nowrap;
}

.amz-trend__footer span:first-child {
  transform: none;
}

.amz-trend__footer span:last-child {
  transform: translateX(-100%);
}

.amz-trend__note {
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 11px;
}

.amz-trend__note-mark {
  color: rgb(var(--v-theme-error));
}

.amz-trend__empty {
  display: flex;
  align-items: center;
  justify-content: center;
  block-size: 160px;
  border: 1px dashed var(--app-surface-border);
  border-radius: 10px;
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 12px;
}
</style>
