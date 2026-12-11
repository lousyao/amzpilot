<script setup lang="ts">
/**
 * 商品内容修改记录：标题 / 亮点 / 五点被卖家改动的时间点，展开看前后差异。
 * 只展示真实采集到的差异，不做推断。
 */
import { computed, ref, watch } from 'vue'
import type { AmzRevisionChange, AmzRevisionItem } from '@/api/amz'

const props = defineProps<{
  items: AmzRevisionItem[]
  /** 由走势图上的标记点传入，命中即展开对应记录 */
  focusAt?: string | null
}>()

const expanded = ref<string | null>(null)

watch(
  () => props.focusAt,
  value => {
    if (value) expanded.value = value
  },
)

const rows = computed(() =>
  (props.items || []).map(item => ({
    at: (item.captured_at || '').replace('T', ' ').slice(0, 16),
    key: item.captured_at || '',
    labels: [...new Set(item.changes.map(change => change.label))],
    changes: item.changes,
  })),
)

function toggle(key: string) {
  expanded.value = expanded.value === key ? null : key
}

function asText(value: string | string[]): string[] {
  if (Array.isArray(value)) return value
  return value ? [value] : []
}

function isBullets(change: AmzRevisionChange) {
  return change.field === 'bullets' || Array.isArray(change.before) || Array.isArray(change.after)
}
</script>

<template>
  <div v-if="rows.length" class="amz-rev">
    <div class="amz-rev__head">
      <span class="amz-rev__title">修改记录</span>
      <span class="amz-rev__count">{{ rows.length }} 次</span>
    </div>
    <div class="amz-rev__list">
      <div v-for="row in rows" :key="row.key" class="amz-rev__item">
        <button type="button" class="amz-rev__row" @click="toggle(row.key)">
          <span class="amz-rev__time">{{ row.at }}</span>
          <span class="amz-rev__labels">
            <span v-for="label in row.labels" :key="label" class="amz-rev__chip">{{ label }}</span>
          </span>
          <span class="amz-rev__toggle">{{ expanded === row.key ? '收起' : '对比' }}</span>
        </button>

        <div v-if="expanded === row.key" class="amz-rev__diff">
          <div v-for="(change, index) in row.changes" :key="index" class="amz-rev__block">
            <div class="amz-rev__field">{{ change.label }}</div>
            <div v-if="isBullets(change)" class="amz-rev__cols">
              <div class="amz-rev__col">
                <div class="amz-rev__col-title">改动前</div>
                <p v-for="(line, i) in asText(change.before)" :key="`b${i}`" class="amz-rev__line amz-rev__line--old">
                  {{ line }}
                </p>
              </div>
              <div class="amz-rev__col">
                <div class="amz-rev__col-title">改动后</div>
                <p v-for="(line, i) in asText(change.after)" :key="`a${i}`" class="amz-rev__line amz-rev__line--new">
                  {{ line }}
                </p>
              </div>
            </div>
            <template v-else>
              <p class="amz-rev__line amz-rev__line--old">{{ asText(change.before)[0] || '（空）' }}</p>
              <p class="amz-rev__line amz-rev__line--new">{{ asText(change.after)[0] || '（空）' }}</p>
            </template>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped lang="scss">
.amz-rev {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.amz-rev__head {
  display: flex;
  gap: 6px;
  align-items: baseline;
}

.amz-rev__title {
  color: rgb(var(--v-theme-on-surface));
  font-size: 13px;
  font-weight: 600;
}

.amz-rev__count {
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 11px;
}

.amz-rev__list {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.amz-rev__item {
  border: 1px solid var(--app-surface-border);
  border-radius: 8px;
  overflow: hidden;
}

.amz-rev__row {
  display: grid;
  grid-template-columns: 96px minmax(0, 1fr) auto;
  gap: 8px;
  align-items: center;
  inline-size: 100%;
  padding: 6px 8px;
  border: 0;
  background: rgba(var(--v-theme-on-surface), 0.02);
  color: rgb(var(--v-theme-on-surface));
  cursor: pointer;
  font-size: 11px;
  text-align: start;
}

.amz-rev__time {
  color: rgb(var(--v-theme-on-surface-variant));
  font-variant-numeric: tabular-nums;
}

.amz-rev__labels {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.amz-rev__chip {
  padding: 1px 6px;
  border-radius: 999px;
  background: rgba(var(--v-theme-error), 0.12);
  color: rgb(var(--v-theme-error));
  font-size: 10px;
}

.amz-rev__toggle {
  color: rgb(var(--v-theme-primary));
  font-size: 10px;
}

.amz-rev__diff {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 8px;
  border-block-start: 1px solid var(--app-surface-border);
  background: rgba(var(--v-theme-on-surface), 0.02);
}

.amz-rev__field {
  margin-block-end: 4px;
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 10px;
}

.amz-rev__cols {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}

.amz-rev__col-title {
  margin-block-end: 2px;
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 10px;
}

.amz-rev__line {
  margin: 0 0 3px;
  font-size: 11px;
  line-height: 1.5;
  word-break: break-word;
}

.amz-rev__line--old {
  color: rgba(var(--v-theme-on-surface), 0.55);
  text-decoration: line-through;
}

.amz-rev__line--new {
  color: rgb(var(--v-theme-on-surface));
}
</style>
