<script lang="ts" setup>
import type { AmzCalendarDay, AmzCalendarItem, AmzCalendarResponse, AmzLibraryKind } from '@/api/amz'
import { getAmzLibraryCalendar } from '@/api/amz'
import { useAmzSiteStore } from '@/stores'

/**
 * 商品日历。
 *
 * MP 原版日历的逻辑是：电影取「上映日期」、电视剧取「每集播出日期」，把订阅
 * 投影成按天聚合的事件。AmzPilot 没有上映日期这种天然时间点，最接近的等价
 * 事件是「这件商品哪一天进了选品库 / 自选库 / 竞品库」，所以这里按
 * `amz_library_items.created_at` 投影成每天的商品事件。
 */

const KIND_META: Record<AmzLibraryKind, { label: string; color: string; icon: string }> = {
  selection: { label: '选品库', color: 'rgb(var(--v-theme-primary))', icon: 'mdi-star-outline' },
  watchlist: { label: '自选库', color: 'rgb(var(--v-theme-info))', icon: 'mdi-bookmark-outline' },
  competitor: { label: '竞品库', color: 'rgb(var(--v-theme-warning))', icon: 'mdi-target' },
  pending: { label: '待确认', color: 'rgb(var(--v-theme-on-surface-variant))', icon: 'mdi-clipboard-check-outline' },
}

const WEEKDAY_LABELS = ['一', '二', '三', '四', '五', '六', '日']

const siteStore = useAmzSiteStore()

const loading = ref(false)
const kinds = ref<AmzLibraryKind[]>(['selection', 'watchlist', 'competitor'])
const cursor = ref(startOfMonth(new Date()))
const data = ref<AmzCalendarResponse | null>(null)
const selectedDay = ref<AmzCalendarDay | null>(null)
const dayDialog = ref(false)
const loadError = ref('')

function startOfMonth(date: Date) {
  return new Date(date.getFullYear(), date.getMonth(), 1)
}

function addMonths(date: Date, offset: number) {
  return new Date(date.getFullYear(), date.getMonth() + offset, 1)
}

function pad(value: number) {
  return String(value).padStart(2, '0')
}

function toKey(date: Date) {
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
}

/** 日历固定 6 行 42 格：从当月 1 号所在周的周一开始。 */
const gridStart = computed(() => {
  const first = startOfMonth(cursor.value)
  const weekday = (first.getDay() + 6) % 7 // 周一 = 0
  return new Date(first.getFullYear(), first.getMonth(), 1 - weekday)
})

const gridDays = computed(() => {
  const start = gridStart.value
  return Array.from({ length: 42 }, (_, index) => {
    const date = new Date(start.getFullYear(), start.getMonth(), start.getDate() + index)
    return { date, key: toKey(date), inMonth: date.getMonth() === cursor.value.getMonth() }
  })
})

const dayMap = computed(() => {
  const map = new Map<string, AmzCalendarDay>()
  for (const day of data.value?.days || []) map.set(day.date, day)
  return map
})

const monthLabel = computed(() => `${cursor.value.getFullYear()} 年 ${cursor.value.getMonth() + 1} 月`)

const totals = computed(() => data.value?.totals || {})
const totalCount = computed(() => data.value?.total || 0)
const activeDayCount = computed(() => (data.value?.days || []).length)

/** 当月每天最多直接显示 2 条，其余折叠成 +N。 */
function dayItems(day: AmzCalendarDay | undefined, limit = 2): AmzCalendarItem[] {
  return (day?.items || []).slice(0, limit)
}

function dayMore(day: AmzCalendarDay | undefined, limit = 2): number {
  return Math.max(0, (day?.items || []).length - limit)
}

function kindCount(day: AmzCalendarDay, kind: AmzLibraryKind): number {
  return day.counts?.[kind] || 0
}

function openDay(key: string) {
  const day = dayMap.value.get(key)
  if (!day) return
  selectedDay.value = day
  dayDialog.value = true
}

function money(value: number | null | undefined) {
  return value === null || value === undefined ? '—' : `$${Number(value).toFixed(2)}`
}

function stars(value: number | null | undefined) {
  return value === null || value === undefined ? '暂无评分' : `★ ${Number(value).toFixed(1)}`
}

function reviewText(value: number | null | undefined) {
  return value === null || value === undefined ? '评论未知' : `${value} 条评论`
}

/** 拉取当前 6 周窗口的数据，窗口左闭右开，与后端一致。 */
async function load() {
  loading.value = true
  loadError.value = ''
  const start = gridStart.value
  const end = new Date(start.getFullYear(), start.getMonth(), start.getDate() + 42)
  try {
    data.value = await getAmzLibraryCalendar(toKey(start), toKey(end), kinds.value, siteStore.siteId || undefined)
  } catch (error: any) {
    loadError.value = error?.response?.data?.detail || '商品日历加载失败'
    data.value = null
  } finally {
    loading.value = false
  }
}

function toggleKind(kind: AmzLibraryKind) {
  const index = kinds.value.indexOf(kind)
  if (index >= 0) {
    if (kinds.value.length === 1) return
    kinds.value.splice(index, 1)
  } else {
    kinds.value.push(kind)
  }
  void load()
}

function moveMonth(offset: number) {
  cursor.value = addMonths(cursor.value, offset)
  void load()
}

function goToday() {
  cursor.value = startOfMonth(new Date())
  void load()
}

function isToday(key: string) {
  return key === toKey(new Date())
}

onMounted(load)
// 切换国家后日历按该国的商品库重新投影
watch(() => siteStore.siteId, () => load())
</script>

<template>
  <div class="amz-calendar">
    <div class="amz-page-head">
      <div class="amz-page-head__title">
        <VIcon icon="mdi-calendar-month-outline" size="22" class="text-medium-emphasis" />
        <h1 class="text-h5 font-weight-bold ma-0">商品日历</h1>
      </div>
      <div class="amz-page-head__stats">
        <div class="amz-page-head__stat">
          <span class="amz-page-head__stat-value">{{ totalCount }}</span>
          <span class="amz-page-head__stat-label">本窗口新增</span>
        </div>
        <div class="amz-page-head__stat">
          <span class="amz-page-head__stat-value">{{ activeDayCount }}</span>
          <span class="amz-page-head__stat-label">有新增的天数</span>
        </div>
      </div>
    </div>

    <VCard variant="flat" class="amz-calendar__panel">
      <div class="amz-calendar__toolbar">
        <div class="amz-calendar__nav">
          <VBtn icon="mdi-chevron-left" variant="text" size="small" @click="moveMonth(-1)" />
          <span class="amz-calendar__month">{{ monthLabel }}</span>
          <VBtn icon="mdi-chevron-right" variant="text" size="small" @click="moveMonth(1)" />
          <VBtn variant="tonal" size="small" class="ms-2" @click="goToday">回到本月</VBtn>
        </div>
        <div class="amz-calendar__filters">
          <button
            v-for="(meta, kind) in KIND_META"
            v-show="kind !== 'pending'"
            :key="kind"
            type="button"
            class="amz-calendar__filter"
            :class="{ 'amz-calendar__filter--off': !kinds.includes(kind as AmzLibraryKind) }"
            @click="toggleKind(kind as AmzLibraryKind)"
          >
            <span class="amz-calendar__dot" :style="{ background: meta.color }" />
            {{ meta.label }}
            <span class="amz-calendar__filter-count">{{ totals[kind as AmzLibraryKind] || 0 }}</span>
          </button>
          <VBtn icon="mdi-refresh" variant="text" size="small" :loading="loading" @click="load" />
        </div>
      </div>

      <div class="amz-calendar__weekdays">
        <span v-for="label in WEEKDAY_LABELS" :key="label">周{{ label }}</span>
      </div>

      <div v-if="loadError" class="amz-calendar__error">{{ loadError }}</div>

      <div class="amz-calendar__grid" :class="{ 'amz-calendar__grid--loading': loading }">
        <div
          v-for="cell in gridDays"
          :key="cell.key"
          class="amz-calendar__cell"
          :class="{
            'amz-calendar__cell--muted': !cell.inMonth,
            'amz-calendar__cell--today': isToday(cell.key),
            'amz-calendar__cell--filled': (dayMap.get(cell.key)?.count || 0) > 0,
          }"
          @click="openDay(cell.key)"
        >
          <div class="amz-calendar__cell-head">
            <span class="amz-calendar__cell-day">{{ cell.date.getDate() }}</span>
            <span v-if="(dayMap.get(cell.key)?.count || 0) > 0" class="amz-calendar__cell-badge">
              {{ dayMap.get(cell.key)?.count }}
            </span>
          </div>
          <div class="amz-calendar__cell-body">
            <div
              v-for="item in dayItems(dayMap.get(cell.key))"
              :key="item.asin"
              class="amz-calendar__event"
            >
              <span class="amz-calendar__dot" :style="{ background: KIND_META[item.library_kind]?.color }" />
              <span class="amz-calendar__event-text">{{ item.title || item.asin }}</span>
            </div>
            <span v-if="dayMore(dayMap.get(cell.key)) > 0" class="amz-calendar__more">
              +{{ dayMore(dayMap.get(cell.key)) }} 件
            </span>
          </div>
        </div>
      </div>

      <div v-if="!loading && totalCount === 0" class="amz-calendar__empty">
        <VIcon icon="mdi-calendar-blank-outline" size="28" />
        <p>这个月还没有商品加入记录。往选品库、自选库添加商品后会在这里按天出现。</p>
      </div>
    </VCard>

    <VDialog v-model="dayDialog" max-width="52rem" scrollable>
      <VCard>
        <VCardItem>
          <VCardTitle>{{ selectedDay?.date }} · {{ selectedDay?.count }} 件</VCardTitle>
          <VCardSubtitle>
            <template v-for="(meta, kind) in KIND_META" :key="kind">
              <span v-if="selectedDay && kindCount(selectedDay, kind as AmzLibraryKind) > 0" class="me-3">
                {{ meta.label }} {{ kindCount(selectedDay, kind as AmzLibraryKind) }}
              </span>
            </template>
          </VCardSubtitle>
        </VCardItem>
        <VDivider />
        <VCardText>
          <div v-for="item in selectedDay?.items || []" :key="item.asin" class="amz-calendar__row">
            <img v-if="item.image_url" :src="item.image_url" :alt="item.title" class="amz-calendar__row-img" />
            <div class="amz-calendar__row-main">
              <a :href="`https://www.amazon.com/dp/${item.asin}`" target="_blank" rel="noreferrer" class="amz-calendar__row-title">
                {{ item.title }}
              </a>
              <div class="amz-calendar__row-meta">
                <span class="amz-calendar__tag" :style="{ color: KIND_META[item.library_kind]?.color }">
                  {{ item.library_label }}
                </span>
                <span>{{ item.asin }}</span>
                <span>{{ money(item.price) }}</span>
                <span>{{ stars(item.rating) }}</span>
                <span>{{ reviewText(item.reviews) }}</span>
              </div>
            </div>
          </div>
        </VCardText>
      </VCard>
    </VDialog>
  </div>
</template>

<style scoped>
.amz-calendar {
  display: flex;
  flex-direction: column;
  gap: 18px;
  padding: 4px 2px 24px;
}

.amz-page-head {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  align-items: center;
  justify-content: space-between;
}

.amz-page-head__title {
  display: flex;
  gap: 8px;
  align-items: center;
}

.amz-page-head__stats {
  display: flex;
  gap: 22px;
}

.amz-page-head__stat {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
}

.amz-page-head__stat-value {
  font-size: 1.5rem;
  font-weight: 700;
  line-height: 1.1;
  color: rgb(var(--v-theme-on-surface));
}

.amz-page-head__stat-label {
  font-size: 0.72rem;
  color: rgb(var(--v-theme-on-surface-variant));
}

.amz-calendar__panel {
  padding: 18px 20px 22px;
  border: var(--app-surface-border);
  border-radius: var(--app-surface-radius, 18px);
}

.amz-calendar__toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
}

.amz-calendar__nav {
  display: flex;
  gap: 4px;
  align-items: center;
}

.amz-calendar__month {
  min-inline-size: 7.5rem;
  font-size: 1.05rem;
  font-weight: 700;
  text-align: center;
}

.amz-calendar__filters {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.amz-calendar__filter {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  padding: 5px 12px;
  font-size: 0.8rem;
  color: rgb(var(--v-theme-on-surface));
  cursor: pointer;
  background: rgba(var(--v-theme-on-surface), 0.06);
  border: 1px solid transparent;
  border-radius: 999px;
  transition: opacity 0.15s ease, border-color 0.15s ease;
}

.amz-calendar__filter--off {
  opacity: 0.42;
}

.amz-calendar__filter-count {
  padding: 0 6px;
  font-size: 0.72rem;
  background: rgba(var(--v-theme-on-surface), 0.12);
  border-radius: 999px;
}

.amz-calendar__dot {
  display: inline-block;
  inline-size: 8px;
  block-size: 8px;
  border-radius: 50%;
}

.amz-calendar__weekdays {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  gap: 6px;
  padding: 14px 0 6px;
  font-size: 0.74rem;
  color: rgb(var(--v-theme-on-surface-variant));
  text-align: center;
}

.amz-calendar__grid {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  gap: 6px;
}

.amz-calendar__grid--loading {
  opacity: 0.55;
}

.amz-calendar__cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-block-size: 92px;
  padding: 6px 7px;
  cursor: pointer;
  background: rgba(var(--v-theme-on-surface), 0.03);
  border: var(--app-surface-border);
  border-radius: 10px;
  transition: border-color 0.15s ease, background 0.15s ease;
}

.amz-calendar__cell:hover {
  background: rgba(var(--v-theme-primary), 0.08);
  border-color: rgba(var(--v-theme-primary), 0.45);
}

.amz-calendar__cell--muted {
  color: rgba(var(--v-theme-on-surface), 0.4);
  background: transparent;
}

.amz-calendar__cell--filled {
  background: rgba(var(--v-theme-primary), 0.06);
}

.amz-calendar__cell--today {
  border-color: rgba(var(--v-theme-primary), 0.75);
  box-shadow: inset 0 0 0 1px rgba(var(--v-theme-primary), 0.28);
}

.amz-calendar__cell-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.amz-calendar__cell-day {
  font-size: 0.8rem;
  font-weight: 600;
}

.amz-calendar__cell-badge {
  padding: 1px 6px;
  font-size: 0.68rem;
  font-weight: 700;
  color: rgb(var(--v-theme-on-primary));
  background: rgb(var(--v-theme-primary));
  border-radius: 999px;
}

.amz-calendar__cell-body {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-inline-size: 0;
}

.amz-calendar__event {
  display: flex;
  gap: 4px;
  align-items: center;
  min-inline-size: 0;
  padding: 2px 4px;
  background: rgba(var(--v-theme-surface), 0.78);
  border-radius: 6px;
}

.amz-calendar__event-text {
  overflow: hidden;
  font-size: 0.68rem;
  line-height: 1.35;
  color: rgb(var(--v-theme-on-surface));
  text-overflow: ellipsis;
  white-space: nowrap;
}

.amz-calendar__more {
  font-size: 0.68rem;
  color: rgb(var(--v-theme-primary));
}

.amz-calendar__error {
  margin-block: 10px;
  font-size: 0.82rem;
  color: rgb(var(--v-theme-error));
}

.amz-calendar__empty {
  display: flex;
  flex-direction: column;
  gap: 6px;
  align-items: center;
  padding: 26px 0 10px;
  font-size: 0.84rem;
  color: rgb(var(--v-theme-on-surface-variant));
  text-align: center;
}

.amz-calendar__row {
  display: flex;
  gap: 12px;
  padding: 10px 0;
  border-bottom: var(--app-surface-border);
}

.amz-calendar__row:last-child {
  border-bottom: none;
}

.amz-calendar__row-img {
  flex: none;
  inline-size: 56px;
  block-size: 56px;
  object-fit: contain;
  background: rgb(var(--v-theme-surface));
  border-radius: 8px;
}

.amz-calendar__row-main {
  min-inline-size: 0;
}

.amz-calendar__row-title {
  display: block;
  overflow: hidden;
  font-size: 0.88rem;
  font-weight: 600;
  color: rgb(var(--v-theme-on-surface));
  text-decoration: none;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.amz-calendar__row-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 4px;
  font-size: 0.74rem;
  color: rgb(var(--v-theme-on-surface-variant));
}

.amz-calendar__tag {
  font-weight: 600;
}

@media (width <= 960px) {
  .amz-calendar__cell {
    min-block-size: 74px;
  }

  .amz-calendar__event-text {
    display: none;
  }
}
</style>
