<template>
  <div class="execution-detail page-container">
    <el-skeleton v-if="planLoading && !testPlan.id" :rows="12" animated />
    <el-result v-else-if="planError" icon="error" :title="$t('execution.fetchDetailFailed')">
      <template #extra><el-button @click="fetchTestPlan">{{ $t('execution.retry') }}</el-button></template>
    </el-result>
    <!-- 页面头部：扁平、克制，Grafana 式仪表盘标题区 -->
    <header v-if="testPlan.id" class="plan-header">
      <div class="plan-header__title-row">
        <h1 class="plan-header__title">{{ testPlan.name }}</h1>
        <span class="status-chip" :class="headerStatusClass">
          <span class="status-chip__dot"></span>
          {{ headerStatusText }}
        </span>
        <span v-if="testPlan.version" class="version-chip">
          <el-icon class="version-chip__icon"><Stamp /></el-icon>
          {{ testPlan.version }}
        </span>
        <div class="plan-header__actions">
          <el-button :icon="Link" @click="openLinkDialog">
            {{ $t('execution.linkCases') }}
          </el-button>
        </div>
      </div>
      <div class="plan-header__meta">
        <span class="meta-item">
          <el-icon class="meta-item__icon"><FolderOpened /></el-icon>
          <template v-if="projectNames.length > 0">
            {{ projectNames.join(', ') }}
          </template>
          <template v-else>{{ $t('testcase.noProject') }}</template>
        </span>
        <span v-if="testPlan.created_at" class="meta-item meta-dim">
          {{ $t('testcase.createdAt') }} · {{ formatDate(testPlan.created_at) }}
        </span>
      </div>
    </header>

    <!-- 测试执行区 -->
    <template v-if="testPlan.test_runs && testPlan.test_runs.length > 0">
      <section v-for="run in testPlan.test_runs" :key="run.id" class="run-card">
        <!-- 模块树 + 用例列表 -->
        <div class="run-body">
          <ResizableSplitPane
            v-model="sidebarWidth"
            :min-size="200"
            :max-size="420"
            :second-min-size="520"
            storage-key="execution-module-sidebar-width">
            <template #first>
              <aside class="module-sidebar">
                <div class="sidebar-header">
                  <el-input
                    v-model="ensureUi(run).moduleSearch"
                    clearable
                    :placeholder="$t('testcase.searchModulesByNameOrId')">
                    <template #prefix><el-icon><Search /></el-icon></template>
                  </el-input>
                </div>
                <div class="collection-tree">
                  <el-skeleton
                    v-if="moduleLoading[run.project?.id] || (pages[run.id]?.state.summaryLoading && !pages[run.id]?.state.summaryLoaded)"
                    :rows="5"
                    animated />
                  <div
                    v-else-if="moduleErrors[run.project?.id] || (pages[run.id]?.state.summaryError && !pages[run.id]?.state.summaryLoaded)"
                    class="load-message">
                    {{ $t('testcase.fetchModulesFailed') }}
                    <el-button link type="primary" @click="retryModules(run)">{{ $t('execution.retry') }}</el-button>
                  </div>
                  <template v-else>
                    <div
                      class="tree-entry"
                      :class="{ active: ensureUi(run).module === '' }"
                      @click="selectModule(run, '')">
                      <el-icon><Files /></el-icon>
                      <span class="tree-entry-label">{{ $t('testcase.allCases') }}</span>
                      <span class="tree-count">{{ moduleSummaryByRun[run.id].total }}</span>
                    </div>
                    <el-tree
                      v-if="filteredModuleTree(run).length"
                      :data="filteredModuleTree(run)"
                      :props="{ label: 'name', children: 'children' }"
                      node-key="id"
                      :default-expand-all="false"
                      :default-expanded-keys="visibleExpandedModuleKeys(run)"
                      :auto-expand-parent="false"
                      :expand-on-click-node="false"
                      @node-click="node => selectModule(run, String(node.id))"
                      @node-expand="node => handleModuleExpand(run, node)"
                      @node-collapse="node => handleModuleCollapse(run, node)">
                      <template #default="{ data }">
                        <div class="tree-node" :class="{ 'is-active': ensureUi(run).module === String(data.id) }">
                          <el-icon><Folder /></el-icon>
                          <span class="node-label" :title="data.name">{{ data.name }}</span>
                          <span class="tree-count">{{ data.count }}</span>
                        </div>
                      </template>
                    </el-tree>
                    <div
                      v-if="unassignedCount(run) > 0 || ensureUi(run).module === 'none'"
                      class="tree-entry root-module-level"
                      :class="{ active: ensureUi(run).module === 'none' }"
                      @click="selectModule(run, 'none')">
                      <el-icon><FolderOpened /></el-icon>
                      <span class="tree-entry-label">{{ $t('testcase.noModule') }}</span>
                      <span class="tree-count">{{ unassignedCount(run) }}</span>
                    </div>
                  </template>
                </div>
              </aside>
            </template>
            <template #second>
              <div class="run-main">
                <div class="run-main__head">
                  <!-- 指标条位于右侧列表顶部，下方保留批量操作和筛选。 -->
                  <div class="run-metrics">
                    <span
                      v-if="pages[run.id]?.state.progressLoading && !listProgress(run)"
                      class="run-metrics__loading run-metrics__label"
                      role="status">
                      <el-icon class="is-loading" aria-hidden="true"><Loading /></el-icon>
                      {{ $t('common.loading') }}
                    </span>
                    <template v-else-if="listProgress(run)">
                      <div class="run-metrics__stat">
                        <span class="run-metrics__label">{{ $t('execution.passRate') }}</span>
                        <span class="run-metrics__value">{{ passRate(listProgress(run)) }}%</span>
                      </div>
                      <div class="run-metrics__stat">
                        <span class="run-metrics__label">{{ $t('execution.testedCount') }}</span>
                        <span class="run-metrics__value">
                          {{ listProgress(run).tested || 0 }}/{{ listProgress(run).total }}
                        </span>
                      </div>
                      <div class="run-metrics__track" :title="progressTooltip(listProgress(run))">
                        <div
                          v-for="segment in progressSegments(listProgress(run))"
                          :key="segment.key"
                          class="run-metrics__segment"
                          :class="segment.class"
                          :style="{ flexGrow: segment.value }">
                        </div>
                      </div>
                      <div class="run-metrics__legend">
                        <span class="legend legend--passed">{{ $t('execution.passed') }} {{ listProgress(run).passed }}</span>
                        <span class="legend legend--failed">{{ $t('execution.failed') }} {{ listProgress(run).failed }}</span>
                        <span class="legend legend--blocked">{{ $t('execution.blocked') }} {{ listProgress(run).blocked }}</span>
                        <span v-if="listProgress(run).skipped" class="legend legend--skipped">
                          {{ $t('execution.skipped') }} {{ listProgress(run).skipped }}
                        </span>
                        <span class="legend legend--untested">{{ $t('execution.untested') }} {{ listProgress(run).untested }}</span>
                      </div>
                    </template>
                    <span v-else class="run-metrics__label">{{ $t('execution.noData') }}</span>
                    <el-button
                      v-if="dirtyCount(run) > 0"
                      class="run-metrics__action"
                      type="primary"
                      :loading="batchRunId === run.id"
                      :disabled="executionBusy || leaving"
                      @click="saveAllInRun(run)">
                      {{ $t('execution.batchSaveAll') }} ({{ dirtyCount(run) }})
                    </el-button>
                    <div class="automation-summary">
                      <span class="automation-summary-item">
                        <el-icon class="automation-summary-icon-ui"><Monitor /></el-icon>
                        {{ $t('testcase.uiAutomationSummary', { linked: automationSummary(run).ui_linked, total: automationSummary(run).automatable_total, rate: automationSummary(run).ui_rate }) }}
                      </span>
                      <span class="automation-summary-item">
                        <el-icon class="automation-summary-icon-api"><Link /></el-icon>
                        {{ $t('testcase.apiAutomationSummary', { linked: automationSummary(run).api_linked, total: automationSummary(run).automatable_total, rate: automationSummary(run).api_rate }) }}
                      </span>
                    </div>
                  </div>
                  <div class="run-main__actions">
                    <el-button
                      :disabled="selectedCount(run) === 0"
                      @click="openAssignDialog(run)">
                      {{ $t('execution.batchAssign') }}
                    </el-button>
                    <el-button
                      :disabled="selectedCount(run) === 0"
                      @click="openStatusDialog(run)">
                      {{ $t('execution.batchChangeStatus') }}
                    </el-button>
                    <el-button
                      :disabled="selectedCount(run) === 0 || isDeleting"
                      @click="batchDeleteCases(run)">
                      {{ $t('execution.batchRemove') }}
                    </el-button>
                    <template v-if="selectedCount(run) > 0">
                      <span class="run-main__selected">
                        {{ $t('execution.selectedCount', { count: selectedCount(run) }) }}
                      </span>
                      <el-button link type="primary" @click="clearSelection(run)">
                        {{ $t('execution.clearSelection') }}
                      </el-button>
                    </template>
                  </div>
                  <div class="run-main__tools">
                    <el-input
                      v-model="ensureUi(run).search"
                      class="tool-search"
                      clearable
                      :placeholder="$t('testcase.searchPlaceholder')">
                      <template #prefix><el-icon><Search /></el-icon></template>
                    </el-input>
                    <span class="tool-label">{{ $t('execution.sortBy') }}</span>
                    <el-dropdown
                      trigger="click"
                      placement="bottom-end"
                      popper-class="execution-sort-popper"
                      @visible-change="visible => openSortRunId = visible ? run.id : null"
                      @command="value => setSortField(run, value)">
                      <el-button>
                        {{ sortFieldLabel(run) }}
                        <el-icon>
                          <ArrowUp v-if="openSortRunId === run.id" />
                          <ArrowDown v-else />
                        </el-icon>
                      </el-button>
                      <template #dropdown>
                        <el-dropdown-menu class="execution-sort-menu">
                          <el-dropdown-item
                            v-for="option in sortOptions"
                            :key="option.value"
                            :command="option.value"
                            :class="{ 'is-current-sort': ensureUi(run).sort === option.value }">
                            <span>{{ option.label }}</span>
                            <span v-if="ensureUi(run).sort === option.value" class="sort-order-actions">
                              <el-button
                                text
                                class="sort-order-action"
                                :aria-label="$t('execution.sortAscending')"
                                :class="{ 'is-active': ensureUi(run).sortOrder === 'ascending' }"
                                @click.stop="setSortOrder(run, 'ascending')">
                                <el-icon><Top /></el-icon>
                              </el-button>
                              <el-button
                                text
                                class="sort-order-action"
                                :aria-label="$t('execution.sortDescending')"
                                :class="{ 'is-active': ensureUi(run).sortOrder === 'descending' }"
                                @click.stop="setSortOrder(run, 'descending')">
                                <el-icon><Bottom /></el-icon>
                              </el-button>
                            </span>
                          </el-dropdown-item>
                        </el-dropdown-menu>
                      </template>
                    </el-dropdown>
                    <el-popover
                      v-model:visible="ensureUi(run).columnsExpanded"
                      trigger="click"
                      placement="bottom-end"
                      :width="180">
                      <template #reference>
                        <el-button :aria-expanded="ensureUi(run).columnsExpanded">
                          {{ $t('execution.displayColumns') }}
                          <el-icon><ArrowUp v-if="ensureUi(run).columnsExpanded" /><ArrowDown v-else /></el-icon>
                        </el-button>
                      </template>
                      <el-checkbox-group
                        :model-value="visibleColumns"
                        class="column-options"
                        :aria-label="$t('execution.displayColumns')"
                        @update:model-value="updateVisibleColumns">
                        <el-checkbox
                          v-for="column in columnOptions"
                          :key="column.value"
                          :value="column.value"
                          :disabled="column.required">
                          {{ column.label }}
                        </el-checkbox>
                      </el-checkbox-group>
                    </el-popover>
                    <el-button @click="ensureUi(run).filtersExpanded = !ensureUi(run).filtersExpanded">
                      {{ $t('execution.filters') }}
                      <span v-if="activeFilterCount(run)" class="filter-count">{{ activeFilterCount(run) }}</span>
                      <el-icon><ArrowUp v-if="ensureUi(run).filtersExpanded" /><ArrowDown v-else /></el-icon>
                    </el-button>
                  </div>
                  <div v-if="ensureUi(run).filtersExpanded" class="run-main__filters">
                    <div class="filter-panel__title">{{ $t('execution.filterConditions') }}</div>
                    <div class="filter-row">
                      <span class="filter-row__label">{{ $t('execution.filterExecutor') }}</span>
                      <el-select
                        v-model="ensureUi(run).executor"
                        class="filter-executor"
                        multiple
                        clearable
                        filterable
                        :placeholder="$t('execution.filterExecutorPlaceholder')">
                        <template #label="{ label, value }">
                          {{ value === currentExecutor ? currentExecutor : label }}
                        </template>
                        <el-option v-if="currentExecutor" :label="currentExecutorLabel" :value="currentExecutor">
                          <div class="filter-executor__self">
                            <span>{{ $t('common.self') }}</span>
                            <span class="filter-executor__account">{{ $t('common.currentAccount') }}</span>
                          </div>
                        </el-option>
                        <el-option v-for="name in executorOptions(run)" :key="name" :label="name" :value="name" />
                      </el-select>
                    </div>
                    <div class="filter-row">
                      <span class="filter-row__label">{{ $t('execution.executionResult') }}</span>
                      <el-checkbox-group v-model="ensureUi(run).status" class="filter-options">
                        <el-checkbox
                          v-for="option in statusFilterOptions"
                          :key="option.value"
                          :value="option.value">
                          {{ option.label }}
                        </el-checkbox>
                      </el-checkbox-group>
                    </div>
                    <div class="filter-row">
                      <span class="filter-row__label">{{ $t('testcase.priority') }}</span>
                      <el-checkbox-group v-model="ensureUi(run).priority" class="filter-options">
                        <el-checkbox
                          v-for="option in priorityOptions"
                          :key="option.value"
                          :value="option.value">
                          {{ option.label }}
                        </el-checkbox>
                      </el-checkbox-group>
                    </div>
                    <div class="filter-row">
                      <span class="filter-row__label">{{ $t('testcase.automatability') }}</span>
                      <el-checkbox-group v-model="ensureUi(run).automatability" class="filter-options">
                        <el-checkbox
                          v-for="option in automatabilityFilterOptions"
                          :key="option.value"
                          :value="option.value">
                          {{ option.label }}
                        </el-checkbox>
                      </el-checkbox-group>
                    </div>
                  </div>
                </div>

                <div class="run-main__table">
                  <el-table
                    :ref="el => setTableRef(run.id, el)"
                    v-loading="pages[run.id]?.state.loading"
                    :data="pages[run.id]?.state.rows || []"
                    height="100%"
                    style="width: 100%"
                    class="execution-table"
                    :row-class-name="rowClassName"
                    @select="(selection, row) => handleRowSelect(run, selection, row)"
                    @select-all="selection => handleSelectAll(run, selection)"
                    @row-click="(row, column, event) => openCaseExecution(run, row, column, event)"
                    :row-key="(row) => row.id">
                    <!-- 固定列标识，切换展示列时避免把不同字段的单元格按位置复用。 -->
                    <el-table-column column-key="selection" type="selection" width="30" />
                    <el-table-column column-key="id" prop="testcase_id" :label="$t('testcase.caseId')" width="60">
                      <template #default="scope">{{ scope.row.testcase?.id ?? '-' }}</template>
                    </el-table-column>
                    <el-table-column column-key="title" :label="$t('testcase.caseTitle')" min-width="200" show-overflow-tooltip>
                      <template #default="scope">
                        {{ scope.row.testcase?.title || scope.row.testcase || '-' }}
                      </template>
                    </el-table-column>
                    <el-table-column v-if="visibleColumns.includes('maintainer')" column-key="maintainer" :label="$t('testcase.maintainer')" width="100">
                      <template #default="scope">{{ scope.row.testcase?.author?.username || '-' }}</template>
                    </el-table-column>
                    <el-table-column v-if="visibleColumns.includes('priority')" column-key="priority" prop="testcase_priority" :label="$t('testcase.priority')" width="80">
                      <template #default="scope">
                        <span class="priority-tag" :class="'priority-tag--' + (scope.row.testcase?.priority || 'medium')">
                          {{ getPriorityText(scope.row.testcase?.priority) }}
                        </span>
                      </template>
                    </el-table-column>
                    <el-table-column v-if="visibleColumns.includes('automatability')" column-key="automatability" :label="$t('testcase.automatability')" width="90">
                      <template #default="scope">
                        <el-tag :type="scope.row.testcase?.automatability ? 'success' : 'info'" size="small">
                          {{ scope.row.testcase?.automatability ? $t('common.yes') : $t('common.no') }}
                        </el-tag>
                      </template>
                    </el-table-column>
                    <el-table-column v-if="visibleColumns.includes('automation')" column-key="automation" :label="$t('testcase.automation')" width="80">
                      <template #default="scope">
                        <span v-if="scope.row.testcase?.automatability" class="execution-automation-links">
                          <el-icon
                            v-for="link in (scope.row.testcase?.automation_links || [])"
                            :key="link.id"
                            :class="link.type === 'ui_test_case' ? 'automation-type-icon-ui' : 'automation-type-icon-api'">
                            <Monitor v-if="link.type === 'ui_test_case'" />
                            <Link v-else />
                          </el-icon>
                        </span>
                        <span v-else class="automation-disabled-mark" aria-label="不可自动化">×</span>
                      </template>
                    </el-table-column>
                    <el-table-column v-if="visibleColumns.includes('executed_by')" column-key="executed_by" :label="$t('execution.executedBy')" width="100">
                      <template #default="scope">{{ scope.row.executed_by?.username || '-' }}</template>
                    </el-table-column>
                    <el-table-column v-if="visibleColumns.includes('status')" column-key="status" prop="status" :label="$t('execution.executionResult')" width="100">
                      <template #default="scope">
                        <span class="case-status" :class="'case-status--' + scope.row.status">
                          <span class="case-status__dot"></span>{{ getStatusText(scope.row.status) }}
                        </span>
                      </template>
                    </el-table-column>
                    <el-table-column v-if="visibleColumns.includes('executed_at')" column-key="executed_at" prop="executed_at" :label="$t('execution.lastExecutedAt')" width="140">
                      <template #default="scope">{{ formatDate(scope.row.executed_at) }}</template>
                    </el-table-column>
                    <template #empty>
                      <div v-if="pages[run.id]?.state.error" class="table-empty">
                        {{ $t('testcase.fetchListFailed') }}
                        <el-button link type="primary" @click="retryRunList(run)">{{ $t('execution.retry') }}</el-button>
                      </div>
                      <div v-else class="table-empty">{{ $t('execution.noCasesInModule') }}</div>
                    </template>
                    <template #append>
                      <div :ref="el => setSentinel(run, el)" class="load-more-sentinel">
                        <template v-if="pages[run.id]?.state.loadingMore">
                          <el-icon class="is-loading" aria-hidden="true"><Loading /></el-icon>
                          <span>{{ $t('testcase.loadingMore') }}</span>
                        </template>
                        <el-button v-else-if="pages[run.id]?.state.error && pages[run.id]?.state.rows.length" link type="primary"
                          @click="pages[run.id].loadRows(true)">{{ $t('execution.retry') }}</el-button>
                        <span v-else-if="pages[run.id]?.state.hasMore">{{ $t('testcase.scrollToLoadMore') }}</span>
                        <span v-else-if="pages[run.id]?.state.rows.length">{{ $t('testcase.allLoaded') }}</span>
                      </div>
                    </template>
                  </el-table>
                </div>
              </div>
            </template>
          </ResizableSplitPane>
        </div>
      </section>
    </template>

    <!-- 空态 -->
    <div v-else-if="loaded && !planError" class="empty-state">
      {{ $t('execution.noRuns') }}
    </div>

    <!-- 关联用例：复用计划创建时的用例选择弹窗 -->
    <TestCaseSelectorDialog v-if="linkDialogVisible"
      v-model="linkDialogVisible"
      :projects="planProjects"
      :selected-ids="linkedCaseIds"
      :selected-cases="testPlan.testcases || []"
      @confirm="confirmLinkCases" />

    <!-- 批量更改执行人 -->
    <el-dialog
      :title="$t('execution.batchAssign')"
      v-model="assignDialogVisible"
      width="420px"
      align-center>
      <div class="batch-dialog-body">
        <p class="batch-dialog-hint">
          {{ $t('testcase.batchUpdateScope', { count: batchSelectionCount }) }}
        </p>
        <UserSelect
          v-model="assignUserId"
          clearable
          :options="memberOptions"
          :loading="membersLoading"
          :placeholder="$t('execution.selectExecutor')"
          style="width: 100%" />
      </div>
      <template #footer>
        <el-button @click="assignDialogVisible = false">{{ $t('common.cancel') }}</el-button>
        <el-button type="primary" :loading="batchOperating" :disabled="!assignUserId" @click="confirmAssign">
          {{ $t('common.confirm') }}
        </el-button>
      </template>
    </el-dialog>

    <!-- 批量更改执行结果 -->
    <el-dialog
      :title="$t('execution.batchChangeStatus')"
      v-model="statusDialogVisible"
      width="420px"
      align-center>
      <div class="batch-dialog-body">
        <p class="batch-dialog-hint">
          {{ $t('testcase.batchUpdateScope', { count: batchSelectionCount }) }}
        </p>
        <el-select
          v-model="batchStatus"
          :placeholder="$t('execution.selectResult')"
          style="width: 100%">
          <el-option
            v-for="option in statusOptions"
            :key="option.value"
            :label="option.label"
            :value="option.value" />
        </el-select>
      </div>
      <template #footer>
        <el-button @click="statusDialogVisible = false">{{ $t('common.cancel') }}</el-button>
        <el-button type="primary" :loading="batchOperating" @click="confirmBatchStatus">
          {{ $t('common.confirm') }}
        </el-button>
      </template>
    </el-dialog>

    <!-- 历史记录对话框 -->
    <el-dialog
      :title="$t('execution.executionHistory')"
      v-model="historyDialogVisible"
      width="80%"
      align-center>
      <el-table :data="currentCaseHistory" style="width: 100%">
        <el-table-column prop="status" :label="$t('execution.status')" width="100">
          <template #default="scope">
            <el-tag :type="getStatusType(scope.row.status)">
              {{ getStatusText(scope.row.status) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="comments" :label="$t('testcase.notes')" show-overflow-tooltip />
        <el-table-column prop="executed_by.username" :label="$t('execution.executedBy')" width="120" />
        <el-table-column prop="executed_at" :label="$t('execution.executedAt')" width="180">
          <template #default="scope">
            {{ formatDate(scope.row.executed_at) }}
          </template>
        </el-table-column>
      </el-table>
    </el-dialog>

    <el-dialog
      v-model="caseExecutionDialogVisible"
      :title="$t('execution.caseExecutionDetail')"
      fullscreen
      append-to-body
      :show-close="false"
      :before-close="closeCaseExecution"
      modal-class="case-execution-overlay"
      class="case-execution-dialog"
      :close-on-click-modal="false">
      <template #header>
        <div class="case-dialog-header">
          <div class="case-dialog-heading">
            <el-button :icon="Back" :disabled="executionBusy || leaving" @click="closeCaseExecution()">
              {{ $t('execution.backToList') }}
            </el-button>
            <span class="case-dialog-plan" :title="testPlan.name">{{ $t('execution.testPlan') }}：{{ testPlan.name }}</span>
          </div>
          <div v-if="currentCase" class="case-dialog-toolbar">
            <el-button
              class="case-nav-button"
              :icon="ArrowUp"
              :aria-label="$t('testcase.previousCase')"
              :disabled="currentCaseIndex <= 0 || executionBusy || leaving || caseDetailLoading"
              @click="navigateCase(-1)" />
            <span class="case-dialog-count" :style="{ minWidth: `${String(dialogCases.length).length * 2 + 3}ch` }">
              {{ displayedCasePosition }} / {{ dialogCases.length }}
            </span>
            <el-button
              class="case-nav-button"
              :icon="ArrowDown"
              :aria-label="$t('testcase.nextCase')"
              :disabled="currentCaseIndex >= dialogCases.length - 1 || executionBusy || leaving || caseDetailLoading"
              @click="navigateCase(1)" />
            <el-divider direction="vertical" />
            <el-button
              type="primary"
              :loading="savingId === currentCase?.id"
              :disabled="caseSaveDisabled"
              @click="saveCurrentCase">
              {{ $t('common.save') }}
            </el-button>
            <el-button
              type="primary"
              :loading="savingId === currentCase?.id"
              :disabled="caseSaveDisabled"
              @click="saveCurrentAndNext">
              {{ $t('execution.saveAndNext') }}
            </el-button>
          </div>
        </div>
      </template>
      <div
        :aria-busy="caseDetailLoading"
        class="case-execution-content">
        <!-- 快速切换不显示遮罩；慢请求只提示加载，保留原面板样式和布局。 -->
        <div v-if="caseLoadingIndicator" class="case-detail-loading" role="status">
          <el-icon class="is-loading" aria-hidden="true"><Loading /></el-icon>
          {{ $t('common.loading') }}
        </div>
        <div v-if="caseDetailError" class="case-detail-error load-message" role="alert">
          {{ $t('testcase.fetchDetailFailed') }}
          <el-button @click="loadCurrentCaseDetail">{{ $t('execution.retry') }}</el-button>
        </div>
        <div v-if="displayedCase" :inert="caseContentBlocked" class="case-execution-layout">
          <section ref="caseInformationPanel" class="case-information">
            <TestCaseDetailPanel :test-case="displayedCase.testcase">
              <template #actions>
                <el-button link type="primary" :icon="EditPen" :disabled="caseContentDisabled" @click="openCaseEditDialog(displayedCase)">
                  {{ $t('testcase.edit') }}
                </el-button>
                <el-button link type="primary" :icon="Clock" :disabled="caseContentDisabled" @click="viewCaseHistory(displayedCase)">
                  {{ $t('execution.viewHistory') }}
                </el-button>
              </template>
              <template #steps>
                <ExecutionStepResults
                  v-model="displayedCase.step_results" :steps="displayedCase.testcase.steps || []"
                  :disabled="caseContentDisabled" @status-change="preselectCaseStatus" />
              </template>
            </TestCaseDetailPanel>
          </section>
          <aside ref="caseResultPanel" class="case-result-panel">
            <h3>{{ $t('execution.executionResult') }}</h3>
            <el-radio-group v-model="displayedCase.status" :disabled="caseContentDisabled" class="result-status-group">
              <el-radio-button value="passed" class="result-option--passed">{{ $t('execution.passed') }}</el-radio-button>
              <el-radio-button value="failed" class="result-option--failed">{{ $t('execution.failed') }}</el-radio-button>
              <el-radio-button value="blocked" class="result-option--blocked">{{ $t('execution.blocked') }}</el-radio-button>
              <el-radio-button value="skipped" class="result-option--skipped">{{ $t('execution.skipped') }}</el-radio-button>
            </el-radio-group>
            <div class="result-field">
              <label>{{ $t('execution.actualResult') }}</label>
              <el-input v-model="displayedCase.actual_result" :disabled="caseContentDisabled" type="textarea" :rows="6" resize="vertical" />
            </div>
            <div class="result-field">
              <label>{{ $t('testcase.notes') }}</label>
              <el-input v-model="displayedCase.comments" :disabled="caseContentDisabled" type="textarea" :rows="5" resize="vertical" :placeholder="$t('execution.commentsPlaceholder')" />
            </div>
            <div class="last-execution-meta">
              <div><span>{{ $t('execution.lastExecutedAt') }}</span>{{ formatDate(displayedCase.executed_at) }}</div>
              <div><span>{{ $t('execution.executedBy') }}</span>{{ displayedCase.executed_by?.username || '-' }}</div>
            </div>
          </aside>
        </div>
      </div>
    </el-dialog>

    <!-- 用例执行详情里直接编辑用例：复用新建/编辑的公共弹窗组件 -->
    <TestCaseFormDialog v-if="editCaseDialogVisible"
      v-model="editCaseDialogVisible"
      :test-case-id="editingCaseId"
      @saved="onCaseEdited"
    />
  </div>
</template>

<script setup>
import { ref, reactive, shallowReactive, computed, nextTick, onMounted, onUnmounted, watch, defineAsyncComponent } from 'vue'
import { useRoute, onBeforeRouteLeave, onBeforeRouteUpdate } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  Clock, Stamp, Folder, Files, FolderOpened, Search, Link, Monitor, ArrowUp, ArrowDown,
  Top, Bottom, EditPen, Loading, Back
} from '@element-plus/icons-vue'
import ResizableSplitPane from '@/components/ResizableSplitPane.vue'
import TestCaseDetailPanel from '@/components/testcases/TestCaseDetailPanel.vue'
import ExecutionStepResults from '@/components/executions/ExecutionStepResults.vue'
// 首屏不加载关联/编辑弹窗及其编辑器依赖。
const TestCaseSelectorDialog = defineAsyncComponent(() => import('@/components/testcases/TestCaseSelectorDialog.vue'))
const TestCaseFormDialog = defineAsyncComponent(() => import('@/components/testcases/TestCaseFormDialog.vue'))
import { useUserStore } from '@/stores/user'
import api from '@/utils/api'
import UserSelect from '@/components/UserSelect.vue'
import { useExecutionRunPage } from '@/utils/executionRunPage.mjs'
import { caseResultState, stepResultState, hasCaseChanges, changedStepResults, executionSavePayload,
  suggestedCaseStatus, resolveExecutionDrafts } from '@/utils/executionResults.mjs'

const { t } = useI18n()
const userStore = useUserStore()

const route = useRoute()
const testPlan = ref({})
const historyDialogVisible = ref(false)
const currentCaseHistory = ref([])
const caseExecutionDialogVisible = ref(false)
// 执行详情弹窗内直接编辑用例
const editCaseDialogVisible = ref(false)
const editingCaseId = ref(null)
const currentCaseIndex = ref(-1)
const isDeleting = ref(false)
const loaded = ref(false)
const planLoading = ref(true)
const planError = ref(false)
const caseDetailLoading = ref(false)
const caseDetailError = ref(false)
const caseLoadingIndicator = ref(false)
const pages = shallowReactive({})
const moduleLoading = reactive({})
const moduleErrors = reactive({})
const rowCache = new Map()
// 当前用例与相邻预加载共用请求；失效后的旧响应不得回写缓存或覆盖执行草稿。
const createExecutionCaseDetails = ({ fetchDetail, mergeDetail }) => {
  const loaded = new Map()
  const pending = new Map()

  const load = (run, id) => {
    if (loaded.has(id)) return Promise.resolve(loaded.get(id))
    if (pending.has(id)) return pending.get(id)
    const request = Promise.resolve().then(() => fetchDetail(id)).then(data => {
      if (pending.get(id) !== request) return null
      const row = mergeDetail(run, data)
      loaded.set(id, row)
      return row
    }).finally(() => {
      if (pending.get(id) === request) pending.delete(id)
    })
    pending.set(id, request)
    return request
  }

  return {
    load,
    get: id => loaded.get(id),
    invalidate: id => { loaded.delete(id); pending.delete(id) },
    cancelPending: () => pending.clear(),
    clear: () => { loaded.clear(); pending.clear() }
  }
}
const caseDetails = createExecutionCaseDetails({
  fetchDetail: async id => (await api.get(`/executions/run_cases/${id}/`)).data,
  mergeDetail: (run, data) => mergeRunRow(run, data)
})
const pageStops = []
const sentinelObservers = new Map()
let planGeneration = 0
let disposed = false
const sidebarWidth = ref(260)

// 每个 run 独立保存模块选择、展开路径和当前筛选状态；筛选初始值来自计划间共用的缓存。
const uiState = reactive({})
// 计划详情中的用例筛选按用户共用一份缓存，不按测试计划或运行记录区分。
const EXECUTION_FILTER_STORAGE_KEY = 'execution-case-filters'
const getExecutionFilterStorageKey = () => {
  let userId = userStore.user?.id
  if (!userId) {
    try { userId = JSON.parse(localStorage.getItem('user') || '{}').id } catch { /* 使用匿名缓存 */ }
  }
  return `${EXECUTION_FILTER_STORAGE_KEY}:${userId || 'anonymous'}`
}
const normalizeExecutionFilters = saved => ({
  search: typeof saved?.search === 'string' ? saved.search : '',
  status: Array.isArray(saved?.status) ? [...saved.status] : [],
  executor: Array.isArray(saved?.executor) ? [...saved.executor] : [],
  priority: Array.isArray(saved?.priority) ? [...saved.priority] : [],
  automatability: Array.isArray(saved?.automatability) ? [...saved.automatability] : []
})
const restoreExecutionFilters = () => {
  try {
    return normalizeExecutionFilters(JSON.parse(localStorage.getItem(getExecutionFilterStorageKey()) || 'null'))
  } catch (error) {
    console.warn('读取测试计划用例筛选失败:', error)
    return normalizeExecutionFilters(null)
  }
}
const sharedExecutionFilters = ref(restoreExecutionFilters())
const executionFilterWatchStops = new Map()
const saveExecutionFilters = filters => {
  sharedExecutionFilters.value = normalizeExecutionFilters(filters)
  try {
    localStorage.setItem(getExecutionFilterStorageKey(), JSON.stringify(sharedExecutionFilters.value))
  } catch (error) {
    console.warn('保存测试计划用例筛选失败:', error)
  }
}
// 排序按钮使用默认样式，仅根据菜单展开状态切换箭头，与展示列、筛选按钮保持一致。
const openSortRunId = ref(null)
// 项目模块树缓存：projectId -> 模块树
const moduleTreeByProject = ref({})
// 每个 run 的表格实例，用于清空选择
const tableRefs = {}

// 批量操作（更改执行人 / 更改执行结果）
const batchRun = ref(null)
const assignDialogVisible = ref(false)
const assignUserId = ref(null)
const memberOptions = ref([])
const membersLoading = ref(false)
const statusDialogVisible = ref(false)
const batchStatus = ref('passed')
const batchOperating = ref(false)
const statusOptions = computed(() => [
  { value: 'passed', label: t('execution.passed') },
  { value: 'failed', label: t('execution.failed') },
  { value: 'blocked', label: t('execution.blocked') },
  { value: 'skipped', label: t('execution.skipped') },
  { value: 'untested', label: t('execution.untested') }
])
const priorityOptions = computed(() => [
  { value: 'critical', label: t('testcase.critical') },
  { value: 'high', label: t('testcase.high') },
  { value: 'medium', label: t('testcase.medium') },
  { value: 'low', label: t('testcase.low') }
])
// 筛选面板按“未执行 → 通过 → 失败 → 阻塞 → 跳过”的顺序展示。
const statusFilterOptions = computed(() => [
  { value: 'untested', label: t('execution.untested') },
  { value: 'passed', label: t('execution.passed') },
  { value: 'failed', label: t('execution.failed') },
  { value: 'blocked', label: t('execution.blocked') },
  { value: 'skipped', label: t('execution.skipped') }
])
const automatabilityFilterOptions = computed(() => [
  { value: 'true', label: t('common.yes') },
  { value: 'false', label: t('common.no') }
])
const sortOptions = computed(() => [
  { value: 'id', label: t('testcase.caseId') },
  { value: 'priority', label: t('testcase.priority') },
  { value: 'executed_by', label: t('execution.sortExecutor') },
  { value: 'status', label: t('execution.sortStatus') },
  { value: 'executed_at', label: t('execution.sortExecutedAt') }
])
// 展示列选项与表格顺序保持一致，ID 和标题为不可隐藏的必选列。
const columnOptions = computed(() => [
  { value: 'id', label: t('testcase.caseId'), required: true },
  { value: 'title', label: t('testcase.caseTitle'), required: true },
  { value: 'maintainer', label: t('testcase.maintainer') },
  { value: 'priority', label: t('testcase.priority') },
  { value: 'automatability', label: t('testcase.automatability') },
  { value: 'automation', label: t('testcase.automation') },
  { value: 'executed_by', label: t('execution.executedBy') },
  { value: 'status', label: t('execution.executionResult') },
  { value: 'executed_at', label: t('execution.lastExecutedAt') }
])
// 同一用户的所有计划共用展示偏好，首次渲染前恢复，避免先展示全部列再收起。
const columnsStorageKey = computed(() => `execution-display-columns:${userStore.user?.id || 'anonymous'}`)
const normalizeVisibleColumns = saved => columnOptions.value
  .filter(column => column.required || !Array.isArray(saved) || saved.includes(column.value))
  .map(column => column.value)
const restoreVisibleColumns = () => {
  try {
    return normalizeVisibleColumns(JSON.parse(localStorage.getItem(columnsStorageKey.value) || 'null'))
  } catch (error) {
    console.warn('读取测试计划展示列失败:', error)
    return normalizeVisibleColumns(null)
  }
}
const visibleColumns = ref(restoreVisibleColumns())
const updateVisibleColumns = columns => {
  // 仅保存稳定的列标识；恢复时过滤过期值，并始终补齐 ID、标题。
  visibleColumns.value = normalizeVisibleColumns(columns)
  try {
    localStorage.setItem(columnsStorageKey.value, JSON.stringify(visibleColumns.value))
  } catch (error) {
    console.warn('保存测试计划展示列失败:', error)
  }
}
watch(columnsStorageKey, () => { visibleColumns.value = restoreVisibleColumns() })
watch(visibleColumns, async () => {
  // 等待列注册/移除完成后立即重算宽度，避免表格默认延迟布局造成表头、内容跳动。
  await nextTick()
  Object.values(tableRefs).forEach(table => table.doLayout())
}, { flush: 'post' })
const batchSelectionCount = computed(() => pages[batchRun.value?.id]?.selectedCount || 0)

// 关联用例
const linkDialogVisible = ref(false)
const linkSaving = ref(false)
// 计划绑定项目：[{ id, name }]，详情接口直接给，无需从 runs / testcases 里拼
const planProjects = computed(() => testPlan.value.projects || [])
const projectNames = computed(() => planProjects.value.map(project => project.name))
// 关联弹窗打开时读取完整 ID，不能只使用当前已加载的页。
const linkedCaseIds = ref([])

// 仅在页面内保存比较基线；步骤不写数据库快照或历史。
const savedState = ref({})
const savedSteps = ref({})
const leaving = ref(false)
// 单行保存中的用例 id；批量保存中的 run.id
const savingId = ref(null)
const batchRunId = ref(null)
const executionBusy = computed(() => savingId.value !== null || batchRunId.value !== null || batchOperating.value)

// 执行详情弹窗的导航列表：打开弹窗时按当前表格的筛选/排序结果快照，
// 之后不再随筛选条件变化（否则弹窗内改执行结果会让当前用例从列表里消失）
const dialogCases = ref([])
const currentCase = computed(() => dialogCases.value[currentCaseIndex.value]?.runCase || null)
const currentRun = computed(() => dialogCases.value[currentCaseIndex.value]?.run || null)
// 加载下一条时保留已展示的用例，详情返回后再一次性更新，避免骨架屏反复卸载左右面板。
const displayedCase = ref(null)
const caseInformationPanel = ref(null)
const caseResultPanel = ref(null)
const caseContentDisabled = computed(() => executionBusy.value || leaving.value)
// 加载期间用 inert 阻止鼠标和键盘修改旧用例，避免反复切换 disabled 导致所有控件变灰闪烁。
const caseContentBlocked = computed(() =>
  caseDetailLoading.value || caseDetailError.value || displayedCase.value !== currentCase.value)
const displayedCasePosition = computed(() => displayedCase.value
  ? dialogCases.value.findIndex(entry => entry.runCase.id === displayedCase.value.id) + 1
  : currentCaseIndex.value + 1)
let caseLoadingTimer = null
watch(caseDetailLoading, (loading, _, onCleanup) => {
  caseLoadingIndicator.value = false
  if (loading) {
    caseLoadingTimer = setTimeout(() => { caseLoadingIndicator.value = true }, 200)
    onCleanup(() => clearTimeout(caseLoadingTimer))
  }
}, { flush: 'sync' })
// 保留面板节点后，仅在新用例展示完成时重置滚动，加载过程中不移动旧内容。
watch(() => displayedCase.value?.id, () => {
  if (caseInformationPanel.value) caseInformationPanel.value.scrollTop = 0
  if (caseResultPanel.value) caseResultPanel.value.scrollTop = 0
}, { flush: 'post' })

// 页面头部的整体状态：聚合所有 run 的进度
const overallProgress = computed(() => {
  const agg = { total: 0, passed: 0, failed: 0, blocked: 0, skipped: 0, untested: 0, tested: 0, progress: 0 }
  for (const run of testPlan.value.test_runs || []) {
    const p = run.progress || {}
    agg.total += p.total || 0
    agg.passed += p.passed || 0
    agg.failed += p.failed || 0
    agg.blocked += p.blocked || 0
    agg.skipped += p.skipped || 0
    agg.untested += p.untested || 0
  }
  agg.tested = agg.passed + agg.failed + agg.blocked + agg.skipped
  agg.progress = agg.total > 0 ? Math.round((agg.tested / agg.total) * 1000) / 10 : 0
  return agg
})

// 通过率：已执行用例中通过的比例
const passRate = (progress) => {
  const tested = (progress?.passed || 0) + (progress?.failed || 0) +
    (progress?.blocked || 0) + (progress?.skipped || 0)
  if (!tested) return 0
  return Math.round(((progress.passed || 0) / tested) * 1000) / 10
}

// 进度条分段：按执行结果占比着色（通过/失败/阻塞/跳过/未测试）
const PROGRESS_SEGMENTS = [
  { key: 'passed', class: 'seg--passed' },
  { key: 'failed', class: 'seg--failed' },
  { key: 'blocked', class: 'seg--blocked' },
  { key: 'skipped', class: 'seg--skipped' },
  { key: 'untested', class: 'seg--untested' }
]

const progressSegments = (progress) => {
  if (!progress || !progress.total) return []
  return PROGRESS_SEGMENTS
    .map(segment => ({ ...segment, value: progress[segment.key] || 0 }))
    .filter(segment => segment.value > 0)
}

const progressTooltip = (progress) => {
  if (!progress || !progress.total) return ''
  return PROGRESS_SEGMENTS
    .filter(segment => (progress[segment.key] || 0) > 0)
    .map(segment => `${t(`execution.${segment.key}`)} ${progress[segment.key]}`)
    .join(' · ')
}

// —— 模块树：以 run 内用例的实际归属构建，只保留有数据的模块 ——
const initRunUi = () => {
  for (const run of testPlan.value.test_runs || []) {
    run.run_cases = []
    const page = useExecutionRunPage({ run, ui: ensureUi(run), get: api.get,
      getModules: () => moduleTreeByProject.value[run.project?.id] || [],
      mergeRow: row => mergeRunRow(run, row), isDirty: isCaseDirty })
    pages[run.id] = page
    pageStops.push(watch(() => [page.state.rows, page.state.allSelected,
      [...page.state.selectedIds], [...page.state.excludedIds]], () => syncTableSelection(run), { flush: 'post' }))
    pageStops.push(watch(() => page.state.rows, () => {
      nextTick(() => observeSentinel(run))
    }, { flush: 'post' }))
  }
}

const watchExecutionFilters = run => {
  if (executionFilterWatchStops.has(run.id)) return
  executionFilterWatchStops.set(run.id, watch(
    () => ({
      search: uiState[run.id].search,
      status: [...uiState[run.id].status],
      executor: [...uiState[run.id].executor],
      priority: [...uiState[run.id].priority],
      automatability: [...uiState[run.id].automatability]
    }),
    saveExecutionFilters,
    { deep: true }
  ))
}

const ensureUi = (run) => {
  if (!uiState[run.id]) {
    const savedFilters = sharedExecutionFilters.value
    uiState[run.id] = {
      module: '', moduleSearch: '', search: savedFilters.search,
      status: [...savedFilters.status], executor: [...savedFilters.executor],
      priority: [...savedFilters.priority], automatability: [...savedFilters.automatability],
      filtersExpanded: false, columnsExpanded: false, sort: 'id', sortOrder: 'ascending', expandedModuleKeys: []
    }
  }
  watchExecutionFilters(run)
  return uiState[run.id]
}

const selectModule = (run, moduleId) => {
  ensureUi(run).module = moduleId
}

const handleModuleExpand = (run, module) => {
  const ui = ensureUi(run)
  // 搜索期间的展开/折叠只作用于搜索结果，清空搜索后恢复原有路径。
  if (ui.moduleSearch.trim()) return
  if (!ui.expandedModuleKeys.includes(module.id)) {
    ui.expandedModuleKeys = [...ui.expandedModuleKeys, module.id]
  }
}

const handleModuleCollapse = (run, module) => {
  const ui = ensureUi(run)
  if (ui.moduleSearch.trim()) return
  // 与用例页一致，折叠父模块时一并移除后代的展开记录。
  const collapsedIds = new Set()
  const collectDescendantIds = node => {
    collapsedIds.add(node.id)
    ;(node.children || []).forEach(collectDescendantIds)
  }
  collectDescendantIds(module)
  ui.expandedModuleKeys = ui.expandedModuleKeys.filter(id => !collapsedIds.has(id))
}

const setTableRef = (runId, el) => {
  if (el) tableRefs[runId] = el
  else delete tableRefs[runId]
}

// 统计来自各自的响应缓存，模板多次读取不会重新遍历用例。
const moduleSummaryByRun = computed(() => Object.fromEntries(
  Object.entries(pages).map(([id, page]) => [id, page.state.summary])
))
const filteredModuleTree = run => pages[run.id]?.filteredTree || []
const visibleExpandedModuleKeys = run => pages[run.id]?.expandedKeys || []
const unassignedCount = run => pages[run.id]?.state.summary.unassigned || 0
const listProgress = run => pages[run.id]?.listProgress
const automationSummary = run => pages[run.id].state.automation
// 即使尚无当前用户的执行记录，也可按其用户名筛选；已出现的用户名由置顶项替代。
const currentExecutor = computed(() => userStore.user?.username || '')
const executorOptions = run => pages[run.id].state.summary.executor_options.filter(name => name !== currentExecutor.value)
const currentExecutorLabel = computed(() => `${currentExecutor.value} ${t('common.self')} ${t('common.currentAccount')}`)

// —— 关联用例：复用用例选择弹窗，保存后同步各项目的执行记录 ——
const openLinkDialog = async () => {
  if (!await confirmUnsaved()) return
  if (!planProjects.value.length) {
    ElMessage.warning(t('execution.linkNoProject'))
    return
  }
  try {
    const { data } = await api.get(`/executions/plans/${route.params.id}/testcase_ids/`)
    linkedCaseIds.value = data
    linkDialogVisible.value = true
  } catch { ElMessage.error(t('testcase.fetchListFailed')) }
}

const confirmLinkCases = async (testcaseIds) => {
  linkSaving.value = true
  try {
    await api.post(`/executions/plans/${route.params.id}/link_testcases/`, {
      testcases: testcaseIds
    })
    linkDialogVisible.value = false
    await refreshPlan()
    ElMessage.success(t('execution.linkCasesSuccess'))
  } catch (error) {
    ElMessage.error(error.response?.data?.error || t('execution.linkCasesFailed'))
  } finally {
    linkSaving.value = false
  }
}

const setSortOrder = (run, order) => {
  ensureUi(run).sortOrder = order
}

const setSortField = (run, field) => {
  ensureUi(run).sort = field
}

const sortFieldLabel = run => sortOptions.value.find(option => option.value === ensureUi(run).sort)?.label || t('testcase.caseId')

const activeFilterCount = run => {
  const ui = ensureUi(run)
  return [ui.executor.length, ui.status.length, ui.priority.length, ui.automatability.length].filter(Boolean).length
}

// 分别保留用例和步骤草稿；分页响应没有步骤字段时不改变步骤基线。
const mergeRunRow = (run, incoming) => {
  let row = rowCache.get(incoming.id)
  const keepCase = row && isCaseDirty(row)
  const keepSteps = row && isStepDirty(row)
  if (!row) {
    row = reactive(incoming)
    rowCache.set(row.id, row)
    run.run_cases.push(row)
  } else {
    const draft = keepCase ? caseResultState(row) : {}
    const steps = keepSteps ? { step_results: row.step_results } : {}
    const testcase = { ...row.testcase, ...incoming.testcase }
    Object.assign(row, incoming, { testcase }, draft, steps)
  }
  if (!keepCase) savedState.value[row.id] = caseResultState(row)
  if ('step_results' in incoming && !keepSteps) savedSteps.value[row.id] = stepResultState(row)
  return row
}
const disposePages = () => {
  pageStops.splice(0).forEach(stop => stop())
  executionFilterWatchStops.forEach(stop => stop())
  executionFilterWatchStops.clear()
  Object.values(pages).forEach(page => page.dispose())
  Object.keys(pages).forEach(id => delete pages[id])
  sentinelObservers.forEach(({ observer }) => observer.disconnect())
  sentinelObservers.clear()
}
const refreshPlan = async () => {
  const generation = ++planGeneration
  // 新计划请求发起时立即失效旧预加载，避免等待概览响应期间回写旧运行记录。
  caseDetails.clear()
  const { data } = await api.get(`/executions/plans/${route.params.id}/`, { params: { overview: 'true' } })
  if (disposed || generation !== planGeneration) return
  disposePages()
  rowCache.clear()
  savedState.value = {}
  savedSteps.value = {}
  testPlan.value = data
  initRunUi()
  // 主体先显示，项目目录各自返回后立即更新，不等待最慢的项目。
  const ids = [...new Set(data.test_runs.map(run => run.project?.id).filter(Boolean))]
  ids.forEach(id => loadModuleTree(id, generation))
}
const fetchTestPlan = async () => {
  const generation = planGeneration + 1
  planLoading.value = true
  planError.value = false
  try { await refreshPlan() }
  catch { if (!disposed && generation === planGeneration) planError.value = true }
  finally {
    if (!disposed && generation === planGeneration) { planLoading.value = false; loaded.value = true }
  }
}
const loadModuleTree = async (projectId, generation = planGeneration) => {
  moduleLoading[projectId] = true
  moduleErrors[projectId] = false
  try {
    const { data } = await api.get('/testcases/modules/', { params: { project: projectId, include_counts: 'false' } })
    if (!disposed && generation === planGeneration) moduleTreeByProject.value[projectId] = data
  } catch {
    if (!disposed && generation === planGeneration) moduleErrors[projectId] = true
  } finally {
    if (!disposed && generation === planGeneration) moduleLoading[projectId] = false
  }
}
const retryModules = run => {
  if (moduleErrors[run.project?.id]) loadModuleTree(run.project.id)
  if (pages[run.id].state.summaryError) pages[run.id].loadSummary()
}

// 列表批量保存只关注用例级改动，单条保存和站内离开检查两种草稿。
const isCaseDirty = row => hasCaseChanges(row, row && savedState.value[row.id])
const isStepDirty = row => Boolean(row && changedStepResults(row, savedSteps.value[row.id]).length)
const isRowDirty = row => isCaseDirty(row) || isStepDirty(row)
// 两个保存入口使用同一条件；只查看用例时不能触发保存或保存后切换。
const caseSaveDisabled = computed(() => caseDetailLoading.value || caseDetailError.value ||
  executionBusy.value || leaving.value || !isRowDirty(currentCase.value))
const dirtyCount = run => pages[run.id]?.dirtyRows.length || 0
const rowClassName = ({ row }) => (isRowDirty(row) ? 'row-dirty' : '')
const preselectCaseStatus = results => {
  const status = suggestedCaseStatus(results)
  if (status && currentCase.value) currentCase.value.status = status
}

const saveRunCase = async (runCase, run, { includeSteps = true, refresh = true, notify = true } = {}) => {
  if (!runCase || savingId.value !== null) return false
  const payload = executionSavePayload(runCase, savedState.value[runCase.id], savedSteps.value[runCase.id], { includeSteps })
  if (!payload) return true
  savingId.value = runCase.id
  try {
    const { data } = await api.patch(`/executions/run_cases/${runCase.id}/update_status/`, payload)
    if (includeSteps) {
      Object.assign(runCase, data)
      savedSteps.value[runCase.id] = stepResultState(runCase)
    } else {
      // 批量保存响应含已落库步骤，不能用它覆盖本地尚未保存的步骤内容。
      Object.assign(runCase, caseResultState(data), { executed_at: data.executed_at, executed_by: data.executed_by })
    }
    savedState.value[runCase.id] = caseResultState(data)
    if (refresh && run) await pages[run.id]?.reload()
    if (notify) ElMessage.success(t('execution.statusUpdateSuccess'))
    return true
  } catch (error) {
    ElMessage.error(error.response?.data?.error || t('execution.statusUpdateFailed'))
    return false
  } finally {
    savingId.value = null
  }
}

const saveAllInRun = async run => {
  if (executionBusy.value || leaving.value) return
  const dirty = [...pages[run.id].dirtyRows]
  if (!dirty.length) return
  batchRunId.value = run.id
  let ok = 0
  try {
    for (const row of dirty) {
      if (await saveRunCase(row, run, { includeSteps: false, refresh: false, notify: false })) ok++
    }
    await pages[run.id]?.reload()
    const fail = dirty.length - ok
    if (fail) ElMessage.warning(t('execution.batchSavePartialSuccess', { successCount: ok, failCount: fail }))
    else ElMessage.success(t('execution.batchSaveSuccess', { count: ok }))
  } finally { batchRunId.value = null }
}

const discardDraft = row => {
  Object.assign(row, savedState.value[row.id])
  row.step_results = stepResultState({ ...row, step_results: savedSteps.value[row.id] || [] })
}
const confirmUnsaved = async (rows = [...rowCache.values()]) => {
  if (executionBusy.value || leaving.value) return false
  // 纯浏览切换直接通过，避免无草稿时也短暂禁用整个详情面板。
  if (!rows.some(isRowDirty)) return true
  leaving.value = true
  try {
    return await resolveExecutionDrafts({
      rows, isDirty: isRowDirty, discard: discardDraft,
      ask: async () => {
        try {
          await ElMessageBox.confirm(t('execution.unsavedMessage'), t('execution.unsavedTitle'), {
            confirmButtonText: t('execution.saveYes'), cancelButtonText: t('execution.saveNo'),
            distinguishCancelAndClose: true, closeOnClickModal: false
          })
          return 'save'
        } catch (action) { return action === 'cancel' ? 'discard' : 'stay' }
      },
      save: row => saveRunCase(row, testPlan.value.test_runs?.find(run => run.run_cases.includes(row)), { notify: false })
    })
  } finally { leaving.value = false }
}
const closeCaseExecution = async done => {
  if (!await confirmUnsaved()) return
  if (typeof done === 'function') done()
  else caseExecutionDialogVisible.value = false
}
const retryRunList = async run => {
  if (await confirmUnsaved(run.run_cases)) await pages[run.id].reload()
}

// 只拦截站内导航，不注册 beforeunload，浏览器刷新和关闭不提示。
onBeforeRouteLeave(() => confirmUnsaved())
onBeforeRouteUpdate((to, from) => to.params.id === from.params.id ? true : confirmUnsaved())

const openCaseEditDialog = runCase => {
  const caseId = runCase?.testcase?.id
  if (!caseId) return
  editingCaseId.value = caseId
  editCaseDialogVisible.value = true
}

// 用例保存成功后只同步用例展示字段：不能刷新整个计划，
// 否则执行弹窗中尚未提交的状态 / 实际结果 / 备注会被冲掉。
const onCaseEdited = async detail => {
  if (!detail?.id) return
  const patch = {
    title: detail.title,
    description: detail.description,
    notes: detail.notes,
    preconditions: detail.preconditions,
    steps: detail.steps || [],
    priority: detail.priority,
    test_type: detail.test_type,
    automatability: detail.automatability,
    author: detail.author,
    module: detail.module
  }
  const affectedRuns = []
  for (const run of testPlan.value.test_runs || []) {
    let affected = String(run.project?.id) === String(detail.project?.id)
    for (const runCase of run.run_cases || []) {
      if (!runCase.testcase || String(runCase.testcase.id) !== String(detail.id)) continue
      affected = true
      Object.assign(runCase.testcase, patch)
      if (detail.project?.name) runCase.testcase.project_name = detail.project.name
    }
    if (affected) affectedRuns.push(run)
  }
  // 只刷新受编辑影响的项目，其他运行记录继续复用原有分页和统计。
  await Promise.all(affectedRuns.map(run => pages[run.id]?.reload()))
}

const viewCaseHistory = async (runCase) => {
  try {
    const response = await api.get(`/executions/run_cases/${runCase.id}/history/`)
    currentCaseHistory.value = response.data
    historyDialogVisible.value = true
  } catch (error) {
    ElMessage.error(t('execution.fetchHistoryFailed'))
  }
}

// 导航使用当前筛选结果的完整 ID 快照，因此不受滚动已加载页数限制。
let dialogRequest = 0
const openCaseExecution = async (run, runCase, column, event) => {
  if (event.target.closest('.el-checkbox, .el-table__expand-icon')) return
  const request = ++dialogRequest
  const generation = planGeneration
  try {
    const ui = ensureUi(run)
    const filtered = Boolean(ui.module || ui.search.trim() || ui.status.length || ui.executor.length ||
      ui.priority.length || ui.automatability.length)
    // 保持原有语义：有筛选时在当前运行结果中导航，否则覆盖整个计划。
    const runs = filtered ? [run] : testPlan.value.test_runs
    const lists = await Promise.all(runs.map(async item => (await pages[item.id].getIds(!filtered))
      .map(row => ({ run: item, runCase: rowCache.get(row.id) || { id: row.id } }))))
    if (request !== dialogRequest || disposed || generation !== planGeneration) return
    dialogCases.value = lists.flat()
    currentCaseIndex.value = dialogCases.value.findIndex(item => item.runCase.id === runCase.id)
    if (currentCaseIndex.value < 0) return
    displayedCase.value = null
    caseExecutionDialogVisible.value = true
  } catch { ElMessage.error(t('testcase.fetchListFailed')) }
}
let caseDetailRequest = 0
const prefetchAdjacentCases = () => {
  // 仅预取前后一条，命中缓存时直接切换；失败留给用户真正打开时重试。
  for (const offset of [-1, 1]) {
    const entry = dialogCases.value[currentCaseIndex.value + offset]
    if (entry) caseDetails.load(entry.run, entry.runCase.id).catch(() => {})
  }
}
const loadCurrentCaseDetail = async () => {
  const request = ++caseDetailRequest
  const entry = dialogCases.value[currentCaseIndex.value]
  if (!entry || !caseExecutionDialogVisible.value) {
    caseDetailLoading.value = false
    caseDetails.cancelPending()
    return
  }
  const id = entry.runCase.id
  const generation = planGeneration
  caseDetailError.value = false
  const cached = caseDetails.get(id)
  if (cached) {
    entry.runCase = cached
    displayedCase.value = entry.runCase
    caseDetailLoading.value = false
    prefetchAdjacentCases()
    return
  }
  caseDetailLoading.value = true
  try {
    const row = await caseDetails.load(entry.run, id)
    if (!row || disposed || generation !== planGeneration) return
    entry.runCase = row
    // 已关闭或已切到其他用例的旧响应只更新缓存，不覆盖当前显示内容。
    if (request === caseDetailRequest) {
      displayedCase.value = row
      prefetchAdjacentCases()
    }
  } catch {
    if (request === caseDetailRequest) caseDetailError.value = true
  } finally {
    if (request === caseDetailRequest) caseDetailLoading.value = false
  }
}
watch([currentCaseIndex, caseExecutionDialogVisible], loadCurrentCaseDetail)
const navigateCase = async offset => {
  const index = currentCaseIndex.value + offset
  if (index < 0 || index >= dialogCases.value.length || caseDetailLoading.value) return
  if (await confirmUnsaved([currentCase.value].filter(Boolean))) currentCaseIndex.value = index
}
const saveCurrentCase = () => saveRunCase(currentCase.value, currentRun.value)
const saveCurrentAndNext = async () => {
  if (caseSaveDisabled.value) return
  const entry = currentCase.value
  const saved = await saveRunCase(entry, currentRun.value)
  if (saved && currentCase.value === entry) navigateCase(1)
}

// 表头全选覆盖全部匹配页，单行取消勾选记录为排除项。
const selectedCount = run => pages[run.id]?.selectedCount || 0
const clearSelection = run => {
  pages[run.id]?.clearSelection()
  // 同步清除当前表格的行勾选和表头全选，再等待渲染后的状态同步。
  tableRefs[run.id]?.clearSelection()
  return syncTableSelection(run)
}
const handleRowSelect = (run, selection, row) => pages[run.id].selectRow(row, selection.some(item => item.id === row.id))
const handleSelectAll = (run, selection) => pages[run.id].selectAll(selection.length > 0)
const syncTableSelection = async run => {
  await nextTick()
  const table = tableRefs[run.id]
  const page = pages[run.id]
  if (!table || !page) return
  table.clearSelection()
  page.state.rows.forEach(row => { if (page.isSelected(row)) table.toggleRowSelection(row, true) })
}

const reloadAfterBatchOperation = async run => {
  await clearSelection(run)
  await pages[run.id]?.reload()
}
const setSentinel = (run, element) => {
  const previous = sentinelObservers.get(run.id)
  if (previous?.element === element) return
  previous?.observer.disconnect()
  if (!element) { sentinelObservers.delete(run.id); return }
  const observer = new IntersectionObserver(entries => {
    const page = pages[run.id]
    if (entries.some(entry => entry.isIntersecting) && !page?.state.error) page?.loadRows(true)
  })
  sentinelObservers.set(run.id, { observer, element })
  observer.observe(element)
}
const observeSentinel = run => {
  const entry = sentinelObservers.get(run.id)
  if (entry) { entry.observer.unobserve(entry.element); entry.observer.observe(entry.element) }
}

// 全选操作按筛选快照取全部 ID，未加载的页同样参与批量删除。
const batchDeleteCases = async run => {
  if (!selectedCount(run)) return
  try {
    const ids = await pages[run.id].resolveSelectedIds()
    if (!ids.length) return
    await ElMessageBox.confirm(t('execution.batchDeleteCasesConfirm', { count: ids.length }), t('common.warning'),
      { confirmButtonText: t('common.confirm'), cancelButtonText: t('common.cancel'), type: 'warning' })
    isDeleting.value = true
    const deleted = new Set()
    for (const id of ids) {
      try { await api.delete(`/executions/run_cases/${id}/`); deleted.add(id) } catch { /* 失败项保留并汇总提示。 */ }
    }
    run.run_cases = run.run_cases.filter(row => !deleted.has(row.id))
    deleted.forEach(id => { rowCache.delete(id); caseDetails.invalidate(id); delete savedState.value[id]; delete savedSteps.value[id] })
    await reloadAfterBatchOperation(run)
    const failed = ids.length - deleted.size
    if (!deleted.size) ElMessage.error(t('testcase.batchDeleteFailed'))
    else ElMessage.success(t(failed ? 'execution.batchDeleteCasesPartialSuccess' : 'execution.batchDeleteCasesSuccess',
      { successCount: deleted.size, failCount: failed }))
  } catch (error) {
    if (error !== 'cancel' && error !== 'close') ElMessage.error(t('testcase.batchDeleteFailed'))
  } finally { isDeleting.value = false }
}

// 打开「更改执行人」：加载该 run 所属项目的成员
const openAssignDialog = async (run) => {
  if (selectedCount(run) === 0) return
  batchRun.value = run
  assignUserId.value = null
  memberOptions.value = []
  assignDialogVisible.value = true
  const projectId = run.project?.id
  if (!projectId) return
  membersLoading.value = true
  try {
    const { data } = await api.get(`/projects/${projectId}/members/`)
    memberOptions.value = data || []
  } catch (error) {
    memberOptions.value = []
  } finally {
    membersLoading.value = false
  }
}

// 解析跨页选择后统一提交 ID，响应后刷新当前列表与统计。
const confirmAssign = async () => {
  const run = batchRun.value
  if (!run || !selectedCount(run) || !assignUserId.value) return
  batchOperating.value = true
  try {
    const ids = await pages[run.id].resolveSelectedIds()
    if (!ids.length) return
    await api.post('/executions/run_cases/batch_update/', { ids, executed_by: assignUserId.value })
    const member = memberOptions.value.find(item => item.id === assignUserId.value)
    if (member) ids.forEach(id => {
      const row = rowCache.get(id)
      if (row) row.executed_by = { id: member.id, username: member.username }
    })
    assignDialogVisible.value = false
    await reloadAfterBatchOperation(run)
    ElMessage.success(t('execution.batchAssignSuccess', { count: ids.length }))
  } catch { ElMessage.error(t('execution.batchOperationFailed')) }
  finally { batchOperating.value = false }
}

const openStatusDialog = (run) => {
  if (selectedCount(run) === 0) return
  batchRun.value = run
  batchStatus.value = 'passed'
  statusDialogVisible.value = true
}

// 只同步本次提交的状态，其他行或字段的未保存草稿继续保留。
const confirmBatchStatus = async () => {
  const run = batchRun.value
  if (!run || !selectedCount(run)) return
  batchOperating.value = true
  try {
    const ids = await pages[run.id].resolveSelectedIds()
    if (!ids.length) return
    await api.post('/executions/run_cases/batch_update/', { ids, status: batchStatus.value })
    ids.forEach(id => {
      const row = rowCache.get(id)
      if (row) {
        row.status = batchStatus.value
        row.executed_at = new Date().toISOString()
        if (!row.executed_by && userStore.user) row.executed_by = userStore.user
        if (savedState.value[id]) savedState.value[id].status = batchStatus.value
        caseDetails.invalidate(id)
      }
    })
    statusDialogVisible.value = false
    await reloadAfterBatchOperation(run)
    ElMessage.success(t('execution.batchStatusSuccess', { count: ids.length }))
  } catch { ElMessage.error(t('execution.batchOperationFailed')) }
  finally { batchOperating.value = false }
}

const formatDate = (dateString) => {
  if (!dateString) return '-'
  return new Date(dateString).toLocaleString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit'
  })
}

// 运行状态 -> chip 样式修饰符（颜色由 CSS 变量驱动，语义化而非装饰）
const runStatusClass = (progress) => {
  if (progress.progress === 100) return 'is-completed'
  if (progress.untested === progress.total) return 'is-pending'
  if (progress.failed > 0) return 'is-failed'
  if (progress.blocked > 0) return 'is-blocked'
  return 'is-progress'
}

const getRunStatusText = (progress) => {
  if (progress.progress === 100) return t('execution.completed')
  if (progress.untested === progress.total) return t('execution.notStarted')
  return t('execution.inProgress')
}

// 计划本身被关闭时，头部状态优先展示「已关闭」，不再用执行进度推断
const isPlanClosed = computed(() => testPlan.value.is_active === false)
const headerStatusClass = computed(() => (isPlanClosed.value ? 'is-closed' : runStatusClass(overallProgress.value)))
const headerStatusText = computed(() => (isPlanClosed.value ? t('execution.closed') : getRunStatusText(overallProgress.value)))

const getStatusType = (status) => {
  const typeMap = {
    // 未测试统一使用主题主色，与列表和进度条保持一致。
    'untested': 'primary',
    'passed': 'success',
    'failed': 'danger',
    'blocked': 'warning',
    'skipped': 'info'
  }
  return typeMap[status] || 'info'
}

const getStatusText = (status) => {
  const textMap = {
    'untested': t('execution.untested'),
    'passed': t('execution.passed'),
    'failed': t('execution.failed'),
    'blocked': t('execution.blocked'),
    'skipped': t('execution.skipped')
  }
  return textMap[status] || status
}

const getPriorityText = priority => priorityOptions.value.find(option => option.value === priority)?.label || '-'

onMounted(fetchTestPlan)
watch(() => route.params.id, () => {
  caseExecutionDialogVisible.value = false
  disposePages()
  testPlan.value = {}
  fetchTestPlan()
})
onUnmounted(() => {
  disposed = true
  planGeneration++
  dialogRequest++
  caseDetailRequest++
  clearTimeout(caseLoadingTimer)
  caseDetails.clear()
  disposePages()
})
</script>

<style scoped>
.load-message {
  padding: 10px;
  text-align: center;
  color: var(--el-text-color-secondary);
}

.execution-detail {
  /* 配色全部走 Element 变量（页面底色由 el-main 提供），不再自定义令牌 */
  /* 整页固定为一屏高，由 run-card / run-body 自适应剩余空间，避免整页滚动与底部留白 */
  height: 100%;
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow-y: auto;
  color: var(--el-text-color-primary);
}

/* —— 页面头部：扁平卡片，克制 —— */
.plan-header {
  background: var(--el-bg-color);
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 4px;
  box-shadow: 0 2px 12px 0 rgba(0, 0, 0, 0.06);
  padding: 10px;
  margin-bottom: 10px;
}

.plan-header__title-row {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.plan-header__title {
  margin: 0;
  font-size: 22px;
  font-weight: 600;
  line-height: 1.2;
  letter-spacing: -0.3px;
  color: var(--el-text-color-primary);
}

.version-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 10px;
  font-size: 12px;
  font-weight: 500;
  color: var(--el-color-primary);
  background: var(--el-color-primary-light-9);
  border: 1px solid var(--el-color-primary-light-7);
  border-radius: 999px;
  line-height: 1.6;
}


.plan-header__actions {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 8px;
}

.plan-header__meta {
  display: flex;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
  margin-top: 10px;
  /* font-size: 13px; */
  color: var(--el-text-color-secondary);
}

.meta-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.meta-item__icon {
  font-size: 15px;
  color: var(--el-text-color-secondary);
}

.meta-dim {
  color: var(--el-text-color-placeholder);
}

/* —— 运行卡片 —— */
.run-card {
  display: flex;
  flex-direction: column;
  flex: 1 1 auto;
  min-height: 0;
  background: var(--el-bg-color);
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 4px;
  box-shadow: 0 2px 12px 0 rgba(0, 0, 0, 0.06);
  padding: 10px;
}

.run-card:last-of-type {
  margin-bottom: 0;
}

/* 状态 chip：中性底 + 语义色圆点 */
.status-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 2px 10px;
  font-size: 12px;
  font-weight: 500;
  border-radius: 999px;
  border: 1px solid var(--el-border-color-lighter);
  background: var(--el-fill-color-light);
  color: var(--el-text-color-primary);
  line-height: 1.7;
}

.status-chip__dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--el-text-color-secondary);
}

.status-chip.is-completed { color: var(--el-color-success); }
.status-chip.is-completed .status-chip__dot { background: var(--el-color-success); }
.status-chip.is-failed { color: var(--el-color-danger); }
.status-chip.is-failed .status-chip__dot { background: var(--el-color-danger); }
.status-chip.is-blocked { color: var(--el-color-warning); }
.status-chip.is-blocked .status-chip__dot { background: var(--el-color-warning); }
.status-chip.is-pending .status-chip__dot { background: var(--el-text-color-disabled); }
.status-chip.is-progress { color: var(--el-color-primary); }
.status-chip.is-progress .status-chip__dot { background: var(--el-color-primary); }
.status-chip.is-closed { color: var(--el-text-color-secondary); }
.status-chip.is-closed .status-chip__dot { background: var(--el-text-color-secondary); }

/* —— 运行指标条：通过率 / 已测 / 进度 / 状态图例 —— */
.run-metrics {
  /* 在列表头部独占一行，随右侧面板宽度换行。 */
  flex: 0 0 100%;
  min-width: 0;
  box-sizing: border-box;
  display: flex;
  align-items: center;
  gap: 15px;
  flex-wrap: wrap;
  padding: 10px;
  background: var(--el-bg-color);
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 4px;
}

.run-metrics__stat {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
}

.run-metrics__loading {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 24px;
}

.run-metrics__label {
  font-size: 14px;
  font-weight: 500;
  color: var(--el-text-color-secondary);
}

.run-metrics__value {
  font-size: 15px;
  font-weight: 600;
  color: var(--el-text-color-primary);
}

.run-metrics__track {
  display: flex;
  align-items: stretch;
  gap: 2px;
  /* 填满指标条的剩余空间，窄面板下仍可收缩。 */
  flex: 1 1 60px;
  min-width: 60px;
  height: 8px;
}

.run-metrics__segment {
  flex: 1 1 0;
  min-width: 2px;
  border-radius: 4px;
  transition: flex-grow 300ms cubic-bezier(0.4, 0, 0.2, 1);
}

.run-metrics__segment.seg--passed { background: var(--el-color-success); }
.run-metrics__segment.seg--failed { background: var(--el-color-danger); }
.run-metrics__segment.seg--blocked { background: var(--el-color-warning); }
.run-metrics__segment.seg--skipped { background: var(--el-text-color-disabled); }
.run-metrics__segment.seg--untested { background: var(--el-color-primary); }

.run-metrics__legend {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.legend {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.legend::before {
  content: '';
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--el-border-color-lighter);
}

.legend--passed::before { background: var(--el-color-success); }
.legend--failed::before { background: var(--el-color-danger); }
.legend--blocked::before { background: var(--el-color-warning); }
.legend--skipped::before { background: var(--el-text-color-disabled); }
.legend--untested::before { background: var(--el-color-primary); }

.run-metrics__action {
  flex-shrink: 0;
  font-size: 14px;
}

/* —— 模块树 + 用例列表 —— */
.run-body {
  flex: 1 1 auto;
  min-height: 300px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 4px;
  overflow: hidden;
}

.module-sidebar {
  display: flex;
  flex-direction: column;
  height: 100%;
  overflow: hidden;
  background: var(--el-bg-color);
}

.sidebar-header {
  display: flex;
  flex-direction: column;
  gap: 8px;
  flex: 0 0 auto;
  padding: 8px;
  background: var(--el-bg-color);
  border-bottom: 1px solid var(--el-border-color-light);
}

.collection-tree {
  flex: 1;
  min-height: 0;
  padding: 8px;
  overflow: auto;
}

.collection-tree :deep(.el-tree) {
  background: transparent;
  --el-tree-node-hover-bg-color: var(--el-fill-color-light);
}

.collection-tree :deep(.el-tree-node__content) {
  height: 30px;
  min-width: 0;
  overflow: hidden;
  border-radius: 4px;
}

.collection-tree :deep(.el-tree-node__content > .el-tree-node__label) {
  display: none;
}

.tree-node {
  position: relative;
  display: flex;
  align-items: center;
  gap: 6px;
  flex: 1;
  min-width: 0;
  overflow: hidden;
  padding-right: 22px;
}

.tree-node > .el-icon {
  flex-shrink: 0;
  color: var(--el-text-color-regular);
  font-size: 16px;
}

/* 与测试用例页模块树一致：模块名称使用 14px 主文字色，悬停和选中时切换为主色。 */
.node-label {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  color: var(--el-text-color-primary);
  font-size: 14px;
  text-overflow: ellipsis;
  white-space: nowrap;
  transition: color 0.2s;
}

.tree-node:hover .node-label,
.tree-node.is-active .node-label {
  color: var(--el-color-primary);
}

.tree-count {
  position: absolute;
  right: 10px;
  flex-shrink: 0;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  text-align: right;
}

.tree-entry {
  position: relative;
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  margin-bottom: 2px;
  padding: 6px 34px 6px 8px;
  border-radius: 4px;
  cursor: pointer;
  color: var(--el-text-color-primary);
}

.tree-entry.root-module-level {
  margin-top: 2px;
}

.tree-entry:hover,
.tree-entry.active {
  color: var(--el-color-primary);
  background: var(--el-color-primary-light-9);
}

.tree-entry-label {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 右侧用例区 */
.run-main {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-width: 0;
  background: var(--el-bg-color);
}

.run-main__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex: 0 0 auto;
  flex-wrap: wrap;
  padding: 10px 12px;
  border-bottom: 1px solid var(--el-border-color-lighter);
}

.run-main__actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.run-main__actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

.run-main__selected {
  font-size: 12px;
  font-weight: 500;
  color: var(--el-color-primary);
}

.run-main__tools {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.run-main__tools :deep(.el-button + .el-button) {
  margin-left: 0;
}

.column-options {
  display: flex;
  flex-direction: column;
  max-height: 60vh;
  overflow-y: auto;
}

.column-options :deep(.el-checkbox) {
  flex-shrink: 0;
  margin-right: 0;
}

.run-main__filters {
  width: 100%;
  margin-top: 2px;
  padding: 10px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 4px;
  background: var(--el-bg-color);
}

.filter-panel__title {
  margin-bottom: 2px;
  font-size: 14px;
  font-weight: 600;
  color: var(--el-text-color-primary);
}

.filter-row {
  display: flex;
  align-items: center;
  flex-wrap: nowrap;
  gap: 16px;
  padding: 5px 0;
}

.filter-row__label {
  flex: 0 0 88px;
  font-size: 14px;
  line-height: 32px;
  color: var(--el-text-color-regular);
}

.filter-options {
  display: flex;
  align-items: center;
  flex: 0 1 auto;
  flex-wrap: nowrap;
  gap: 20px;
  width: fit-content;
  max-width: 100%;
  min-width: 0;
  min-height: 32px;
  padding: 0 12px;
  border-radius: 4px;
  background: var(--el-fill-color-lighter);
  overflow-x: auto;
  scrollbar-width: none;
}

.filter-options::-webkit-scrollbar {
  display: none;
}

.filter-options :deep(.el-checkbox) {
  flex: 0 0 auto;
  height: 32px;
  margin-right: 0;
}

.filter-executor {
  /* 保留最小宽度；宽度随已选标签增长，并优先占用行内剩余空间，空间不足时才换行。 */
  flex: 0 1 auto;
  width: auto;
  min-width: 240px;
  max-width: 100%;
}

/* 多选输入框默认带有约 150px 的内在宽度，会撑出右侧空白；只保留一小段输入区。 */
.filter-executor :deep(.el-select__input-wrapper) {
  flex: 0 0 20px;
  width: 20px;
  min-width: 20px;
}

.filter-executor__self {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 24px;
}

.filter-executor__account {
  color: var(--el-text-color-secondary);
  font-size: 13px;
}

.tool-label {
  color: var(--el-text-color-primary);
  font-size: 14px;
  white-space: nowrap;
}

/* 与 UI 自动化“登录态管理”按钮一致：数量直接跟在按钮文字后，使用主色。 */
.filter-count {
  margin-left: 6px;
  color: var(--el-color-primary);
}

.sort-order-actions {
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  /* gap: 2px; */
  min-width: 30px;
  margin-left: auto;
}

.sort-order-action {
  width: 17px;
  height: 20px;
  padding: 0;
  color: var(--el-text-color-regular);
}

.sort-order-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

.sort-order-action :deep(.el-icon) {
  width: 16px;
  height: 16px;
}

/* 下拉菜单里的升/降序图标是实心图形，加粗描边让箭头和参考稿一样醒目。 */
.sort-order-action :deep(.el-icon svg) {
  stroke: currentColor;
  stroke-width: 120;
}

.sort-order-action:hover,
.sort-order-action:focus {
  color: var(--el-text-color-regular);
  background-color: transparent;
}

.sort-order-action.is-active,
.sort-order-action.is-active:hover,
.sort-order-action.is-active:focus {
  color: var(--el-color-primary);
}

/* 菜单通过 teleport 挂到 body，必须用 popper-class + 全局选择器才能命中。 */
:global(.execution-sort-popper.el-popper) {
  border-radius: 8px;
  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.08);
}

:global(.execution-sort-popper .el-popper__arrow) {
  width: 12px;
  height: 12px;
}

:global(.execution-sort-popper .execution-sort-menu) {
  min-width: 180px;
  padding: 6px 0;
}

:global(.execution-sort-popper .el-dropdown-menu__item) {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 24px;
  min-height: 42px;
  padding: 0 16px;
  font-size: 14px;
  color: var(--el-text-color-primary);
}

:global(.execution-sort-popper .el-dropdown-menu__item:not(.is-disabled):hover) {
  color: var(--el-text-color-primary);
  background-color: var(--el-fill-color-light);
}

:global(.execution-sort-popper .el-dropdown-menu__item.is-current-sort),
:global(.execution-sort-popper .el-dropdown-menu__item.is-current-sort:hover) {
  color: var(--el-color-primary);
}

.automation-summary {
  /* 自动化统计固定在指标条末尾，窄面板换行后仍靠右对齐。 */
  padding-left: 20px;
  margin-left: auto;
  max-width: 100%;
  display: flex;
  align-items: center;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 14px;
  color: var(--el-text-color-secondary);
}

.automation-summary-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  white-space: nowrap;
}

.automation-summary-icon-ui {
  color: #e6a23c;
}

.automation-summary-icon-api {
  color: #67c23a;
}

.tool-search { width: 168px; }

.run-main__table {
  flex: 1;
  min-height: 0;
  overflow: hidden;
}

/* 与用例列表统一底部加载提示，最小高度允许长文案换行。 */
.load-more-sentinel {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 40px;
  font-size: 13px;
  text-align: center;
  color: var(--el-text-color-secondary);
}

.table-empty {
  padding: 32px 0;
  color: var(--el-text-color-secondary);
  /* font-size: 13px; */
}

/* —— 批量操作弹窗 —— */
.batch-dialog-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.batch-dialog-hint {
  margin: 0;
  /* font-size: 13px; */
  color: var(--el-text-color-secondary);
}

/* —— 表格：与测试用例页一致（Element 默认表头 + 浅描边）—— */
.execution-table {
  --el-table-border-color: var(--el-border-color-lighter);
  --el-table-header-bg-color: var(--el-bg-color);
  --el-table-header-text-color: var(--el-text-color-secondary);
  --el-table-row-hover-bg-color: var(--el-fill-color-light);
}

:deep(.execution-table .el-table__header th) {
  font-size: 14px;
  font-weight: 500;
  color: var(--el-text-color-secondary);
  background: var(--el-bg-color) !important;
}

/* 表头和内容保持单行，避免长文案换行后在切换展示列时改变整张列表的行高。 */
:deep(.execution-table .cell) {
  white-space: nowrap;
}

/* 缩窄排序箭头占位，避免 Element Plus 默认 24px 宽度挤压表头文字。 */
:deep(.execution-table .el-table__header .caret-wrapper) {
  width: 14px;
}

/* :deep(.execution-table .el-table__body td) {
  font-size: 13px;
  color: var(--el-text-color-primary);
} */

:deep(.execution-table .el-table__body tr) {
  /* 执行结果标签略高于纯文字，统一行高以保持滚动位置稳定。 */
  height: 42px;
  cursor: pointer;
}

/* 未提交行：极淡暖底，提示有待保存的改动 */
:deep(.execution-table .row-dirty td) {
  background: var(--el-color-warning-light-9) !important;
}

:deep(.execution-table .row-dirty:hover td) {
  background: var(--el-color-warning-light-8) !important;
}

/* 优先级标记 */
.priority-tag {
  display: inline-block;
  min-width: 28px;
  padding: 0 6px;
  font-size: 11px;
  font-weight: 600;
  line-height: 18px;
  text-align: center;
  border-radius: 3px;
  background: var(--el-color-info-light-9);
  color: var(--el-text-color-secondary);
}

.execution-automation-links {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.automation-type-icon-ui {
  color: #e6a23c;
}

.automation-type-icon-api {
  color: #67c23a;
}

.automation-disabled-mark {
  color: var(--el-text-color-secondary);
  font-size: 18px;
  line-height: 1;
}

.priority-tag--critical,
.priority-tag--high {
  background: var(--el-color-danger-light-9);
  color: var(--el-color-danger);
}

.priority-tag--medium {
  background: var(--el-color-warning-light-9);
  color: var(--el-color-warning);
}

.priority-tag--low {
  background: var(--el-color-success-light-9);
  color: var(--el-color-success);
}

/* 执行结果：语义色圆点 + 文本 */
.case-status {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.case-status__dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--el-text-color-disabled);
}

.case-status--passed { color: var(--el-color-success); }
.case-status--passed .case-status__dot { background: var(--el-color-success); }
.case-status--failed { color: var(--el-color-danger); }
.case-status--failed .case-status__dot { background: var(--el-color-danger); }
.case-status--blocked { color: var(--el-color-warning); }
.case-status--blocked .case-status__dot { background: var(--el-color-warning); }
.case-status--skipped { color: var(--el-text-color-disabled); }
.case-status--skipped .case-status__dot { background: var(--el-text-color-disabled); }
.case-status--untested { color: var(--el-color-primary); }
.case-status--untested .case-status__dot { background: var(--el-color-primary); }

/* —— 空态 —— */
.empty-state {
  background: var(--el-bg-color);
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 4px;
  box-shadow: 0 2px 12px 0 rgba(0, 0, 0, 0.06);
  padding: 48px 24px;
  text-align: center;
  color: var(--el-text-color-secondary);
  font-size: 14px;
}

.case-dialog-header,
.case-dialog-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.case-dialog-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
  width: 100%;
}

.case-dialog-heading,
.case-dialog-toolbar {
  min-width: 0;
}

.case-dialog-heading {
  display: flex;
  align-items: center;
  gap: 14px;
  min-width: 0;
  flex: 1;
}

.case-dialog-plan {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--el-text-color-secondary);
}

.case-dialog-title {
  flex: 0 0 auto;
  font-size: 18px;
  font-weight: 600;
}

.case-dialog-toolbar {
  flex: 0 0 auto;
  justify-content: flex-end;
  gap: 8px;
}

.case-nav-button {
  width: 32px;
  height: 32px;
  padding: 0;
}

.case-dialog-count {
  flex: 0 0 auto;
  text-align: center;
  font-variant-numeric: tabular-nums;
  color: var(--el-text-color-secondary);
  /* font-size: 13px; */
}

/* 覆盖公共弹窗的居中留白，执行页面真正占满视口。 */
:global(.case-execution-overlay .el-overlay-dialog) {
  padding: 0;
}

:global(.el-overlay-dialog .el-dialog.case-execution-dialog) {
  display: flex;
  flex-direction: column;
  width: 100%;
  height: 100vh;
  height: 100dvh;
  max-height: none;
  padding: 0;
}

:global(.case-execution-dialog .el-dialog__header) {
  flex: 0 0 auto;
  padding: 10px;
  margin: 0;
  border-bottom: 1px solid var(--el-border-color-light);
}

:global(.case-execution-dialog .el-dialog__body) {
  flex: 1;
  min-height: 0;
  padding: 0;
  overflow: hidden;
}

.case-execution-content {
  position: relative;
  height: 100%;
  min-height: 0;
}

.case-detail-loading {
  position: absolute;
  top: 8px;
  left: 50%;
  z-index: 3;
  transform: translateX(-50%);
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 12px;
  border: 1px solid var(--el-border-color-light);
  border-radius: 4px;
  background: var(--el-bg-color);
  color: var(--el-text-color-secondary);
  pointer-events: none;
}

/* 出错时也保留原布局，覆盖提示并禁用旧用例，避免误改上一条结果。 */
.case-detail-error {
  position: absolute;
  inset: 0;
  z-index: 2;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  background: var(--el-bg-color);
}

.case-execution-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) clamp(320px, 26vw, 460px);
  height: 100%;
  min-height: 0;
  overflow: hidden;
}

.case-information {
  min-width: 0;
  min-height: 0;
  overflow-y: auto;
  padding: 22px 24px;
}

/* 长短用例切换时预留滚动条空间，并关闭浏览器滚动锚定，避免面板横移和自动跳滚。 */
.case-information,
.case-result-panel {
  scrollbar-gutter: stable;
  overflow-anchor: none;
}

.last-execution-meta div {
  display: flex;
  gap: 8px;
  min-width: 0;
  color: var(--el-text-color-primary);
  /* font-size: 13px; */
  overflow-wrap: anywhere;
}

.last-execution-meta span {
  flex: 0 0 auto;
  color: var(--el-text-color-secondary);
}

.case-result-panel h3 {
  margin: 0 0 9px;
  color: var(--el-text-color-primary);
  font-size: 14px;
  font-weight: 600;
}

.case-result-panel {
  display: flex;
  flex-direction: column;
  gap: 18px;
  min-width: 0;
  min-height: 0;
  overflow-y: auto;
  padding: 22px 18px;
  background: var(--el-bg-color);
  border-left: 1px solid var(--el-border-color-lighter);
}

.result-status-group {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
}

:deep(.result-status-group .el-radio-button__inner) {
  border: 1px solid var(--el-border-color);
  border-radius: 4px !important;
  box-shadow: none !important;
  /* 展示另一条用例的结果时直接呈现最终颜色，避免旧状态向新状态过渡闪烁。 */
  transition: none;
}

:deep(.result-option--passed .el-radio-button__inner) {
  color: var(--el-color-success);
  border-color: var(--el-color-success);
}

:deep(.result-option--passed .el-radio-button__original-radio:checked + .el-radio-button__inner) {
  color: var(--el-color-white);
  background: var(--el-color-success);
  border-color: var(--el-color-success);
}

:deep(.result-option--failed .el-radio-button__inner) {
  color: var(--el-color-danger);
  border-color: var(--el-color-danger);
}

:deep(.result-option--failed .el-radio-button__original-radio:checked + .el-radio-button__inner) {
  color: var(--el-color-white);
  background: var(--el-color-danger);
  border-color: var(--el-color-danger);
}

:deep(.result-option--blocked .el-radio-button__inner) {
  color: var(--el-color-warning);
  border-color: var(--el-color-warning);
}

:deep(.result-option--blocked .el-radio-button__original-radio:checked + .el-radio-button__inner) {
  color: var(--el-color-white);
  background: var(--el-color-warning);
  border-color: var(--el-color-warning);
}

:deep(.result-option--skipped .el-radio-button__inner) {
  color: var(--el-text-color-disabled);
  border-color: var(--el-text-color-disabled);
}

:deep(.result-option--skipped .el-radio-button__original-radio:checked + .el-radio-button__inner) {
  color: var(--el-color-white);
  background: var(--el-text-color-disabled);
  border-color: var(--el-text-color-disabled);
}

.result-field {
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.result-field label {
  color: var(--el-text-color-regular);
  font-size: 13px;
  font-weight: 600;
}

.last-execution-meta {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: auto;
  padding-top: 15px;
  border-top: 1px solid var(--el-border-color-light);
}

/* —— 响应式 —— */
/* 中等宽度下压缩间距，保证执行结果 5 个选项仍能单行完整显示。 */
@media (max-width: 1200px) {
  .filter-row {
    gap: 8px;
  }

  .filter-row__label {
    flex-basis: 64px;
  }

  .filter-options {
    gap: 6px;
    padding: 0 4px;
  }
}

@media (max-width: 768px) {
  .execution-detail {
    padding: 16px;
  }
  .plan-header,
  .run-card {
    padding: 16px;
  }
  .plan-header__title {
    font-size: 19px;
  }

  .run-body {
    min-height: 320px;
  }

  .run-main__tools {
    width: 100%;
  }

  .tool-search {
    flex: 1 1 auto;
    width: auto;
  }


  .case-execution-layout {
    display: flex;
    flex-direction: column;
    height: auto;
    min-height: 0;
    max-height: none;
    overflow: visible;
  }

  :global(.case-execution-dialog .el-dialog__body) {
    overflow-y: auto;
  }

  .case-information,
  .case-result-panel {
    min-height: auto;
    overflow: visible;
  }

  .case-result-panel {
    border-top: 1px solid var(--el-border-color-lighter);
    border-left: 0;
  }

  .case-dialog-header,
  .case-dialog-heading {
    align-items: flex-start;
    flex-direction: column;
  }

  .case-dialog-header {
    gap: 12px;
  }

  .case-dialog-toolbar {
    width: 100%;
    justify-content: flex-start;
  }

}
</style>
