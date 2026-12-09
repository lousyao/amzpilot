<script setup lang="ts">
/**
 * 亚马逊风格评分：五颗星 + 分数 + 评价数。
 *
 * 🔴 2026-12-09 用户要求「改成亚马逊的五星星 + 评价数展示方式」：
 *    不再用一个「★ 4.5」的胶囊，而是 5 颗星（支持半星）、分数、
 *    括号里的评价数，和亚马逊商品卡一致。
 *    缺字段时如实显示「暂无评分」，不用 0 或假数据填充。
 */
const props = withDefaults(
  defineProps<{
    rating?: number | null
    reviews?: number | null
    size?: number
    showCount?: boolean
  }>(),
  { rating: null, reviews: null, size: 14, showCount: true },
)

const filled = computed(() => Number(props.rating || 0))

function iconFor(index: number) {
  if (filled.value >= index) return 'mdi-star'
  if (filled.value >= index - 0.5) return 'mdi-star-half'
  return 'mdi-star-outline'
}

const countText = computed(() => {
  if (props.reviews === null || props.reviews === undefined) return ''
  return `(${Number(props.reviews).toLocaleString('en-US')})`
})
</script>

<template>
  <span class="star-rating" :style="{ fontSize: `${size}px` }">
    <span class="stars" :title="rating ? `${Number(rating).toFixed(1)} out of 5` : '暂无评分'">
      <VIcon
        v-for="i in 5"
        :key="i"
        :icon="iconFor(i)"
        :size="size"
        color="#FFA41C"
        class="star"
      />
    </span>
    <span v-if="rating" class="rating-num">{{ Number(rating).toFixed(1) }}</span>
    <span v-else class="rating-empty">暂无评分</span>
    <span v-if="showCount && countText" class="rating-count">{{ countText }}</span>
  </span>
</template>

<style scoped>
.star-rating {
  display: inline-flex;
  align-items: center;
  gap: 0.15rem;
  line-height: 1;
  white-space: nowrap;
}
.stars {
  display: inline-flex;
  align-items: center;
  gap: 0;
}
.star {
  margin-inline-end: -0.08em;
}
.rating-num {
  margin-inline-start: 0.25rem;
  color: #007185;
  font-weight: 600;
}
.rating-count {
  margin-inline-start: 0.2rem;
  color: #007185;
}
.rating-empty {
  margin-inline-start: 0.25rem;
  color: rgba(var(--v-theme-on-surface), 0.6);
}
</style>
