import { computed, reactive, ref, watch } from 'vue'
import { buildRunModuleTree, filterRunModuleTree } from './executionCaseFilters.mjs'

export const RUN_PAGE_SIZE = 50

// 每个运行记录独立管理请求、分页、统计和选择；筛选变更会使旧请求失效。
export const useExecutionRunPage = ({ run, ui, get, getModules, mergeRow, isDirty }) => {
  const state = reactive({ rows: [], count: 0, page: 0, hasMore: false,
    loading: false, loadingMore: false, error: false, summaryLoading: false, summaryError: false,
    summaryLoaded: false,
    summary: { total: 0, unassigned: 0, module_counts: {}, executor_options: [] }, progress: null, progressLoading: false,
    automation: { automatable_total: 0, ui_linked: 0, api_linked: 0, ui_rate: 0, api_rate: 0 },
    allSelected: false, selectedIds: new Set(), excludedIds: new Set() })
  const filters = computed(() => ({ search: ui.search, status: ui.status.join(','),
    executor: ui.executor.join(','), priority: ui.priority.join(','),
    automatability: ui.automatability.join(',') }))
  const params = computed(() => ({ ...filters.value, module: ui.module,
    ordering: `${ui.sortOrder === 'descending' ? '-' : ''}${ui.sort || 'id'}` }))
  let rowGeneration = 0
  let summaryGeneration = 0
  let disposed = false
  const lastSummaryKey = ref('')
  const summaryKey = computed(() => JSON.stringify({ ...filters.value, module: ui.module }))
  const filtersActive = computed(() => Boolean(ui.module || ui.search.trim() || ui.status.length ||
    ui.executor.length || ui.priority.length || ui.automatability.length))
  // 筛选请求返回前保留上一份统计，避免指标条和进度条先消失再出现造成闪烁。
  const listProgress = computed(() => state.progress || (!filtersActive.value ? run.progress : null))
  const clearSelection = () => {
    state.allSelected = false
    state.selectedIds.clear()
    state.excludedIds.clear()
  }
  const isSelected = row => state.allSelected ? !state.excludedIds.has(row.id) : state.selectedIds.has(row.id)
  const selectRow = (row, checked) => {
    const ids = state.allSelected ? state.excludedIds : state.selectedIds
    if (checked !== state.allSelected) ids.add(row.id)
    else ids.delete(row.id)
  }
  const selectAll = checked => {
    clearSelection()
    state.allSelected = checked
  }
  const selectedCount = computed(() => state.allSelected
    ? Math.max(0, state.count - state.excludedIds.size) : state.selectedIds.size)
  const loadRows = async (append = false, refreshStats = false) => {
    if (disposed || (append && (state.loading || state.loadingMore || !state.hasMore))) return
    const generation = append ? rowGeneration : ++rowGeneration
    const page = append ? state.page + 1 : 1
    if (append) state.loadingMore = true
    else { state.loading = true; state.loadingMore = false }
    state.error = false
    const statsKey = summaryKey.value
    // 只有请求新统计时才显示统计区的加载状态，追加列表和复用统计的排序不触发。
    const includeSummary = !append && (refreshStats || statsKey !== lastSummaryKey.value)
    if (!append) state.progressLoading = includeSummary
    try {
      const { data } = await get(`/executions/runs/${run.id}/cases/`, {
        params: { ...params.value, page, page_size: RUN_PAGE_SIZE,
          include_summary: includeSummary ? 'true' : 'false' }
      })
      if (disposed || generation !== rowGeneration) return
      const rows = data.results.map(mergeRow)
      // 后台数据可能在滚动期间变化，追加前按 ID 去重。
      const existing = new Set(append ? state.rows.map(row => row.id) : [])
      state.rows = [...(append ? state.rows : []), ...rows.filter(row => !existing.has(row.id))]
      state.count = data.count
      state.page = page
      state.hasMore = Boolean(data.next)
      if (data.progress && data.automation_summary) {
        state.progress = data.progress
        state.automation = data.automation_summary
        lastSummaryKey.value = statsKey
      }
    } catch {
      if (generation === rowGeneration && !disposed) state.error = true
    } finally {
      if (generation === rowGeneration && !disposed) {
        state.loading = false
        state.loadingMore = false
        state.progressLoading = false
      }
    }
  }
  const loadSummary = async () => {
    if (disposed) return
    const generation = ++summaryGeneration
    state.summaryLoading = true
    state.summaryError = false
    try {
      const { data } = await get(`/executions/runs/${run.id}/summary/`, { params: filters.value })
      if (disposed || generation !== summaryGeneration) return
      state.summary = data
      state.summaryLoaded = true
      // 计划状态仍取整组进度，列表进度由分页接口按当前筛选返回。
      run.progress = data.progress
    } catch {
      if (generation === summaryGeneration && !disposed) state.summaryError = true
    } finally {
      if (generation === summaryGeneration && !disposed) state.summaryLoading = false
    }
  }
  const getIds = async (unfiltered = false) => {
    const current = params.value
    const { data } = await get(`/executions/runs/${run.id}/case_ids/`, { params: unfiltered ? { ordering: 'id' } : current })
    if (disposed || current !== params.value) throw new Error('Execution filters changed')
    return data
  }
  const resolveSelectedIds = async () => {
    if (!state.allSelected) return [...state.selectedIds]
    const excluded = new Set(state.excludedIds)
    return (await getIds()).map(row => row.id).filter(id => !excluded.has(id))
  }
  // 只有数据/筛选响应更新时才重建统计树，普通模块选择继续保持引用。
  const baseTree = computed(() => buildRunModuleTree(getModules(), state.summary.module_counts))
  const visibleIds = computed(() => {
    const ids = new Set()
    const visit = nodes => nodes.forEach(node => { ids.add(String(node.id)); visit(node.children) })
    visit(baseTree.value)
    return ids
  })
  const emptySelected = computed(() => ui.module && ui.module !== 'none' && !visibleIds.value.has(ui.module) ? ui.module : '')
  const tree = computed(() => emptySelected.value
    ? buildRunModuleTree(getModules(), state.summary.module_counts, emptySelected.value) : baseTree.value)
  const filteredTree = computed(() => filterRunModuleTree(tree.value, ui.moduleSearch))
  const expandedKeys = computed(() => {
    if (!ui.moduleSearch.trim()) return ui.expandedModuleKeys
    const collect = nodes => nodes.flatMap(node => node.children.length ? [node.id, ...collect(node.children)] : [])
    return collect(filteredTree.value)
  })
  const dirtyRows = computed(() => (run.run_cases || []).filter(isDirty))
  // 连续勾选筛选项时合并请求，并让旧请求立即失效；旧数据保留到新响应返回。
  let rowsTimer = null
  let summaryTimer = null
  const stopRows = watch(params, (_, previous) => {
    clearSelection()
    rowGeneration++
    if (rowsTimer) clearTimeout(rowsTimer)
    if (previous === undefined) {
      loadRows()
      return
    }
    rowsTimer = setTimeout(() => {
      rowsTimer = null
      loadRows()
    }, 120)
  }, { immediate: true })
  const stopSummary = watch(filters, (_, previous) => {
    summaryGeneration++
    if (summaryTimer) clearTimeout(summaryTimer)
    if (previous === undefined) {
      loadSummary()
      return
    }
    summaryTimer = setTimeout(() => {
      summaryTimer = null
      loadSummary()
    }, 120)
  }, { immediate: true })
  const dispose = () => {
    disposed = true
    rowGeneration++
    summaryGeneration++
    if (rowsTimer) clearTimeout(rowsTimer)
    if (summaryTimer) clearTimeout(summaryTimer)
    stopRows()
    stopSummary()
  }
  return reactive({ state, filteredTree, expandedKeys, dirtyRows, selectedCount, listProgress,
    loadRows, loadSummary, getIds, resolveSelectedIds, clearSelection, selectRow, selectAll, isSelected,
    reload: () => Promise.all([loadRows(false, true), loadSummary()]), dispose })
}
