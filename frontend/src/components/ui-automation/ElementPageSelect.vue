<template>
  <el-tree-select
    ref="selectRef"
    :model-value="modelValue"
    :data="options"
    node-key="id"
    check-strictly
    filterable
    clearable
    :filter-method="filterPages"
    :filter-node-method="matchPage"
    @change="onChange"
  >
    <template #default="{ data }">
      <span :title="data.path">{{ data.label }}</span>
    </template>
  </el-tree-select>
</template>

<script setup>
import { ref } from 'vue'

const props = defineProps({
  modelValue: Number,
  options: { type: Array, required: true }
})
const emit = defineEmits(['update:modelValue', 'change'])
const selectRef = ref(null)

const onChange = id => {
  // 同名页面以 ID 区分，旧的页面名字段只保存节点原名，不写入路径。
  const page = selectRef.value.treeRef.getNode(id)?.data
  emit('update:modelValue', page?.id ?? null)
  emit('change', page?.id ?? null, page?.label ?? '')
}

const matchPage = (query, option) => !query || option.path.toLocaleLowerCase().includes(query.toLocaleLowerCase())

const filterPages = keyword => {
  const tree = selectRef.value?.treeRef
  if (!tree) return
  const query = keyword.trim()
  tree.filter(query)
  if (query) return

  // 打开或清空搜索时只展开当前选择的路径，不保留其他分支上次的展开状态。
  const branch = new Set()
  for (let node = tree.getNode(props.modelValue); node?.level; node = node.parent) {
    branch.add(node.key)
  }
  const restore = options => {
    for (const option of options) {
      if (!option.children.length) continue
      const node = tree.getNode(option.id)
      if (branch.has(option.id)) node.expand()
      else if (node.expanded) node.collapse()
      restore(option.children)
    }
  }
  restore(props.options)
}
</script>
