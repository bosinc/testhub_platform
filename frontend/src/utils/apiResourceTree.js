import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessage } from 'element-plus'
import api from '@/utils/api'

// 两类树都从轻量列表建树；同级混排的兜底规则与后端计算插入位置一致。
export function useApiResourceTree({ project, folders, leaves, keyword, leafType, parentField, reload, onMoved }) {
  const { t } = useI18n()
  const tree = computed(() => {
    const roots = []
    const byId = new Map(folders.value.map(folder => [
      folder.id, { ...folder, type: 'folder', key: `folder:${folder.id}`, children: [] }
    ]))
    const insert = (node, parent) => {
      if (parent == null) roots.push(node)
      else byId.get(parent)?.children.push(node)
    }
    for (const folder of byId.values()) insert(folder, folder.parent)
    for (const leaf of leaves.value) insert({ ...leaf, type: leafType, key: `${leafType}:${leaf.id}` }, leaf[parentField])
    const compare = (a, b) => a.order - b.order || Number(b.type === 'folder') - Number(a.type === 'folder') || a.id - b.id
    for (const folder of byId.values()) folder.children.sort(compare)
    return roots.sort(compare)
  })

  const query = computed(() => keyword.value.trim().toLowerCase())
  const expanded = ref([])
  const visible = computed(() => {
    if (!query.value) return tree.value
    // ID 精确匹配，文本沿用模糊搜索；始终保留命中节点的祖先目录。
    const filter = nodes => nodes.flatMap(node => {
      const children = node.children ? filter(node.children) : []
      const fields = node.type === 'request' ? [node.name, node.url] : [node.name]
      const matches = String(node.id) === query.value || fields.some(value => value?.toLowerCase().includes(query.value))
      return matches || children.length ? [{ ...node, ...(node.children ? { children } : {}) }] : []
    })
    return filter(tree.value)
  })
  const folderKeys = computed(() => folders.value.map(folder => `folder:${folder.id}`))
  const searchKeys = computed(() => {
    const keys = []
    const collect = nodes => nodes.forEach(node => {
      if (node.children?.length) {
        keys.push(node.key)
        collect(node.children)
      }
    })
    collect(visible.value)
    return keys
  })
  const searchExpanded = ref([])
  watch([query, searchKeys], () => {
    if (query.value) searchExpanded.value = searchKeys.value
  })
  const expandedKeys = computed({
    get: () => query.value ? searchExpanded.value : expanded.value,
    set: keys => { if (query.value) searchExpanded.value = keys; else expanded.value = keys }
  })
  const expand = key => { if (!expandedKeys.value.includes(key)) expandedKeys.value = [...expandedKeys.value, key] }
  const collapse = key => { expandedKeys.value = expandedKeys.value.filter(item => item !== key) }
  const toggleKeys = computed(() => query.value ? searchKeys.value : folderKeys.value)
  const allExpanded = computed(() => toggleKeys.value.length > 0 && toggleKeys.value.every(key => expandedKeys.value.includes(key)))
  const toggleAll = () => { expandedKeys.value = allExpanded.value ? [] : [...toggleKeys.value] }

  const moving = ref(false)
  let generation = 0
  watch(project, () => {
    generation++
    moving.value = false
    expanded.value = []
    folders.value = []
    leaves.value = []
  }, { flush: 'sync' })

  const move = async (source, target, position) => {
    if (moving.value || !project.value) return false
    const current = generation
    const projectId = project.value
    moving.value = true
    try {
      const path = leafType === 'request' ? 'interface-tree' : 'scenario-tree'
      const { data } = await api.post(`/api-testing/projects/${projectId}/${path}/move/`, { source, target, position })
      if (current !== generation) return false
      // 仅同步位置，保留右侧编辑器尚未保存的内容。
      const syncRows = (rows, type, field) => {
        for (const row of rows) {
          const key = `${type}:${row.id}`
          if (Object.hasOwn(data.orders, key)) row.order = data.orders[key]
          if (key === source) {
            row[field] = data.parent
            row.order = data.sort_order
          }
        }
      }
      syncRows(folders.value, 'folder', 'parent')
      syncRows(leaves.value, leafType, parentField)
      onMoved(data)
      if (data.parent !== null) expand(`folder:${data.parent}`)
      ElMessage.success(t('apiTesting.interface.moved'))
      return true
    } catch (error) {
      if (current === generation) ElMessage.error(error.response?.data?.detail || t('apiTesting.interface.moveFailed'))
      return false
    } finally {
      if (current === generation) {
        await reload(projectId)
        if (current === generation) moving.value = false
      }
    }
  }
  return { tree, visible, expandedKeys, expand, collapse, toggleKeys, allExpanded, toggleAll, moving, move }
}
