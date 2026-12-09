import { findModulePath } from './testcaseListState.mjs'

// 先应用右侧条件，模块树和表格共用同一份匹配结果；目录选择只进一步限制表格。
export const filterRunCases = (cases, ui) => {
  const keyword = (ui.search || '').trim().toLowerCase()
  // 与用例列表接口一致：有效的纯数字按 ID 精确匹配，同时保留标题模糊搜索。
  const numericId = /^\d{1,19}$/.test(keyword) ? BigInt(keyword) : 0n
  const caseId = numericId > 0n && numericId <= 9223372036854775807n ? String(numericId) : null
  return cases.filter(runCase => {
    const testcase = runCase.testcase || {}
    if (keyword && !(testcase.title || '').toLowerCase().includes(keyword)
      && (caseId === null || String(testcase.id ?? '') !== caseId)) return false
    if (ui.status?.length && !ui.status.includes(runCase.status)) return false
    if (ui.executor?.length && !ui.executor.includes(runCase.executed_by?.username)) return false
    if (ui.priority?.length && !ui.priority.includes(testcase.priority)) return false
    if (ui.automatability?.length && !ui.automatability.includes(String(Boolean(testcase.automatability)))) return false
    return true
  })
}

// 模块 ID 精确匹配、名称模糊匹配，并保留命中子模块的祖先路径。
export const filterRunModuleTree = (nodes, search) => {
  const keyword = (search || '').trim().toLowerCase()
  if (!keyword) return nodes
  const filterNodes = modules => modules.flatMap(node => {
    const children = filterNodes(node.children || [])
    if (String(node.id) === keyword || node.name.toLowerCase().includes(keyword) || children.length) {
      return [{ ...node, children }]
    }
    return []
  })
  return filterNodes(nodes)
}

// 可接收服务端按模块聚合的计数，避免分页页面再次遍历用例。
export const buildRunModuleTree = (nodes, counts, selectedModule = '') => {
  const buildTree = modules => modules.flatMap(node => {
    const children = buildTree(node.children || [])
    const own = counts[String(node.id)] || 0
    // 保留选中目录及祖先，即使命中数变为零，用户仍能看到自己所在的位置。
    if (!own && !children.length && String(node.id) !== String(selectedModule)) return []
    return [{ ...node, own, count: own + children.reduce((sum, child) => sum + child.count, 0), children }]
  })
  return buildTree(nodes)
}

export const buildRunModuleSummary = (nodes, cases, selectedModule = '') => {
  const counts = {}
  let unassigned = 0
  for (const runCase of cases) {
    const moduleId = runCase.testcase?.module?.id
    if (moduleId) counts[moduleId] = (counts[moduleId] || 0) + 1
    else unassigned++
  }
  return { tree: buildRunModuleTree(nodes, counts, selectedModule), total: cases.length, unassigned }
}

export const filterRunCasesByModule = (cases, nodes, moduleId) => {
  if (!moduleId) return cases
  if (moduleId === 'none') return cases.filter(runCase => !runCase.testcase?.module?.id)
  // 必须从完整模块树查找后代；不能在筛选后裁剪的树中查找失败时退回全部用例。
  const path = findModulePath(nodes, moduleId)
  const ids = new Set([String(moduleId)])
  const collectIds = node => {
    ids.add(String(node.id))
    ;(node.children || []).forEach(collectIds)
  }
  if (path.length) collectIds(path[path.length - 1])
  return cases.filter(runCase => ids.has(String(runCase.testcase?.module?.id)))
}
