// 返回模块及其祖先，供刷新后展开选中路径和增量维护父级计数共用。
export const findModulePath = (nodes, moduleId) => {
  for (const node of nodes) {
    if (String(node.id) === String(moduleId)) return [node]
    const path = findModulePath(node.children || [], moduleId)
    if (path.length) return [node, ...path]
  }
  return []
}

export const incrementModuleCount = (nodes, moduleId) => {
  findModulePath(nodes, moduleId).forEach(node => { node.count += 1 })
}

const priorityRank = { low: 0, medium: 1, high: 2, critical: 3 }

const compareTestCases = (left, right, ordering) => {
  const field = ordering.replace(/^-/, '')
  const direction = ordering.startsWith('-') ? -1 : 1
  const getValue = row => field === 'priority' ? (priorityRank[row.priority] ?? 4) : row[field]
  const leftValue = getValue(left)
  const rightValue = getValue(right)
  const comparison = leftValue < rightValue ? -1 : leftValue > rightValue ? 1 : 0
  // 与后端排序的同值兜底规则一致，保证新建和翻页后顺序稳定。
  return comparison * direction || Number(left.id) - Number(right.id)
}

// 新建会移动分页边界；去重并按服务端顺序原地合并，保留数组、已有行和勾选的引用。
export const mergeTestCaseRows = (rows, incoming, ordering = '-created_at') => {
  const ids = new Set(rows.map(row => String(row.id)))
  const added = []
  for (const row of incoming) {
    if (ids.has(String(row.id))) continue
    ids.add(String(row.id))
    added.push(row)
    const index = rows.findIndex(existing => compareTestCases(row, existing, ordering) < 0)
    rows.splice(index < 0 ? rows.length : index, 0, row)
  }
  return added
}
