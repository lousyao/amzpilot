<script setup lang="ts">
/**
 * 采集配置目录树。
 *
 * 只做展示和事件派发：父节点开关由父层调用批量接口，默认连带全部后代，
 * 这样「跳过整组」不会出现父级关了、叶子还在采的半生效状态。
 */
import { computed } from 'vue'
import type { AmzCategoryTreeNode } from '@/api/amz'

const props = defineProps<{
  nodes: AmzCategoryTreeNode[]
  expanded: Set<string>
  busyNodeId: string | null
  depth?: number
}>()

const emit = defineEmits<{
  'toggle-open': [nodeId: string]
  toggle: [node: AmzCategoryTreeNode, enabled: boolean]
  pin: [node: AmzCategoryTreeNode]
}>()

const depthValue = computed(() => props.depth || 0)
</script>

<template>
  <div class="amz-cfg-tree">
    <template v-for="node in nodes" :key="node.node_id">
      <div
        class="amz-cfg-row"
        :class="{ 'amz-cfg-row--skipped': !node.is_collect_enabled }"
        :style="{ paddingInlineStart: `${depthValue * 16}px` }"
      >
        <VBtn
          v-if="node.children.length"
          :icon="expanded.has(node.node_id) ? 'mdi-chevron-down' : 'mdi-chevron-right'"
          size="x-small"
          variant="text"
          density="comfortable"
          class="amz-cfg-chevron"
          @click="emit('toggle-open', node.node_id)"
        />
        <span v-else class="amz-cfg-leaf-space" />

        <span class="amz-cfg-name text-truncate" :title="node.name">{{ node.name }}</span>
        <VChip
          v-if="!node.is_collect_enabled"
          size="x-small"
          variant="tonal"
          color="error"
          class="amz-cfg-chip"
        >
          跳过
        </VChip>
        <VChip v-else-if="node.is_leaf" size="x-small" variant="tonal" color="success" class="amz-cfg-chip">
          叶子
        </VChip>
        <span class="amz-cfg-count">{{ node.product_count ?? '' }}</span>

        <VBtn
          v-if="node.is_leaf"
          size="x-small"
          variant="text"
          :color="node.pinned_until ? 'warning' : 'default'"
          :icon="node.pinned_until ? 'mdi-pin-off' : 'mdi-pin-outline'"
          :disabled="busyNodeId === node.node_id"
          @click="emit('pin', node)"
        >
          <VTooltip activator="parent" location="top">
            {{ node.pinned_until ? '取消置顶' : '置顶 3 天' }}
          </VTooltip>
        </VBtn>
        <span v-else class="amz-cfg-action-space" />

        <VSwitch
          :model-value="node.is_collect_enabled"
          density="compact"
          hide-details
          color="success"
          :loading="busyNodeId === node.node_id"
          :disabled="busyNodeId === node.node_id"
          class="amz-cfg-switch"
          @update:model-value="value => emit('toggle', node, Boolean(value))"
        />
      </div>

      <CategoryTreeConfig
        v-if="node.children.length && expanded.has(node.node_id)"
        :nodes="node.children"
        :expanded="expanded"
        :busy-node-id="busyNodeId"
        :depth="depthValue + 1"
        @toggle-open="id => emit('toggle-open', id)"
        @toggle="(child, enabled) => emit('toggle', child, enabled)"
        @pin="child => emit('pin', child)"
      />
    </template>
  </div>
</template>

<style scoped lang="scss">
.amz-cfg-row {
  display: flex;
  align-items: center;
  gap: 5px;
  min-block-size: 36px;
  padding-inline-end: 2px;
  border-block-end: 1px solid rgba(var(--v-border-color), 0.22);
  transition: opacity 0.15s ease;
}

.amz-cfg-row:hover {
  background: rgba(var(--v-theme-on-surface), 0.025);
}

.amz-cfg-row--skipped {
  opacity: 0.62;
}

.amz-cfg-chevron {
  flex: none;
}

.amz-cfg-leaf-space {
  flex: 0 0 30px;
}

.amz-cfg-name {
  flex: 1 1 auto;
  min-inline-size: 0;
  font-size: 13px;
  font-weight: 500;
}

.amz-cfg-chip {
  flex: none;
}

.amz-cfg-count {
  flex: 0 0 3.4rem;
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 11px;
  text-align: end;
  font-variant-numeric: tabular-nums;
}

.amz-cfg-switch {
  flex: 0 0 auto;
  margin-inline-start: 2px;
}

.amz-cfg-action-space {
  flex: 0 0 30px;
}
</style>
