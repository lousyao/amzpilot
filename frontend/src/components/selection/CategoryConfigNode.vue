<script setup lang="ts">
/**
 * 「配置采集 / 跳过」用的类目树节点（递归）。
 *
 * 和浏览页的菜单树不同：这里每个节点带勾选框，勾一堆之后整批提交，
 * 避免 500 多个子类目一个一个点。
 */
import type { CategoryTreeNode } from '@/api/selection'

const props = defineProps<{
  node: CategoryTreeNode
  depth: number
  expanded: Set<string>
  selected: Set<string>
}>()

const emit = defineEmits<{
  expand: [id: string]
  'toggle-open': [id: string]
  'toggle-select': [id: string]
  group: [node: CategoryTreeNode, enabled: boolean]
}>()

const hasChildren = computed(() => (props.node.children?.length ?? 0) > 0)
const isOpen = computed(() => props.expanded.has(props.node.id))
const isChecked = computed(() => props.selected.has(props.node.id))
const canExpand = computed(
  () => !hasChildren.value && props.node.is_leaf !== true && Boolean(props.node.id),
)
const skipped = computed(() => props.node.enabled === false)
const blocked = computed(() => props.node.blocked_by_parent === true)
</script>

<template>
  <div class="cfg-node">
    <div class="cfg-node__row" :class="{ 'cfg-node__row--skipped': skipped }">
      <span :style="{ paddingInlineStart: `${depth * 12}px` }" class="cfg-node__indent" />
      <VCheckbox
        :model-value="isChecked"
        density="compact"
        hide-details
        class="cfg-node__check"
        @update:model-value="emit('toggle-select', node.id)"
      />
      <VBtn
        v-if="hasChildren"
        :icon="isOpen ? 'mdi-chevron-down' : 'mdi-chevron-right'"
        size="x-small"
        variant="text"
        density="comfortable"
        class="cfg-node__chevron"
        @click="emit('toggle-open', node.id)"
      />
      <VBtn
        v-else-if="canExpand"
        icon="mdi-plus-box-outline"
        size="x-small"
        variant="text"
        density="comfortable"
        class="cfg-node__chevron cfg-node__expand"
        title="展开下一层（现场抓取）"
        @click="emit('expand', node.id)"
      />
      <span v-else class="cfg-node__leaf" />

      <span class="cfg-node__label text-truncate" :title="node.name">{{ node.name }}</span>
      <VChip v-if="skipped" size="x-small" variant="tonal" color="error" class="cfg-node__chip">
        {{ blocked ? '父级已跳过' : '跳过中' }}
      </VChip>
      <span class="cfg-node__count">{{ node.product_count || '' }}</span>
      <span class="cfg-node__actions">
        <VBtn size="x-small" variant="text" color="success" @click="emit('group', node, true)">整组采集</VBtn>
        <VBtn size="x-small" variant="text" color="error" @click="emit('group', node, false)">整组跳过</VBtn>
      </span>
    </div>

    <div v-if="hasChildren && isOpen">
      <CategoryConfigNode
        v-for="child in node.children"
        :key="child.id"
        :node="child"
        :depth="depth + 1"
        :expanded="expanded"
        :selected="selected"
        @expand="id => emit('expand', id)"
        @toggle-open="id => emit('toggle-open', id)"
        @toggle-select="id => emit('toggle-select', id)"
        @group="(n, e) => emit('group', n, e)"
      />
    </div>
  </div>
</template>

<style scoped>
.cfg-node__row {
  display: flex;
  align-items: center;
  gap: 2px;
  min-block-size: 34px;
  border-block-end: 1px solid rgba(var(--v-theme-on-surface), 0.04);
}

.cfg-node__row:hover {
  background: rgba(var(--v-theme-on-surface), 0.03);
}

.cfg-node__row--skipped {
  opacity: 0.62;
}

.cfg-node__indent {
  flex: 0 0 auto;
}

.cfg-node__check {
  flex: 0 0 auto;
}

.cfg-node__chevron {
  flex: 0 0 auto;
}

.cfg-node__expand {
  opacity: 0.55;
}

.cfg-node__expand:hover {
  opacity: 1;
}

.cfg-node__leaf {
  inline-size: 26px;
  flex: 0 0 26px;
}

.cfg-node__label {
  flex: 1 1 auto;
  min-inline-size: 0;
  font-size: 0.8125rem;
}

.cfg-node__chip {
  flex: 0 0 auto;
  margin-inline-end: 6px;
}

.cfg-node__count {
  flex: 0 0 3.5rem;
  text-align: end;
  padding-inline-end: 8px;
  font-size: 0.75rem;
  color: rgba(var(--v-theme-on-surface), 0.6);
  font-variant-numeric: tabular-nums;
}

.cfg-node__actions {
  flex: 0 0 auto;
  display: flex;
  gap: 2px;
}
</style>
