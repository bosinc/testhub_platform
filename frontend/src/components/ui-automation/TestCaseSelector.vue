<template>
  <div class="test-case-selector">
    <div class="selector-panel">
      <div class="panel-header">
        <h4>{{ $t('uiAutomation.suite.availableCases') }}</h4>
        <el-input
          v-model="testCaseSearchText"
          :placeholder="$t('uiAutomation.suite.searchCases')"
          clearable
          style="width: 200px;"
        >
          <template #prefix>
            <el-icon><Search /></el-icon>
          </template>
        </el-input>
      </div>
      <div class="panel-content">
        <el-scrollbar height="100%">
          <el-tree
            ref="testCaseTreeRef"
            v-loading="loading || selectedLoading"
            :data="tree"
            :props="treeProps"
            :filter-node-method="filterTestCaseNode"
            node-key="key"
            show-checkbox
            default-expand-all
            check-on-click-node
            :empty-text="$t('uiAutomation.common.noData')"
            @check="syncSelectedTestCases"
          >
            <template #default="{ data, node }">
              <span class="tree-node-label" :class="{ 'is-disabled': node.disabled }">
                <el-icon><Folder v-if="data.type === 'folder'" /><Document v-else /></el-icon>
                <!-- 提示框挂载在弹窗外，用视口定位避免滚出列表的用例把页面撑高。 -->
                <el-tooltip :content="data.name" placement="top" strategy="fixed" :show-after="300">
                  <span class="tree-node-name">{{ data.name }}</span>
                </el-tooltip>
                <template v-if="data.type === 'testCase'">
                  <small v-if="node.disabled">{{ disabledReason(data) }}</small>
                  <el-tag size="small" :type="getPriorityTag(data.priority)">
                    {{ getPriorityText(data.priority) }}
                  </el-tag>
                  <el-tag size="small" :type="getCaseStatusTag(data.status)">
                    {{ getCaseStatusText(data.status) }}
                  </el-tag>
                </template>
              </span>
            </template>
          </el-tree>
        </el-scrollbar>
      </div>
    </div>

    <div class="selector-panel">
      <div class="panel-header selected-panel-header">
        <h4>{{ $t('uiAutomation.suite.selectedCases') }} ({{ selectedTestCases.length }})</h4>
        <div class="panel-actions">
          <el-button text type="danger" :icon="Delete" :disabled="busy || dragging || !selectedTestCases.length" @click="selectedTestCases = []">
            {{ $t('uiAutomation.suite.clearSelected') }}
          </el-button>
          <el-button text type="warning" :icon="Minus" :disabled="busy || dragging || !checkedSelectedCaseIds.size" @click="removeCheckedTestCases">
            {{ $t('uiAutomation.suite.removeChecked') }}
          </el-button>
        </div>
      </div>
      <div class="panel-content selected-cases-content" v-loading="selectedLoading">
        <el-scrollbar height="100%">
          <!-- tbody 交给 draggable 管理，数组顺序就是保存与执行顺序。 -->
          <table class="selected-cases-table" :aria-label="$t('uiAutomation.suite.selectedCases')">
            <colgroup>
              <col style="width: 30px" />
              <col />
              <col style="width: 48px" />
              <col style="width: 28px" />
            </colgroup>
            <thead>
              <tr>
                <th>
                  <el-checkbox
                    size="small"
                    :model-value="allSelectedCasesChecked"
                    :indeterminate="someSelectedCasesChecked"
                    :disabled="busy || !selectedTestCases.length"
                    :aria-label="$t('uiAutomation.suite.selectAllCases')"
                    @change="toggleAllSelectedCases"
                  />
                </th>
                <th>{{ $t('uiAutomation.suite.caseName') }}</th>
                <th class="selected-case-priority">{{ $t('uiAutomation.suite.priority') }}</th>
                <th class="selected-case-drag-cell" :aria-label="$t('uiAutomation.suite.dragToSort')" />
              </tr>
            </thead>
            <draggable
              v-model="selectedTestCases"
              tag="tbody"
              item-key="id"
              handle=".selected-case-drag-handle"
              :animation="160"
              :disabled="busy"
              ghost-class="selected-case-drag-ghost"
              :scroll-sensitivity="55"
              :scroll-speed="12"
              @start="emit('update:dragging', true)"
              @end="emit('update:dragging', false)"
            >
              <template #item="{ element: row }">
                <tr :data-case-id="row.id" @click="toggleSelectedCaseCheck(row)">
                  <td @click.stop>
                    <el-checkbox
                      size="small"
                      :model-value="checkedSelectedCaseIds.has(row.id)"
                      :disabled="busy"
                      :aria-label="row.name"
                      @change="toggleSelectedCaseCheck(row)"
                    />
                  </td>
                  <td>
                    <el-tooltip :content="row.name" placement="top" strategy="fixed" :show-after="300" :disabled="dragging">
                      <span class="selected-case-name">{{ row.name }}</span>
                    </el-tooltip>
                  </td>
                  <td class="selected-case-priority">
                    <el-tag size="small" :type="getPriorityTag(row.priority)">{{ getPriorityText(row.priority) }}</el-tag>
                  </td>
                  <!-- 拖拽手柄置于末列，与名称和优先级信息分开。 -->
                  <td class="selected-case-drag-cell">
                    <button
                      type="button"
                      class="selected-case-drag-handle"
                      :disabled="busy"
                      :title="$t('uiAutomation.suite.dragToSort')"
                      :aria-label="$t('uiAutomation.suite.dragToSort')"
                      @click.stop
                    ><el-icon><Rank /></el-icon></button>
                  </td>
                </tr>
              </template>
            </draggable>
          </table>
          <el-empty v-if="!selectedTestCases.length" :description="$t('uiAutomation.common.noData')" :image-size="60" />
        </el-scrollbar>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { Delete, Document, Folder, Minus, Rank, Search } from '@element-plus/icons-vue'
import draggable from 'vuedraggable'

const props = defineProps({
  modelValue: { type: Array, required: true },
  tree: { type: Array, required: true },
  loading: Boolean,
  selectedLoading: Boolean,
  saving: Boolean,
  dragging: Boolean,
  disabledReason: { type: Function, default: () => '' }
})
const emit = defineEmits(['update:modelValue', 'update:dragging'])
const { t } = useI18n()
const busy = computed(() => props.loading || props.selectedLoading || props.saving)
const selectedTestCases = computed({
  get: () => props.modelValue,
  set: rows => emit('update:modelValue', rows)
})
const testCaseTreeRef = ref(null)
const testCaseSearchText = ref('')
const treeProps = { label: 'name', children: 'children', disabled: data => Boolean(props.disabledReason(data)) }
const filterTestCaseNode = (value, data) => {
  const query = value.trim().toLowerCase()
  return !query || data.type === 'folder' || String(data.id) === query || data.name.toLowerCase().includes(query)
}

// 目录树与已选列表可能分批返回，挂载和回填时都按业务 ID 恢复勾选。
watch([testCaseTreeRef, () => props.tree, testCaseSearchText], ([tree, , query]) => {
  tree?.filter(query)
}, { flush: 'post' })
watch([testCaseTreeRef, () => props.tree, selectedTestCases], ([tree, , rows]) => {
  tree?.setCheckedKeys(rows.map(row => `case:${row.id}`))
  const selectedIds = new Set(rows.map(row => row.id))
  for (const id of checkedSelectedCaseIds.value) {
    if (!selectedIds.has(id)) checkedSelectedCaseIds.value.delete(id)
  }
}, { flush: 'post' })

const syncSelectedTestCases = () => {
  if (busy.value || props.dragging) return
  const tree = testCaseTreeRef.value
  const checked = new Map(tree.getCheckedNodes(true)
    .filter(node => node.type === 'testCase' && !props.disabledReason(node))
    .map(node => [node.id, node]))
  // 保留已排好的顺序；树中缺失或禁选的旧引用只能从右侧显式移除。
  const kept = selectedTestCases.value.filter(row => {
    const node = tree.getNode(`case:${row.id}`)
    return !node || node.disabled || checked.has(row.id)
  })
  kept.forEach(row => checked.delete(row.id))
  selectedTestCases.value = [...kept, ...checked.values()]
}

// 右侧复选框仅用于批量移除，勾选状态跟随用例而非拖动前的行号。
const checkedSelectedCaseIds = ref(new Set())
const allSelectedCasesChecked = computed(() => selectedTestCases.value.length > 0 &&
  checkedSelectedCaseIds.value.size === selectedTestCases.value.length)
const someSelectedCasesChecked = computed(() => !allSelectedCasesChecked.value && checkedSelectedCaseIds.value.size > 0)
const toggleSelectedCaseCheck = row => {
  if (busy.value || props.dragging) return
  const ids = checkedSelectedCaseIds.value
  if (ids.has(row.id)) ids.delete(row.id)
  else ids.add(row.id)
}
const toggleAllSelectedCases = checked => {
  if (busy.value || props.dragging) return
  checkedSelectedCaseIds.value = new Set(checked ? selectedTestCases.value.map(row => row.id) : [])
}
const removeCheckedTestCases = () => {
  selectedTestCases.value = selectedTestCases.value.filter(row => !checkedSelectedCaseIds.value.has(row.id))
}

const getPriorityTag = (priority) => {
  const priorityMap = {
    'high': 'danger',
    'medium': 'warning',
    'low': 'info'
  }
  return priorityMap[priority] || 'info'
}

const getPriorityText = (priority) => {
  const priorityKey = {
    'high': 'high',
    'medium': 'medium',
    'low': 'low'
  }[priority]
  return priorityKey ? t(`uiAutomation.priority.${priorityKey}`) : t('uiAutomation.status.unknown')
}

const getCaseStatusTag = (status) => {
  const statusMap = {
    'draft': 'info',
    'ready': 'primary',
    'running': 'warning',
    'passed': 'success',
    'failed': 'danger'
  }
  return statusMap[status] || 'info'
}

const getCaseStatusText = (status) => {
  const statusKey = {
    'draft': 'draft',
    'ready': 'ready',
    'running': 'running',
    'passed': 'passed',
    'failed': 'failed'
  }[status]
  return statusKey ? t(`uiAutomation.status.${statusKey}`) : t('uiAutomation.status.unknown')
}
</script>

<style scoped lang="scss">
// 限制整个弹窗的高度（包含表单和底部按钮），滚动仅发生在左右用例列表中。
:global(.ui-case-selector-dialog) {
  display: flex;
  flex-direction: column;
  height: min(80vh, 760px);
  max-height: calc(100dvh - 32px);
  overflow: hidden;
}

:global(.ui-case-selector-overlay .el-overlay-dialog) {
  overflow: hidden;
}

:global(.ui-case-selector-dialog .el-dialog__header),
:global(.ui-case-selector-dialog .el-dialog__footer) {
  flex: 0 0 auto;
}

// 提高选择器优先级，避免全局弹窗样式把内容区重新设为可滚动。
:global(.ui-case-selector-dialog.el-dialog > .el-dialog__body) {
  flex: 1;
  min-height: 0;
  overflow: hidden;
}

// 测试用例选择器样式
.test-case-selector {
  display: flex;
  gap: 16px;
  width: 100%;
  height: 100%;
  min-height: 0;
  line-height: 32px;
}

.selector-panel {
  flex: 1;
  min-width: 0;
  min-height: 0;
  border: 1px solid #dcdfe6;
  border-radius: 4px;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.panel-header {
  flex: 0 0 auto;
  background: #f5f7fa;
  padding: 8px 12px;
  border-bottom: 1px solid #dcdfe6;
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;

  h4 {
    margin: 0;
    font-size: 14px;
    color: #303133;
  }
}

.selected-panel-header {
  flex-wrap: nowrap;

  h4 {
    flex: 0 0 auto;
    white-space: nowrap;
  }
}

.panel-actions {
  display: flex;
  flex-wrap: wrap;
  padding: 4px 10px;
  background: #f5f7fa;
  border-bottom: 1px solid #dcdfe6;
}

.selected-panel-header .panel-actions {
  flex: 1;
  justify-content: flex-end;
  flex-wrap: nowrap;
  gap: 4px;
  min-width: 0;
  padding: 0;
  background: transparent;
  border: 0;
}

.selected-panel-header .panel-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

.panel-content {
  flex: 1;
  overflow: hidden;
  padding: 8px;
  min-height: 0;
}

.panel-content :deep(.el-scrollbar),
.panel-content :deep(.el-table) {
  height: 100%;
}

.panel-content :deep(.el-scrollbar__wrap) {
  // 滚到列表两端时，在列表内结束滚动手势。
  overscroll-behavior-y: contain;
}

.panel-content :deep(.el-scrollbar__view) {
  // 自定义滚动条覆盖在内容上方，给状态标签和拖拽手柄留出空隙。
  box-sizing: border-box;
  padding-right: 14px;
}

.selector-panel :deep(.el-table th.el-table__cell) {
  padding: 6px 0;
}

.tree-node-label {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  min-width: 0;

  &.is-disabled { color: var(--el-text-color-secondary); }
  small { flex-shrink: 0; }
}

.tree-node-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tree-node-label :deep(.el-tag) {
  flex: 0 0 auto;
}

.selected-cases-table {
  width: 100%;
  table-layout: fixed;
  border-collapse: separate;
  border-spacing: 0;
  font-size: 12px;
  // 避免继承表单的 32px 行高，复选框与手柄不会额外撑高列表。
  line-height: 23px;
  color: var(--el-text-color-regular);

  th, td {
    padding: 4px 5px;
    border-bottom: 1px solid var(--el-border-color-lighter);
    text-align: left;
    vertical-align: middle;
  }

  th {
    position: sticky;
    top: 0;
    z-index: 1;
    color: var(--el-text-color-secondary);
    background: var(--el-bg-color);
  }

  tbody tr {
    height: 40px;
    cursor: pointer;
  }

  tbody tr:hover {
    background: var(--el-fill-color-light);
  }

  .selected-case-priority,
  .selected-case-drag-cell {
    padding-right: 4px;
    padding-left: 4px;
    text-align: center;
    white-space: nowrap;
  }

  :deep(.el-checkbox) {
    height: 24px;
    vertical-align: middle;
  }
}

.selected-case-name {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.selected-case-drag-handle {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  padding: 0;
  border: 0;
  font-size: 12px;
  line-height: 1;
  vertical-align: middle;
  background: transparent;
  color: var(--el-text-color-secondary);
  cursor: grab;
  touch-action: none;

  &:active { cursor: grabbing; }
  &:disabled { cursor: not-allowed; opacity: 0.4; }
}

.selected-case-drag-ghost {
  background: var(--el-color-primary-light-9);
  opacity: 0.5;
}

@media (max-width: 860px) {
  .test-case-selector { flex-direction: column; }
  .selected-panel-header, .selected-panel-header .panel-actions { flex-wrap: wrap; }
}
</style>
