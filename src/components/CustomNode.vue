<template>
  <div class="custom-node" :class="{ selected: selected }"
    :data-role="getCategory(data.componentType ?? 'null').role">
    <Handle type="target" :position="Position.Left" />
    <div class="node-content">
      <div v-if="data.config?.name">
        <div class="node-label">{{ data.config.name }}</div>
        <div class="node-small-label">{{ data.label }}</div>
      </div>
      <div v-else>
        <div class="node-label">{{ data.label }}</div>
      </div>
    </div>
    <Handle type="source" :position="Position.Right" />
  </div>
</template>

<script setup lang="ts">
import { Handle, Position } from '@vue-flow/core'
import type { NodeProps } from '@vue-flow/core'
import type { NodeData } from '@/lib/flowTypes'
import { getCategory } from '@/lib/componentCatalog';

defineProps<NodeProps<NodeData>>()
</script>

<style scoped>
.custom-node {
  background: color-mix(in oklab, var(--role-color) 25%, var(--card));
  border: 1px solid var(--border);
  border-radius: 4px;
  padding: 6px 8px;
  min-width: 100px;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.1);
  position: relative;
}

.custom-node:hover {
  border-color: #3b82f6;
  box-shadow: 0 4px 6px rgba(0, 0, 0, 0.1);
}

.custom-node.selected {
  border-color: #577cb8;
}

.custom-node.selected:hover {
  border-color: #3b82f6;
}

.node-content {
  display: flex;
  flex-direction: column;
  align-items: center;
}

.node-label {
  font-weight: 500;
  font-size: 12px;
  color: var(--foreground);
  text-align: center;
}

.node-small-label {
  font-weight: 300;
  font-size: 10px;
  color: var(--foreground);
  text-align: center;
}

:deep(.vue-flow__handle) {
  width: 8px;
  height: 8px;
  background: #3b82f6;
  border: 1px solid var(--background);
  border-radius: 50%;
}
</style>
