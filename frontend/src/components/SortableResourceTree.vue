<template>
  <div ref="panel" :class="[panelClass, { 'is-root-drop-target': rootDropActive }]"
       @dragover.capture="onDragOver" @dragleave.capture="onDragLeave"
       @drop.capture="onDrop" @dragend.capture="onNativeDragEnd">
    <el-tree
      v-bind="$attrs"
      ref="tree"
      :key="version"
      :data="displayedNodes"
      :props="{ label: 'name', children: 'children' }"
      node-key="key"
      :draggable="!disabled"
      :allow-drop="allowDrop"
      :default-expanded-keys="expandedKeys"
      :auto-expand-parent="false"
      @node-drag-start="onDragStart"
      @node-drag-end="resetDrag"
      @node-drop="onNodeDrop"
    >
      <template #default="slotProps"><slot v-bind="slotProps" /></template>
    </el-tree>
    <slot name="footer" />
  </div>
</template>

<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { canDropCaseTreeNode, cloneCaseTree } from '@/utils/uiCaseTree.mjs'

defineOptions({ inheritAttrs: false })
const props = defineProps({
  nodes: { type: Array, required: true },
  expandedKeys: { type: Array, required: true },
  disabled: Boolean,
  panelClass: String,
  // 元素树的容器是页面，还需区分真实页面和固定的未关联分组。
  canDrop: { type: Function, default: canDropCaseTreeNode },
  move: { type: Function, required: true }
})
const emit = defineEmits(['drag-start'])
const tree = ref(null)
const panel = ref(null)
const version = ref(0)
const rootDropActive = ref(false)
let sourceKey = null
let droppedOnNode = false

// Element Plus 会把节点直接插入传入的数组，复制显示树才能在取消或保存失败时恢复。
const displayedNodes = computed(() => {
  version.value
  return cloneCaseTree(props.nodes)
})
const allowDrop = (source, target, position) =>
  !props.disabled && props.canDrop(source.data, target.data, position)
const onDragStart = node => {
  sourceKey = node.data.key
  droppedOnNode = false
  emit('drag-start')
}
const resetDrag = () => {
  sourceKey = null
  rootDropActive.value = false
  droppedOnNode = false
}

const move = async (source, target, position) => {
  if (props.disabled) return
  const scrollTop = panel.value?.scrollTop
  try {
    await props.move(source, target, position)
  } finally {
    version.value++
    await nextTick()
    if (panel.value) panel.value.scrollTop = scrollTop
  }
}
const onNodeDrop = (source, target, position) => move(source.data.key, target.data.key, position)
const isWhitespace = event => !event.target.closest?.('.el-tree-node__content')
const onDragOver = event => {
  if (!sourceKey) return
  rootDropActive.value = !props.disabled && isWhitespace(event)
  if (isWhitespace(event)) {
    event.preventDefault()
    event.stopPropagation()
    if (event.dataTransfer) event.dataTransfer.dropEffect = props.disabled ? 'none' : 'move'
  }
}
const onDragLeave = event => {
  if (!event.currentTarget.contains(event.relatedTarget)) rootDropActive.value = false
}
const onDrop = event => {
  if (!sourceKey) return
  if (!props.disabled && !isWhitespace(event)) {
    droppedOnNode = true
    return
  }
  event.preventDefault()
  event.stopPropagation()
  rootDropActive.value = false
  if (!props.disabled) void move(sourceKey, null, 'inner')
}
const onNativeDragEnd = event => {
  if (!sourceKey || droppedOnNode) return
  // 空白放置、Esc 和面板外释放都不能触发 Element Plus 对最后悬停节点的移动。
  event.stopPropagation()
  resetDrag()
  version.value++
}

// default-expanded-keys 只负责展开，由按钮移除的 key 还需显式折叠。
watch(() => [...props.expandedKeys], (keys, previous) => {
  const expanded = new Set(keys)
  for (const key of previous) {
    if (!expanded.has(key)) tree.value?.getNode(key)?.collapse()
  }
}, { flush: 'post' })
</script>

<style scoped>
.is-root-drop-target {
  background: var(--el-color-primary-light-9);
  outline: 1px dashed var(--el-color-primary);
  outline-offset: -2px;
}
.is-root-drop-target :deep(.el-tree__drop-indicator) { display: none; }
:deep(.el-tree__drop-indicator) { pointer-events: none; }
:not(.is-root-drop-target) > :deep(.el-tree .is-drop-inner > .el-tree-node__content) {
  background: var(--el-color-primary-light-9);
  outline: 1px solid var(--el-color-primary);
}
</style>
