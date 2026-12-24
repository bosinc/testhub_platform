<template>
  <div class="page-container">
    <div class="page-header">
      <h1 class="page-title">{{ $t('testcase.title') }}</h1>
      <div class="header-actions">
        <el-button v-if="selectedTestCases.length > 0" @click="openLinkPlanDialog">
          {{ $t('testcase.linkTestPlan') }}
        </el-button>
        <el-button v-if="selectedTestCases.length > 0" @click="openMoveDialog">
          {{ $t('testcase.moveCases') }}
        </el-button>
        <el-button v-if="selectedTestCases.length > 0" @click="openCopyDialog">
          {{ $t('testcase.copyCases') }}
        </el-button>
        <el-button v-if="selectedTestCases.length > 0" :disabled="loading" @click="openBatchOperationDialog">
          {{ $t('testcase.batchOperation') }}
        </el-button>
        <el-button
          v-if="selectedTestCases.length > 0"
          type="danger" plain
          @click="batchDeleteTestCases"
          :disabled="isDeleting">
          {{ $t('testcase.batchDelete') }}
        </el-button>
        <el-button type="success" @click="exportToExcel">
          <el-icon><Download /></el-icon>
          {{ $t('testcase.exportExcel') }}
        </el-button>
        <el-button type="warning" @click="openImportDialog">
          <el-icon><Upload /></el-icon>
          {{ $t('testcase.importCases') }}
        </el-button>
        <el-button @click="goToImportRecords">
          {{ $t('testcase.importRecords') }}
        </el-button>
        <el-button type="primary" @click="goToCreateTestCase">
          <el-icon><Plus /></el-icon>
          {{ $t('testcase.newCase') }}
        </el-button>
      </div>
    </div>
    
    <ResizableSplitPane v-model="sidebarWidth" :min-size="220" :max-size="420" :second-min-size="500" storage-key="testcase-module-sidebar-width">
      <template #first>
        <aside class="module-sidebar">
          <div class="sidebar-header">
            <el-select v-model="moduleProjectId" clearable filterable :placeholder="$t('testcase.relatedProject')" @change="handleModuleProjectChange">
              <el-option v-for="project in projects" :key="project.id" :label="project.name" :value="project.id" />
            </el-select>
            <div class="sidebar-title-row">
              <el-input
                v-model="moduleSearch"
                clearable
                :placeholder="$t('testcase.searchModulesByNameOrId')"
              >
                <template #prefix><el-icon><Search /></el-icon></template>
              </el-input>
              <el-button type="success" size="small" :disabled="!moduleProjectId" @click="openModuleDialog()"><el-icon><Plus /></el-icon></el-button>
            </div>
          </div>
          <div class="collection-tree" v-loading="moduleTreeLoading">
            <div class="tree-entry" :class="{ active: selectedModule === '' }" @click="selectModule('')">
              <span class="tree-entry-label">{{ $t('testcase.allCases') }}</span><span class="tree-count">{{ allProjectCount }}</span>
            </div>
            <el-tree
              v-if="moduleProjectId"
              ref="moduleTreeRef"
              :data="filteredModuleTree"
              :props="{ label: 'name', children: 'children' }"
              node-key="id"
              :current-node-key="selectedModule && selectedModule !== 'none' ? Number(selectedModule) : null"
              :default-expanded-keys="visibleExpandedModuleKeys"
              :auto-expand-parent="false"
              highlight-current
              draggable
              :allow-drop="allowModuleDrop"
              :expand-on-click-node="false"
              @node-click="node => selectModule(String(node.id))"
              @node-expand="handleModuleExpand"
              @node-collapse="handleModuleCollapse"
              @node-drop="handleModuleDrop"
            >
              <template #default="{ node, data }">
                <div class="tree-node" :class="{ 'is-active': selectedModule === String(data.id) }">
                  <el-icon><Folder /></el-icon>
                  <span class="node-label" :title="node.label">{{ node.label }}</span>
                  <div class="node-actions" @click.stop>
                    <el-dropdown trigger="click" @command="command => handleModuleCommand(command, data)">
                      <el-button link size="small" :icon="MoreFilled" :title="$t('testcase.modules')" />
                      <template #dropdown><el-dropdown-menu>
                        <el-dropdown-item command="child">{{ $t('testcase.addSubmodule') }}</el-dropdown-item>
                        <el-dropdown-item command="move">{{ $t('testcase.moveModule') }}</el-dropdown-item>
                        <el-dropdown-item command="rename">{{ $t('common.edit') }}</el-dropdown-item>
                        <el-dropdown-item command="delete" divided>{{ $t('common.delete') }}</el-dropdown-item>
                      </el-dropdown-menu></template>
                    </el-dropdown>
                  </div>
                  <span class="tree-count">{{ data.count }}</span>
                </div>
              </template>
            </el-tree>
            <el-empty v-else :description="$t('testcase.selectProjectForModules')" :image-size="60" />
            <el-empty v-if="moduleProjectId && moduleSearch.trim() && !filteredModuleTree.length" :description="$t('testcase.noModulesFound')" :image-size="60" />
            <div v-if="moduleProjectId && (!hasListFilters || unassignedCount > 0 || selectedModule === 'none')" class="tree-entry root-module-level" :class="{ active: selectedModule === 'none' }" @click="selectModule('none')">
              <el-icon><FolderOpened /></el-icon><span class="tree-entry-label">{{ $t('testcase.noModule') }}</span><span class="tree-count">{{ unassignedCount }}</span>
            </div>
          </div>
        </aside>
      </template>
      <template #second>
      <section class="card-container">
      <div class="filter-bar">
        <div class="filter-row">
          <el-input
            v-model="searchText"
            class="filter-search"
            :placeholder="$t('testcase.searchPlaceholder')"
            clearable
            @input="handleSearch"
          >
            <template #prefix>
              <el-icon><Search /></el-icon>
            </template>
          </el-input>
          <el-select
            v-model="priorityFilter"
            class="filter-select"
            :placeholder="$t('testcase.priorityFilter')"
            clearable
            @change="handleFilter"
          >
            <el-option :label="$t('testcase.low')" value="low" />
            <el-option :label="$t('testcase.medium')" value="medium" />
            <el-option :label="$t('testcase.high')" value="high" />
            <el-option :label="$t('testcase.critical')" value="critical" />
          </el-select>
          <el-select
            v-model="automatabilityFilter"
            class="filter-select"
            :placeholder="$t('testcase.automatabilityFilter')"
            clearable
            @change="handleFilter"
          >
            <el-option :label="$t('common.yes')" value="true" />
            <el-option :label="$t('common.no')" value="false" />
          </el-select>
          <UserSelect
            v-model="maintainerFilter"
            :options="maintainers"
            class="filter-select"
            :placeholder="$t('testcase.maintainerFilter')"
            clearable
            @change="handleFilter"
          />
          <el-tooltip
            :content="$t('testcase.dateRangeTip')"
            placement="top"
            :show-after="400"
            :disabled="tooltipsDisabled"
          >
            <!-- Tooltip 需要原生单根节点，避免直接包裹 ElDatePicker 时的运行时指令警告。 -->
            <span class="filter-date-wrapper">
              <el-date-picker
                v-model="dateRange"
                class="filter-date"
                type="daterange"
                value-format="YYYY-MM-DD"
                :range-separator="$t('testcase.dateRangeSeparator')"
                :start-placeholder="$t('testcase.dateRangeStart')"
                :end-placeholder="$t('testcase.dateRangeEnd')"
                unlink-panels
                clearable
                @change="handleFilter"
              />
            </span>
          </el-tooltip>
        </div>
      </div>
      
      <div class="list-summary">
        <span class="summary-text">{{ $t('testcase.listSummary', { total, selected: selectedCount }) }}</span>
        <div class="automation-summary">
          <span class="automation-summary-item">
            <el-icon class="automation-summary-icon-ui"><Monitor /></el-icon>
            {{ $t('testcase.uiAutomationSummary', { linked: automationSummary.ui_linked, total: automationSummary.automatable_total, rate: automationSummary.ui_rate }) }}
          </span>
          <span class="automation-summary-item">
            <el-icon class="automation-summary-icon-api"><Link /></el-icon>
            {{ $t('testcase.apiAutomationSummary', { linked: automationSummary.api_linked, total: automationSummary.automatable_total, rate: automationSummary.api_rate }) }}
          </span>
        </div>
      </div>

      <div class="table-container">
        <el-table 
          ref="tableRef"
          :data="testcases" 
          row-key="id"
          v-loading="loading" 
          style="width: 100%"
          height="100%"
          @selection-change="handleSelectionChange"
          @select-all="handleSelectAll"
          @sort-change="handleSortChange">
          <el-table-column type="selection" width="30" />
          <el-table-column prop="id" :label="$t('testcase.caseId')" width="60" sortable="custom" />
          <el-table-column prop="title" :label="$t('testcase.caseTitle')" min-width="360">
            <template #default="{ row }">
              <el-tooltip
                :content="row.title"
                placement="top"
                :show-after="500"
                :disabled="tooltipsDisabled"
              >
                <div
                  class="case-title"
                  role="link"
                  tabindex="0"
                  @click="goToTestCase(row.id)"
                  @keydown.enter="goToTestCase(row.id)"
                  @keydown.space.prevent="goToTestCase(row.id)"
                >{{ row.title }}</div>
              </el-tooltip>
            </template>
          </el-table-column>
          <el-table-column prop="automatability" :label="$t('testcase.automatability')" width="80">
            <template #default="{ row }">
              <el-tag :type="row.automatability ? 'success' : 'info'" size="small">
                {{ row.automatability ? $t('common.yes') : $t('common.no') }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column :label="$t('testcase.automation')" width="100">
            <template #default="{ row }">
              <AutomationCaseLinks
                v-if="row.automatability"
                :test-case-id="row.id"
                :project-id="row.project?.id"
                :links="row.automation_links || []"
                @update:links="updateAutomationLinks(row, $event)"
              />
              <span v-else class="automation-disabled-mark" aria-label="不可自动化">×</span>
            </template>
          </el-table-column>
          <el-table-column prop="priority" :label="$t('testcase.priority')" width="80" sortable="custom">
            <template #default="{ row }">
              <el-tag :class="`priority-tag ${row.priority}`">{{ getPriorityText(row.priority) }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="test_type" :label="$t('testcase.testType')" width="100">
            <template #default="{ row }">
              {{ getTypeText(row.test_type) }}
            </template>
          </el-table-column>
          <el-table-column prop="author.username" :label="$t('testcase.maintainer')" width="100" />
          <el-table-column prop="updated_at" :label="$t('testcase.updatedAt')" width="160" sortable="custom">
            <template #default="{ row }">
              {{ formatDate(row.updated_at) }}
            </template>
          </el-table-column>
          <el-table-column :label="$t('project.actions')" width="80" fixed="right">
            <template #default="{ row }">
              <div class="row-actions">
                <el-button
                  link
                  type="primary"
                  size="default"
                  :aria-label="$t('common.edit')"
                  @click="editTestCase(row)"
                >
                  <el-icon><Edit /></el-icon>
                </el-button>
                <el-button
                  link
                  type="danger"
                  size="default"
                  :aria-label="$t('common.delete')"
                  @click="deleteTestCase(row)"
                >
                  <el-icon><Delete /></el-icon>
                </el-button>
              </div>
            </template>
          </el-table-column>
          <!-- 滚动到底部的哨兵元素：进入可视区域时加载下一页 -->
          <template #append>
            <div ref="loadMoreSentinel" class="load-more-sentinel">
              <el-icon v-if="loadingMore" class="is-loading"><Loading /></el-icon>
              <span v-if="loadingMore">{{ $t('testcase.loadingMore') }}</span>
              <span v-else-if="hasMore">{{ $t('testcase.scrollToLoadMore') }}</span>
              <span v-else-if="testcases.length">{{ $t('testcase.allLoaded') }}</span>
            </div>
          </template>
        </el-table>
      </div>
      
      </section>
      </template>
    </ResizableSplitPane>

    <el-dialog v-model="moduleDialogVisible" :title="moduleEditing ? $t('testcase.renameModule') : $t('testcase.createModule')" width="420px">
      <el-form label-width="90px"><el-form-item :label="$t('testcase.moduleName')"><el-input v-model="moduleForm.name" maxlength="100" /></el-form-item></el-form>
      <template #footer><el-button @click="moduleDialogVisible = false">{{ $t('common.cancel') }}</el-button><el-button type="primary" @click="saveModule">{{ $t('common.confirm') }}</el-button></template>
    </el-dialog>

    <el-dialog v-model="moveDialogVisible" :title="movingModule ? $t('testcase.moveModule') : $t('testcase.moveCases')" width="620px">
      <el-form label-position="top">
        <el-form-item :label="$t('testcase.selectModule')">
          <el-tree
            class="move-module-tree"
            :data="moveModuleOptions"
            :props="{ label: 'name', children: 'children' }"
            node-key="id"
            :current-node-key="moveTargetModule"
            :default-expanded-keys="moveModuleExpandedKeys"
            highlight-current
            @node-click="handleMoveModuleSelect"
          />
        </el-form-item>
      </el-form>
      <template #footer><el-button @click="moveDialogVisible = false">{{ $t('common.cancel') }}</el-button><el-button type="primary" :loading="isMoving" @click="confirmMove">{{ movingModule ? $t('testcase.moveModule') : $t('testcase.moveCases') }}</el-button></template>
    </el-dialog>

    <el-dialog v-model="copyDialogVisible" :title="$t('testcase.copyCases')" width="620px">
      <el-form label-position="top">
        <el-form-item :label="$t('testcase.selectModule')">
          <el-tree
            class="move-module-tree"
            :data="moveModuleOptions"
            :props="{ label: 'name', children: 'children' }"
            node-key="id"
            :current-node-key="copyTargetModule"
            :default-expanded-keys="moveModuleExpandedKeys"
            highlight-current
            @node-click="handleCopyModuleSelect"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="copyDialogVisible = false">{{ $t('common.cancel') }}</el-button>
        <el-button type="primary" :loading="isCopying" @click="confirmCopy">{{ $t('common.confirm') }}</el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="batchOperationDialogVisible"
      :title="$t('testcase.batchOperation')"
      :show-close="!isUpdatingBatch"
      :close-on-click-modal="!isUpdatingBatch"
      :close-on-press-escape="!isUpdatingBatch"
      width="420px"
    >
      <p class="batch-dialog-hint">{{ $t('testcase.batchUpdateScope', { count: batchTargetIds?.length ?? selectedCount }) }}</p>
      <el-form class="batch-dialog-form" label-position="left" label-width="auto" :disabled="isUpdatingBatch || !batchTargetIds?.length">
        <el-form-item :label="$t('testcase.automatability')">
          <el-select v-model="batchForm.automatability" clearable :placeholder="$t('testcase.batchUpdatePlaceholder')">
            <el-option :label="$t('common.yes')" :value="true" />
            <el-option :label="$t('common.no')" :value="false" />
          </el-select>
        </el-form-item>
        <el-form-item :label="$t('testcase.priority')">
          <el-select v-model="batchForm.priority" clearable :placeholder="$t('testcase.selectPriority')">
            <el-option v-for="priority in PRIORITY_OPTIONS" :key="priority" :label="getPriorityText(priority)" :value="priority" />
          </el-select>
        </el-form-item>
        <el-form-item :label="$t('testcase.testType')">
          <el-select v-model="batchForm.test_type" clearable :placeholder="$t('testcase.selectTestType')">
            <el-option v-for="type in TEST_TYPE_OPTIONS" :key="type" :label="getTypeText(type)" :value="type" />
          </el-select>
        </el-form-item>
        <el-form-item :label="$t('testcase.maintainer')">
          <UserSelect
            v-model="batchForm.maintainer_id"
            clearable
            :options="batchMaintainers"
            :loading="loadingBatchMaintainers"
            :placeholder="$t('testcase.batchUpdatePlaceholder')"
            :no-data-text="$t(batchMaintainerLoadFailed ? 'testcase.batchMaintainersFailed' : 'testcase.batchNoMaintainers')"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button :disabled="isUpdatingBatch" @click="batchOperationDialogVisible = false">{{ $t('common.cancel') }}</el-button>
        <el-button
          type="primary"
          :disabled="!batchTargetIds?.length || !Object.keys(batchUpdates).length"
          :loading="isUpdatingBatch"
          @click="confirmBatchOperation"
        >{{ $t('common.confirm') }}</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="linkPlanDialogVisible" :title="$t('testcase.linkTestPlan')" width="520px">
      <el-form label-position="top">
        <el-form-item :label="$t('testcase.selectTestPlan')">
          <el-select
            v-model="selectedPlanId"
            filterable
            clearable
            style="width: 100%"
            :loading="loadingPlans"
            :placeholder="$t('testcase.selectTestPlan')"
          >
            <el-option
              v-for="plan in availablePlans"
              :key="plan.id"
              :label="plan.name"
              :value="plan.id"
            />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="linkPlanDialogVisible = false">{{ $t('common.cancel') }}</el-button>
        <el-button type="primary" :loading="isLinkingPlan" @click="confirmLinkPlan">{{ $t('common.confirm') }}</el-button>
      </template>
    </el-dialog>

    <!-- 新建 / 编辑用例：共用弹窗组件，不再跳转到独立页面 -->
    <TestCaseFormDialog
      v-model="formDialogVisible"
      :test-case-id="editingCaseId"
      :project-id="formDialogProjectId"
      :module-id="formDialogModuleId"
      :initial-modules="moduleTree"
      :initial-modules-project-id="moduleProjectId"
      :navigation-cases="formNavigationCases"
      :current-case-index="formCurrentCaseIndex"
      :initial-automation-links="formEditingCase?.automation_links"
      @navigate="navigateFormCase"
      @saved="onCaseFormSaved"
    />

    <el-dialog
      v-model="importDialogVisible"
      :title="$t('testcase.importDialogTitle')"
      width="560px"
    >
      <el-alert
        type="info"
        :closable="false"
        show-icon
        class="import-alert"
      >
        <template #title>
          <div class="import-alert-content">
            <span>{{ $t('testcase.uploadTip') }}</span>
            <el-button link type="primary" @click="downloadImportTemplate">
              {{ $t('testcase.downloadImportTemplate') }}
            </el-button>
          </div>
        </template>
      </el-alert>

      <el-form label-width="100px">
        <el-form-item :label="$t('testcase.importProject')">
          <el-select
            v-model="importForm.projectId"
            style="width: 100%"
            :placeholder="$t('testcase.selectImportProject')"
            filterable
          >
            <el-option
              v-for="project in projects"
              :key="project.id"
              :label="project.name"
              :value="project.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item :label="$t('testcase.selectImportFile')">
          <el-upload
            ref="importUploadRef"
            class="import-upload"
            drag
            action="#"
            :auto-upload="false"
            :limit="1"
            accept=".xlsx"
            :show-file-list="false"
            :before-upload="beforeImportUpload"
            :on-change="handleImportFileChange"
            :on-exceed="handleImportFileExceed"
          >
            <el-icon class="el-icon--upload"><Upload /></el-icon>
            <div class="el-upload__text">
              {{ $t('testcase.chooseFile') }}
            </div>
            <template #tip>
              <div class="el-upload__tip">
                {{ $t('testcase.selectedFile') }}: {{ selectedImportFile?.name || '-' }}
              </div>
            </template>
          </el-upload>
        </el-form-item>
      </el-form>

      <template #footer>
        <el-button @click="importDialogVisible = false">{{ $t('common.cancel') }}</el-button>
        <el-button type="primary" :loading="isCreatingImport" @click="submitImport">
          {{ isCreatingImport ? $t('testcase.uploading') : $t('common.confirm') }}
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
defineOptions({ name: 'TestCaseList' })

import { ref, onMounted, onUnmounted, onActivated, onDeactivated, computed, nextTick } from 'vue'
import { onBeforeRouteLeave, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { ElMessage, ElMessageBox, ElLoading } from 'element-plus'
import { Plus, Search, Download, Delete, Edit, Upload, Folder, FolderOpened, MoreFilled, Loading, Monitor, Link } from '@element-plus/icons-vue'
import ResizableSplitPane from '@/components/ResizableSplitPane.vue'
import AutomationCaseLinks from '@/components/testcases/AutomationCaseLinks.vue'
import TestCaseFormDialog from '@/components/testcases/TestCaseFormDialog.vue'
import api from '@/utils/api'
import UserSelect from '@/components/UserSelect.vue'
import { getProjectMembers } from '@/api/projects'
import {
  bulkUpdateTestCases,
  deleteTestCase as deleteTestCaseApi,
  bulkDeleteTestCases as bulkDeleteTestCasesApi,
  deleteTestCaseModule as deleteTestCaseModuleApi
} from '@/api/testcases'
import dayjs from 'dayjs'
import * as XLSX from 'xlsx'
import { getPreferredProjectId, rememberSelectedProject } from '@/utils/projectSelection'
import { formatStepPairs } from '@/utils/testcaseSteps'
import { findModulePath, mergeTestCaseRows } from '@/utils/testcaseListState.mjs'

const { t, locale } = useI18n()
const router = useRouter()
const PRIORITY_OPTIONS = ['low', 'medium', 'high', 'critical']
const TEST_TYPE_OPTIONS = ['functional', 'integration', 'api', 'ui', 'performance', 'security']
// 页面被 keep-alive 缓存时，先关闭 teleport 到 body 的 tooltip，避免离开列表后引用旧节点。
const tooltipsDisabled = ref(false)
const disableTooltips = () => {
  tooltipsDisabled.value = true
}
const enableTooltips = () => {
  tooltipsDisabled.value = false
}
onBeforeRouteLeave(disableTooltips)
onDeactivated(disableTooltips)
onActivated(enableTooltips)
// 新建 / 编辑用例弹窗状态：testCaseId 为空表示新建
const formDialogVisible = ref(false)
const editingCaseId = ref(null)
const formNavigationCases = ref([])
const formDialogProjectId = ref(null)
const formDialogModuleId = ref(null)
const loading = ref(false)
// 左侧模块树及其统计数据的加载状态，页面进入时先展示，直到首轮数据请求完成
const moduleTreeLoading = ref(true)
const sidebarWidth = ref(280)
const moduleTree = ref([])
const moduleTreeRef = ref(null)
const expandedModuleKeys = ref([])
const moduleProjectId = ref('')
const moduleSearch = ref('')
const selectedModule = ref('')
// 仅恢复用例列表本页的模块筛选，避免刷新后丢失用户正在查看的目录。
const MODULE_SELECTION_STORAGE_KEY = 'testcase-list-module-selection'
const getModuleSelectionStorageKey = () => {
  const user = JSON.parse(localStorage.getItem('user') || '{}')
  return `${MODULE_SELECTION_STORAGE_KEY}:${user.id || 'anonymous'}`
}
const rememberModuleSelection = () => {
  try {
    sessionStorage.setItem(getModuleSelectionStorageKey(), JSON.stringify({
      projectId: moduleProjectId.value,
      moduleId: selectedModule.value,
      expandedKeys: expandedModuleKeys.value
    }))
  } catch (error) {
    console.warn('保存用例列表模块筛选失败:', error)
  }
}
const restoreModuleSelection = () => {
  try {
    const saved = JSON.parse(sessionStorage.getItem(getModuleSelectionStorageKey()) || 'null')
    if (!saved || !projects.value.some(project => String(project.id) === String(saved.projectId))) return null
    return saved
  } catch (error) {
    console.warn('读取用例列表模块筛选失败:', error)
    return null
  }
}
// 筛选条件按用户持久化，离开页面或刷新后仍恢复上次的查询条件。
const TESTCASE_FILTER_STORAGE_KEY = 'testcase-list-filters'
const getTestcaseFilterStorageKey = () => {
  const user = JSON.parse(localStorage.getItem('user') || '{}')
  return `${TESTCASE_FILTER_STORAGE_KEY}:${user.id || 'anonymous'}`
}
const rememberTestcaseFilters = () => {
  try {
    localStorage.setItem(getTestcaseFilterStorageKey(), JSON.stringify({
      search: searchText.value,
      priority: priorityFilter.value,
      automatability: automatabilityFilter.value,
      maintainer: maintainerFilter.value,
      dateRange: dateRange.value
    }))
  } catch (error) {
    console.warn('保存用例列表筛选失败:', error)
  }
}
const restoreTestcaseFilters = () => {
  try {
    const saved = JSON.parse(localStorage.getItem(getTestcaseFilterStorageKey()) || 'null')
    if (!saved || typeof saved !== 'object') return
    searchText.value = typeof saved.search === 'string' ? saved.search : ''
    priorityFilter.value = typeof saved.priority === 'string' ? saved.priority : ''
    automatabilityFilter.value = typeof saved.automatability === 'string' ? saved.automatability : ''
    maintainerFilter.value = saved.maintainer ?? ''
    dateRange.value = Array.isArray(saved.dateRange) && saved.dateRange.length === 2 ? saved.dateRange : null
  } catch (error) {
    console.warn('读取用例列表筛选失败:', error)
  }
}
const includeChildModules = ref(true)
const allProjectCount = ref(0)
const unassignedCount = ref(0)
const moduleDialogVisible = ref(false)
const moduleEditing = ref(false)
const moduleForm = ref({ name: '', id: null, parentId: null })
const moveDialogVisible = ref(false)
const moveTargetModule = ref(null)
const isMoving = ref(false)
const movingModule = ref(null)
const copyDialogVisible = ref(false)
const copyTargetModule = ref(null)
const isCopying = ref(false)
const batchOperationDialogVisible = ref(false)
const batchForm = ref({})
const batchTargetIds = ref(null)
const batchMaintainers = ref([])
const loadingBatchMaintainers = ref(false)
const batchMaintainerLoadFailed = ref(false)
const isUpdatingBatch = ref(false)
let batchDialogRequestId = 0
// 跳过空值和已清除的选项，保留「可自动化」选为否时的布尔值。
const batchUpdates = computed(() => Object.fromEntries(
  Object.entries(batchForm.value).filter(([, value]) => value != null && value !== '')
))
const linkPlanDialogVisible = ref(false)
const selectedPlanId = ref(null)
const availablePlans = ref([])
const loadingPlans = ref(false)
const isLinkingPlan = ref(false)
const isReorderingModules = ref(false)
// 列表滚动加载的 IntersectionObserver 实例（哨兵元素进入视口时加载下一页）
let sentinelObserver = null
// 输入搜索或切换项目时，只允许最新请求更新列表和模块统计。
let listRequestId = 0
let moduleRequestId = 0
const filteredModuleTree = computed(() => {
  const keyword = moduleSearch.value.trim().toLocaleLowerCase()
  if (!keyword && !hasListFilters.value) return moduleTree.value
  const filterNodes = (nodes) => nodes.reduce((matches, node) => {
    const children = filterNodes(node.children || [])
    // 筛选后保留有匹配用例的分支，以及当前选中目录的路径，避免空结果时丢失定位。
    if (hasListFilters.value && !node.count && !children.length && String(node.id) !== selectedModule.value) return matches
    // 模块 ID 精确匹配，名称继续模糊匹配；保留命中模块的完整祖先路径。
    if (!keyword || String(node.id) === keyword || node.name.toLocaleLowerCase().includes(keyword) || children.length) {
      matches.push({ ...node, children })
    }
    return matches
  }, [])
  return filterNodes(moduleTree.value)
})
const visibleExpandedModuleKeys = computed(() => {
  if (!moduleSearch.value.trim()) return expandedModuleKeys.value
  // 搜索时展开结果的所有父级，清空搜索后恢复原有展开状态。
  const keys = []
  const collectParents = nodes => nodes.forEach(node => {
    if (node.children?.length) {
      keys.push(node.id)
      collectParents(node.children)
    }
  })
  collectParents(filteredModuleTree.value)
  return keys
})
const testcases = ref([])
const projects = ref([])
const maintainers = ref([])
const currentPage = ref(1)
const total = ref(0)
const automationSummary = ref({ total: 0, automatable_total: 0, ui_linked: 0, api_linked: 0, ui_rate: 0, api_rate: 0 })
const tableRef = ref(null)
const loadMoreSentinel = ref(null)
const loadingMore = ref(false)
// 表头全选后置为 true：表示"全部用例"（已加载 + 后续滚动加载的）都处于勾选状态
const selectAllMode = ref(false)
// 程序化勾选新加载行时，避免 selection-change 把 selectAllMode 误判为取消全选
const syncingSelection = ref(false)
const hasMore = computed(() => testcases.value.length < total.value)
const updateAutomationLinks = (row, links) => {
  const previous = row.automation_links || []
  const countByType = (items, type) => items.filter(link => link.type === type).length
  const uiDelta = countByType(links, 'ui_test_case') - countByType(previous, 'ui_test_case')
  const apiDelta = countByType(links, 'api_scenario_case') - countByType(previous, 'api_scenario_case')
  row.automation_links = links
  automationSummary.value = {
    ...automationSummary.value,
    ui_linked: Math.max(0, automationSummary.value.ui_linked + uiDelta),
    api_linked: Math.max(0, automationSummary.value.api_linked + apiDelta),
    ui_rate: automationSummary.value.automatable_total
      ? Math.round((automationSummary.value.ui_linked + uiDelta) / automationSummary.value.automatable_total * 1000) / 10
      : 0,
    api_rate: automationSummary.value.automatable_total
      ? Math.round((automationSummary.value.api_linked + apiDelta) / automationSummary.value.automatable_total * 1000) / 10
      : 0
  }
}
const updateAutomationEligibility = (row, canAutomate) => {
  const previous = row.automatability !== false
  const next = canAutomate !== false
  if (previous === next) return
  const delta = next ? 1 : -1
  const summary = automationSummary.value
  const automatableTotal = summary.automatable_total + delta
  row.automatability = next
  automationSummary.value = {
    ...summary,
    automatable_total: automatableTotal,
    ui_rate: automatableTotal ? Math.round(summary.ui_linked / automatableTotal * 1000) / 10 : 0,
    api_rate: automatableTotal ? Math.round(summary.api_linked / automatableTotal * 1000) / 10 : 0
  }
}
const formCurrentCaseIndex = computed(() => formNavigationCases.value.findIndex(item => String(item.id) === String(editingCaseId.value)))
const formEditingCase = computed(() => formNavigationCases.value[formCurrentCaseIndex.value] || null)
const LIST_PAGE_SIZE = 50
const MAX_PAGE_SIZE = 100
// 批量删除接口单次最多 5000 个 id（与后端 max_batch_size 保持一致），超出则分块提交
const BULK_DELETE_CHUNK_SIZE = 5000
const searchText = ref('')
// 由左侧模块树选中的项目驱动，不再单独提供项目筛选器
const projectFilter = ref('')
const priorityFilter = ref('')
const automatabilityFilter = ref('')
const maintainerFilter = ref('')
// 创建日期范围筛选：['YYYY-MM-DD', 'YYYY-MM-DD']
const dateRange = ref(null)
const hasListFilters = computed(() => Boolean(
  searchText.value.trim() || priorityFilter.value || automatabilityFilter.value || maintainerFilter.value
  || (Array.isArray(dateRange.value) && dateRange.value.length === 2)
))
// 表头排序状态：prop 为后端可排序字段（id / priority / updated_at），order 为 ascending / descending
const sortParams = ref({ prop: '', order: '' })
const selectedTestCases = ref([])
// 实际已选条数：表头全选模式下代表"全部匹配用例"（含尚未滚动加载出来的），否则为已勾选行数
const selectedCount = computed(() => (selectAllMode.value ? total.value : selectedTestCases.value.length))
const isDeleting = ref(false)
const importDialogVisible = ref(false)
const isCreatingImport = ref(false)
const selectedImportFile = ref(null)
const importUploadRef = ref(null)
const importForm = ref({
  projectId: ''
})
// 列表和模块统计共用右侧筛选；模块统计不受当前目录、分页和排序影响。
const buildCaseFilterParams = () => {
  const params = {
    search: searchText.value,
    project: projectFilter.value,
    priority: priorityFilter.value,
    automatability: automatabilityFilter.value,
    maintainer: maintainerFilter.value
  }
  if (Array.isArray(dateRange.value) && dateRange.value.length === 2) {
    params.start_date = dateRange.value[0]
    params.end_date = dateRange.value[1]
  }
  return params
}

// 滚动加载、全选取数、导出复用完整列表查询参数。
const buildListParams = (page, size) => {
  const params = { ...buildCaseFilterParams(), page, page_size: size }
  if (selectedModule.value) {
    params.module = selectedModule.value
    if (includeChildModules.value && selectedModule.value !== 'none') params.include_children = 'true'
  }
  if (sortParams.value.prop && sortParams.value.order) {
    params.ordering = `${sortParams.value.order === 'ascending' ? '' : '-'}${sortParams.value.prop}`
  }
  return params
}

const fetchTestCases = async () => {
  const requestId = ++listRequestId
  loading.value = true
  try {
    const response = await api.get('/testcases/', { params: buildListParams(1, LIST_PAGE_SIZE) })
    if (requestId !== listRequestId) return
    testcases.value = response.data.results || []
    total.value = response.data.count || 0
    if (!moduleProjectId.value) allProjectCount.value = total.value
    automationSummary.value = response.data.automation_summary || automationSummary.value
    // 详情页需要复用当前列表的筛选结果，保存已加载行作为导航和编辑弹窗左侧列表。
    saveDetailNavigationContext()
    currentPage.value = 1
    selectAllMode.value = false
    selectedTestCases.value = []
    await nextTick()
    observeLoadMoreSentinel()
  } catch (error) {
    if (requestId === listRequestId) ElMessage.error(t('testcase.fetchListFailed'))
  } finally {
    if (requestId === listRequestId) loading.value = false
  }
}

// 滚动加载下一页，追加到现有列表（不重置已加载数据与勾选）
const loadMore = async () => {
  if (loading.value || loadingMore.value || !hasMore.value) return
  loadingMore.value = true
  const requestId = listRequestId
  const nextPage = currentPage.value + 1
  const keepSelectAll = selectAllMode.value
  try {
    const response = await api.get('/testcases/', { params: buildListParams(nextPage, LIST_PAGE_SIZE) })
    if (requestId !== listRequestId) return
    const results = response.data.results || []
    if (!results.length) {
      // 后端已无更多数据，收敛总数避免无限触发
      total.value = testcases.value.length
      return
    }
    if (keepSelectAll) syncingSelection.value = true
    // 新建后分页边界会移动；原地去重合并，保留已加载行和勾选状态。
    const added = mergeTestCaseRows(testcases.value, results, buildListParams().ordering)
    currentPage.value = nextPage
    if (typeof response.data.count === 'number') total.value = response.data.count
    if (response.data.automation_summary) automationSummary.value = response.data.automation_summary
    saveDetailNavigationContext()
    if (keepSelectAll) {
      await nextTick()
      added.forEach(row => tableRef.value?.toggleRowSelection(row, true))
      await nextTick()
      selectedTestCases.value = tableRef.value?.getSelectionRows() || selectedTestCases.value
      selectAllMode.value = true
    }
  } catch (error) {
    if (requestId === listRequestId) ElMessage.error(t('testcase.fetchListFailed'))
  } finally {
    loadingMore.value = false
    syncingSelection.value = false
    // 重新观察：若加载后哨兵仍在可视区域（视口未填满），继续加载下一页
    resetLoadMoreSentinelObserver()
  }
}

const observeLoadMoreSentinel = () => {
  if (sentinelObserver) {
    sentinelObserver.disconnect()
    sentinelObserver = null
  }
  const element = loadMoreSentinel.value
  if (!element || typeof IntersectionObserver === 'undefined') return
  sentinelObserver = new IntersectionObserver((entries) => {
    if (entries.some(entry => entry.isIntersecting)) loadMore()
  })
  sentinelObserver.observe(element)
}

const resetLoadMoreSentinelObserver = () => {
  const element = loadMoreSentinel.value
  if (!sentinelObserver || !element) return
  sentinelObserver.unobserve(element)
  sentinelObserver.observe(element)
}

// 按当前筛选条件拉取全部用例（用于"全选"后执行批量操作/导出）
const fetchAllMatchingTestCases = async () => {
  const allTestCases = []
  let page = 1
  while (true) {
    const { data } = await api.get('/testcases/', { params: buildListParams(page, MAX_PAGE_SIZE) })
    const results = data.results || []
    allTestCases.push(...results)
    if (!results.length || results.length < MAX_PAGE_SIZE || allTestCases.length >= (data.count || 0)) break
    page += 1
  }
  return allTestCases
}

// 批量操作实际作用的对象：全选模式下取全部用例，否则取已勾选的行
const resolveSelectedForAction = async () => {
  if (selectAllMode.value && hasMore.value) return fetchAllMatchingTestCases()
  return selectedTestCases.value
}

onUnmounted(() => {
  sentinelObserver?.disconnect()
  sentinelObserver = null
})

const handleSearch = () => {
  handleFilter()
}

const handleFilter = () => {
  rememberTestcaseFilters()
  fetchTestCases()
  loadModuleTree()
}

// 表头排序变化：排序由后端完成（列表为分页 + 滚动加载，前端排序只能覆盖已加载数据）
const handleSortChange = ({ prop, order }) => {
  sortParams.value = { prop: prop || '', order: order || '' }
  fetchTestCases()
}

const moveModuleOptions = computed(() => {
  return [{ id: '__root__', name: t('testcase.noParentModule'), children: moduleTree.value }]
})
const moveModuleExpandedKeys = computed(() => ['__root__', ...expandedModuleKeys.value])
const handleMoveModuleSelect = node => {
  moveTargetModule.value = node.id
}
const handleCopyModuleSelect = node => {
  copyTargetModule.value = node.id
}
const applyExpandedModuleKeys = () => {
  visibleExpandedModuleKeys.value.forEach(moduleId => moduleTreeRef.value?.getNode(moduleId)?.expand())
}
const loadModuleTree = async () => {
  const requestId = ++moduleRequestId
  if (!moduleProjectId.value) {
    moduleTree.value = []
    allProjectCount.value = 0
    unassignedCount.value = 0
    moduleTreeLoading.value = false
    return
  }
  moduleTreeLoading.value = true
  try {
    // 在服务端统计全部匹配用例，避免仅按已加载的分页数据计算目录数量。
    const { data } = await api.get('/testcases/modules/', {
      params: { ...buildCaseFilterParams(), project: moduleProjectId.value, include_unassigned: 'true' }
    })
    if (requestId !== moduleRequestId) return
    moduleTree.value = data.modules || []
    unassignedCount.value = data.unassigned_count || 0
    allProjectCount.value = unassignedCount.value + moduleTree.value.reduce((sum, node) => sum + node.count, 0)
    await nextTick()
    applyExpandedModuleKeys()
  } catch (error) {
    if (requestId === moduleRequestId) ElMessage.error(t('testcase.fetchModulesFailed'))
  } finally {
    if (requestId === moduleRequestId) moduleTreeLoading.value = false
  }
}
const handleModuleExpand = (module) => {
  // 搜索期间的临时展开/折叠不写入模块树的持久化状态。
  if (moduleSearch.value.trim()) return
  if (!expandedModuleKeys.value.includes(module.id)) {
    expandedModuleKeys.value = [...expandedModuleKeys.value, module.id]
  }
  rememberModuleSelection()
}
const handleModuleCollapse = (module) => {
  if (moduleSearch.value.trim()) return
  const collapsedIds = new Set()
  const collectDescendantIds = (node) => {
    collapsedIds.add(node.id)
    ;(node.children || []).forEach(collectDescendantIds)
  }
  collectDescendantIds(module)
  expandedModuleKeys.value = expandedModuleKeys.value.filter(id => !collapsedIds.has(id))
  rememberModuleSelection()
}
const allowModuleDrop = (draggingNode, dropNode, dropType) => {
  return !moduleSearch.value.trim()
    && !hasListFilters.value
    && !isReorderingModules.value
    && ['prev', 'next'].includes(dropType)
    && draggingNode.data.parent_id === dropNode.data.parent_id
}
const findModuleSiblings = (nodes, parentId) => {
  if (parentId === null || parentId === undefined) return nodes
  for (const node of nodes) {
    if (node.id === parentId) return node.children || []
    const children = findModuleSiblings(node.children || [], parentId)
    if (children.length) return children
  }
  return []
}
const handleModuleDrop = async (draggingNode) => {
  const siblings = findModuleSiblings(moduleTree.value, draggingNode.data.parent_id)
  isReorderingModules.value = true
  try {
    await api.post('/testcases/modules/reorder/', {
      project_id: moduleProjectId.value,
      parent_id: draggingNode.data.parent_id,
      module_ids: siblings.map(module => module.id)
    })
    await loadModuleTree()
    ElMessage.success(t('testcase.moduleOrderSaved'))
  } catch (error) {
    await loadModuleTree()
    ElMessage.error(t('testcase.moduleOrderSaveFailed'))
  } finally {
    isReorderingModules.value = false
  }
}
const handleModuleProjectChange = () => {
  rememberSelectedProject(moduleProjectId.value, projects.value)
  selectedModule.value = ''
  expandedModuleKeys.value = []
  rememberModuleSelection()
  moduleTreeRef.value?.setCurrentKey(null)
  projectFilter.value = moduleProjectId.value || ''
  if (!moduleProjectId.value) { allProjectCount.value = 0; unassignedCount.value = 0 }
  handleFilter()
}
const selectModule = (id) => {
  selectedModule.value = id
  rememberModuleSelection()
  moduleTreeRef.value?.setCurrentKey(id && id !== 'none' ? Number(id) : null)
  projectFilter.value = moduleProjectId.value || ''
  fetchTestCases()
}
const openModuleDialog = (parent = null) => {
  moduleEditing.value = Boolean(parent?.id && parent?.rename)
  moduleForm.value = { name: moduleEditing.value ? parent.name : '', id: moduleEditing.value ? parent.id : null, parentId: parent?.id || null }
  moduleDialogVisible.value = true
}
const handleModuleCommand = async (command, module) => {
  if (command === 'child') return openModuleDialog(module)
  if (command === 'rename') return openModuleDialog({ ...module, rename: true })
  if (command === 'move') { movingModule.value = module; moveTargetModule.value = module.parent_id || '__root__'; moveDialogVisible.value = true; return }
  if (command === 'delete') {
    try { await ElMessageBox.confirm(t('testcase.deleteModuleConfirm'), t('common.warning')); await deleteTestCaseModuleApi(module.id); await loadModuleTree() }
    catch (error) { if (error !== 'cancel') ElMessage.error(error.response?.data?.detail || t('testcase.moduleDeleteFailed')) }
  }
}
const saveModule = async () => {
  try {
    if (moduleEditing.value) await api.patch(`/testcases/modules/${moduleForm.value.id}/`, { name: moduleForm.value.name })
    else await api.post('/testcases/modules/', { project_id: moduleProjectId.value, parent_id: moduleForm.value.parentId, name: moduleForm.value.name })
    moduleDialogVisible.value = false; await loadModuleTree(); ElMessage.success(t('testcase.moduleSaved'))
  } catch (error) { ElMessage.error(error.response?.data?.name || error.response?.data?.parent_id || t('testcase.moduleSaveFailed')) }
}
const openMoveDialog = () => {
  const projectsSelected = new Set(selectedTestCases.value.map(item => item.project?.id))
  if (projectsSelected.size !== 1) { ElMessage.warning(t('testcase.moveSameProject')); return }
  movingModule.value = null; moduleProjectId.value = [...projectsSelected][0]; loadModuleTree(); moveTargetModule.value = null; moveDialogVisible.value = true
}
const openCopyDialog = async () => {
  const projectsSelected = new Set(selectedTestCases.value.map(item => item.project?.id))
  if (projectsSelected.size !== 1) { ElMessage.warning(t('testcase.moveSameProject')); return }
  movingModule.value = null
  moduleProjectId.value = [...projectsSelected][0]
  copyTargetModule.value = null
  await loadModuleTree()
  copyDialogVisible.value = true
}
const confirmMove = () => movingModule.value ? moveSelectedModule() : moveSelectedCases()
const moveSelectedModule = async () => {
  isMoving.value = true
  try { await api.put(`/testcases/modules/${movingModule.value.id}/`, { parent_id: moveTargetModule.value === '__root__' ? null : moveTargetModule.value }); movingModule.value = null; moveDialogVisible.value = false; await loadModuleTree(); ElMessage.success(t('testcase.moduleMoved')) }
  catch (error) { ElMessage.error(error.response?.data?.parent_id || error.response?.data?.name || t('testcase.moveFailed')) }
  finally { isMoving.value = false }
}
const moveSelectedCases = async () => {
  isMoving.value = true
  try {
    // 全选模式下要移动的是"全部用例"，而不仅是已滚动加载出来的那部分
    const targets = await resolveSelectedForAction()
    await api.post('/testcases/move/', { testcase_ids: targets.map(item => item.id), module_id: moveTargetModule.value === '__root__' ? null : moveTargetModule.value })
    moveDialogVisible.value = false; selectedTestCases.value = []; await loadModuleTree(); await fetchTestCases(); ElMessage.success(t('testcase.casesMoved'))
  }
  catch (error) { ElMessage.error(error.response?.data?.detail || t('testcase.moveFailed')) }
  finally { isMoving.value = false }
}
const confirmCopy = async () => {
  if (!copyTargetModule.value) {
    ElMessage.warning(t('testcase.selectModule'))
    return
  }
  isCopying.value = true
  try {
    const targets = await resolveSelectedForAction()
    await api.post('/testcases/copy/', {
      testcase_ids: targets.map(item => item.id),
      module_id: copyTargetModule.value === '__root__' ? null : copyTargetModule.value
    })
    copyDialogVisible.value = false
    selectedTestCases.value = []
    selectAllMode.value = false
    await Promise.all([fetchTestCases(), loadModuleTree()])
    ElMessage.success(t('testcase.copyCasesSuccess'))
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || t('testcase.copyCasesFailed'))
  } finally {
    isCopying.value = false
  }
}
const openBatchOperationDialog = async () => {
  const requestId = ++batchDialogRequestId
  const isCurrentDialog = () => requestId === batchDialogRequestId && batchOperationDialogVisible.value
  batchForm.value = {}
  batchTargetIds.value = null
  batchMaintainers.value = []
  batchMaintainerLoadFailed.value = false
  loadingBatchMaintainers.value = true
  batchOperationDialogVisible.value = true

  try {
    // 表头全选时先获取当前筛选的全部目标，包括尚未加载的用例。
    const targets = await resolveSelectedForAction()
    if (!isCurrentDialog()) return
    batchTargetIds.value = targets.map(item => item.id)
    if (!targets.length) {
      ElMessage.warning(t('testcase.batchUpdateEmpty'))
      return
    }

    const projectId = projectFilter.value || targets[0].project.id
    const { data } = await getProjectMembers(projectId)
    if (!isCurrentDialog()) return
    const members = new Map(data.map(member => [member.id, member]))
    batchMaintainers.value = [...members.values()]
      .sort((left, right) => left.username.localeCompare(right.username))
  } catch (error) {
    if (!isCurrentDialog()) return
    if (batchTargetIds.value) batchMaintainerLoadFailed.value = true
    else ElMessage.error(t('testcase.fetchListFailed'))
  } finally {
    if (isCurrentDialog()) loadingBatchMaintainers.value = false
  }
}
const confirmBatchOperation = async () => {
  if (!batchTargetIds.value?.length || !Object.keys(batchUpdates.value).length || isUpdatingBatch.value) return

  isUpdatingBatch.value = true
  try {
    const { data } = await bulkUpdateTestCases(batchTargetIds.value, batchUpdates.value)
    batchOperationDialogVisible.value = false
    tableRef.value?.clearSelection()
    await Promise.all([fetchTestCases(), loadModuleTree()])
    ElMessage.success(t('testcase.batchUpdateSuccess', { count: data.updated }))
  } catch (error) {
    const data = error.response?.data
    ElMessage.error(data?.detail || data?.maintainer_id?.[0] || t('testcase.batchUpdateFailed'))
  } finally {
    isUpdatingBatch.value = false
  }
}
const fetchAvailablePlans = async () => {
  loadingPlans.value = true
  try {
    const plans = []
    let page = 1
    while (true) {
      const { data } = await api.get('/executions/plans/', {
        params: { page, page_size: 100, is_active: 'true' }
      })
      const rows = data.results || data || []
      plans.push(...rows.filter(plan => plan.execution_status !== 'completed'))
      if (!data.results || rows.length === 0 || page * rows.length >= (data.count || rows.length)) break
      page += 1
    }
    availablePlans.value = plans
  } catch (error) {
    availablePlans.value = []
    ElMessage.error(t('testcase.fetchTestPlansFailed'))
  } finally {
    loadingPlans.value = false
  }
}
const openLinkPlanDialog = async () => {
  selectedPlanId.value = null
  linkPlanDialogVisible.value = true
  await fetchAvailablePlans()
}
const confirmLinkPlan = async () => {
  if (!selectedPlanId.value) {
    ElMessage.warning(t('testcase.selectTestPlan'))
    return
  }
  isLinkingPlan.value = true
  try {
    const targets = await resolveSelectedForAction()
    const { data: planDetail } = await api.get(`/executions/plans/${selectedPlanId.value}/`)
    const existingIds = (planDetail.test_runs || [])
      .flatMap(run => (run.run_cases || []).map(runCase => runCase.testcase?.id))
      .filter(Boolean)
    await api.post(`/executions/plans/${selectedPlanId.value}/link_testcases/`, {
      testcases: [...new Set([...existingIds, ...targets.map(item => item.id)])]
    })
    linkPlanDialogVisible.value = false
    selectedTestCases.value = []
    selectAllMode.value = false
    ElMessage.success(t('testcase.linkTestPlanSuccess'))
  } catch (error) {
    ElMessage.error(error.response?.data?.error || t('testcase.linkTestPlanFailed'))
  } finally {
    isLinkingPlan.value = false
  }
}

const goToTestCase = (id) => {
  // 点击标题时立即进入详情页，导航快照使用当前已加载结果，避免阻塞点击并触发额外列表请求。
  saveDetailNavigationContext(testcases.value)
  router.push(`/ai-generation/testcases/${id}`)
}

// 将当前列表快照交给详情页，避免详情页重新请求后丢失列表筛选和排序状态。
const saveDetailNavigationContext = (items = testcases.value) => {
  try {
    sessionStorage.setItem('testcase-detail-navigation', JSON.stringify({
      cases: items.map(item => ({
        id: item.id,
        title: item.title,
        automation_links: item.automation_links || []
      })),
      total: total.value,
      filters: {
        search: searchText.value,
        project: projectFilter.value,
        module: selectedModule.value,
        priority: priorityFilter.value,
        maintainer: maintainerFilter.value,
        dateRange: dateRange.value,
        ordering: sortParams.value
      }
    }))
  } catch (error) {
    console.warn('保存用例详情导航上下文失败:', error)
  }
}

const goToCreateTestCase = () => {
  formDialogProjectId.value = projectFilter.value || moduleProjectId.value || getPreferredProjectId(projects.value) || null
  const selectedModuleId = Number(selectedModule.value)
  formDialogModuleId.value = selectedModuleId > 0 ? selectedModuleId : null
  editingCaseId.value = null
  formDialogVisible.value = true
}

const editTestCase = (testcase) => {
  // 列表入口保留当前已加载列表，供编辑弹窗顶部前后切换。
  formNavigationCases.value = testcases.value.map(item => ({
    id: item.id,
    title: item.title,
    automation_links: item.automation_links || []
  }))
  saveDetailNavigationContext(testcases.value)
  formDialogModuleId.value = null
  editingCaseId.value = testcase.id
  formDialogVisible.value = true
}

const navigateFormCase = (offset) => {
  const nextIndex = formCurrentCaseIndex.value + offset
  const target = formNavigationCases.value[nextIndex]
  if (target) editingCaseId.value = target.id
}

const onCaseFormSaved = async (detail, mode) => {
  if (!detail?.id) return
  const row = testcases.value.find(item => String(item.id) === String(detail.id))
  if (row) {
    // 更新接口不一定返回自动化关联，保留当前快照中的已有关联。
    const automationLinks = row.automation_links
    updateAutomationEligibility(row, detail.automatability)
    Object.assign(row, detail)
    if (automationLinks && !detail.automation_links) row.automation_links = automationLinks
  }
  if (mode === 'create') {
    try {
      // 让后端按与列表完全相同的筛选规则判断新用例是否属于当前结果。
      const params = { ...buildListParams(1, 1), id: detail.id }
      const { data } = await api.get('/testcases/', { params })
      const createdRow = (data.results || [])[0]
      if (createdRow) {
        mergeTestCaseRows(testcases.value, [createdRow], params.ordering || '-created_at')
        total.value += 1
        automationSummary.value.total += 1
        if (createdRow.automatability) automationSummary.value.automatable_total += 1
        if (selectAllMode.value) {
          syncingSelection.value = true
          await nextTick()
          tableRef.value?.toggleRowSelection(createdRow, true)
          selectedTestCases.value = tableRef.value?.getSelectionRows() || selectedTestCases.value
          syncingSelection.value = false
        }
      }
    } catch (error) {
      console.warn('更新新建用例列表失败:', error)
    }
  }
  const snapshot = formNavigationCases.value.find(item => String(item.id) === String(detail.id))
  if (snapshot) {
    snapshot.title = detail.title
    if (detail.automation_links) snapshot.automation_links = detail.automation_links
  }
  saveDetailNavigationContext(testcases.value)
  // 新建或编辑可能改变筛选命中情况，目录计数交给服务端按当前条件重新统计。
  await loadModuleTree()
}

const deleteTestCase = async (testcase) => {
  try {
    await ElMessageBox.confirm(t('testcase.deleteConfirm'), t('common.warning'), {
      confirmButtonText: t('common.confirm'),
      cancelButtonText: t('common.cancel'),
      type: 'warning'
    })
    
    await deleteTestCaseApi(testcase.id)
    ElMessage.success(t('testcase.deleteSuccess'))
    // 原地移除，保持已滚动加载的列表与其余勾选状态不被重置
    const rowIndex = testcases.value.findIndex(item => item.id === testcase.id)
    if (rowIndex > -1) testcases.value.splice(rowIndex, 1)
    selectedTestCases.value = selectedTestCases.value.filter(item => item.id !== testcase.id)
    total.value = Math.max(0, total.value - 1)
    await loadModuleTree()
  } catch (error) {
    if (error !== 'cancel') {
      ElMessage.error(t('testcase.deleteFailed'))
    }
  }
}

// 处理选择变化
const handleSelectionChange = (selection) => {
  selectedTestCases.value = selection
  // 程序化勾选新加载的行时跳过，避免把"全选"误判成"取消全选"
  if (syncingSelection.value) return
  // 取消掉任意一行即退出全选模式
  if (selection.length < testcases.value.length) selectAllMode.value = false
}

// 表头全选：勾选当前已加载的全部用例，并标记为"全选"，后续滚动加载的行会自动勾选
const handleSelectAll = (selection) => {
  selectAllMode.value = selection.length > 0
}

// 批量删除：调用批量删除接口，一次请求删除多条（超过后端单次上限时按块提交）
const batchDeleteTestCases = async () => {
  if (selectedTestCases.value.length === 0) {
    ElMessage.warning(t('testcase.selectFirst'))
    return
  }

  let loadingInstance = null
  try {
    // 全选模式下删除的是"全部用例"，先取回完整 id 列表再确认
    const targets = await resolveSelectedForAction()
    if (targets.length === 0) {
      ElMessage.warning(t('testcase.selectFirst'))
      return
    }

    await ElMessageBox.confirm(
      t('testcase.batchDeleteConfirm', { count: targets.length }),
      t('common.warning'),
      {
        confirmButtonText: t('common.confirm'),
        cancelButtonText: t('common.cancel'),
        type: 'warning'
      }
    )

    isDeleting.value = true
    let successCount = 0
    let failCount = 0

    if (targets.length > 20) {
      loadingInstance = ElLoading.service({
        lock: true,
        text: t('testcase.batchDeleting', { total: targets.length })
      })
    }

    const ids = targets.map(item => item.id)
    for (let start = 0; start < ids.length; start += BULK_DELETE_CHUNK_SIZE) {
      const chunk = ids.slice(start, start + BULK_DELETE_CHUNK_SIZE)
      try {
        const { data } = await bulkDeleteTestCasesApi(chunk)
        successCount += data?.deleted ?? 0
        failCount += data?.skipped ?? 0
      } catch (error) {
        console.error('Bulk delete chunk failed:', error)
        failCount += chunk.length
      }
    }

    // 显示删除结果
    if (successCount > 0) {
      if (failCount > 0) {
        ElMessage.success(t('testcase.batchDeletePartialSuccess', { successCount, failCount }))
      } else {
        ElMessage.success(t('testcase.batchDeleteSuccess', { successCount }))
      }
    } else {
      ElMessage.error(t('testcase.batchDeleteFailed'))
    }

    // 清空选择并重新加载列表
    selectAllMode.value = false
    selectedTestCases.value = []
    await Promise.all([fetchTestCases(), loadModuleTree()])

  } catch (error) {
    if (error !== 'cancel') {
      console.error('Batch delete failed:', error)
      ElMessage.error(t('testcase.batchDeleteError') + ': ' + (error.message || t('common.error')))
    }
  } finally {
    loadingInstance?.close()
    isDeleting.value = false
  }
}

const getPriorityText = (priority) => {
  return PRIORITY_OPTIONS.includes(priority) ? t(`testcase.${priority}`) : priority
}

const getTypeText = (type) => {
  return TEST_TYPE_OPTIONS.includes(type) ? t(`testcase.${type}`) : '-'
}

const formatDate = (dateString) => {
  return dayjs(dateString).format('YYYY-MM-DD HH:mm')
}

// 将HTML的<br>标签转换为换行符（用于Excel导出）
const convertBrToNewline = (text) => {
  if (!text) return ''
  return text.replace(/<br\s*\/?>/gi, '\n')
}

// 将富文本备注转换为纯文本，便于写入 Excel 单元格。
const getNotesText = (html) => {
  if (!html) return ''
  const parsed = new DOMParser().parseFromString(html, 'text/html')
  const readNode = (node) => {
    if (node.nodeType === Node.TEXT_NODE) return node.nodeValue || ''
    if (node.nodeType !== Node.ELEMENT_NODE) return ''
    if (node.tagName === 'BR') return '\n'
    if (node.tagName === 'IMG') return '[图片]'

    const content = [...node.childNodes].map(readNode).join('')
    return ['P', 'H2', 'H3', 'LI'].includes(node.tagName) ? `${content}\n` : content
  }
  return readNode(parsed.body).replace(/[ \t]+\n/g, '\n').replace(/\n{3,}/g, '\n\n').trim()
}

// 根据模块树还原每条用例的完整模块路径，导出时按实际最大层级生成列。
const getExportModulePaths = async (testCases) => {
  const projectIds = [...new Set(testCases
    .filter(testcase => testcase.module)
    .map(testcase => testcase.project?.id || testcase.module.project_id)
    .filter(Boolean))]
  const modulePaths = new Map()

  await Promise.all(projectIds.map(async (projectId) => {
    const { data } = await api.get('/testcases/modules/', { params: { project: projectId } })
    const collectPaths = (modules, parentPath = []) => {
      modules.forEach((module) => {
        const path = [...parentPath, module.name]
        modulePaths.set(`${projectId}:${module.id}`, path)
        collectPaths(module.children || [], path)
      })
    }
    collectPaths(data)
  }))

  return testCases.map((testcase) => {
    const projectId = testcase.project?.id || testcase.module?.project_id
    const key = `${projectId}:${testcase.module?.id}`
    return testcase.module ? (modulePaths.get(key) || [testcase.module.name]) : []
  })
}

const exportToExcel = async () => {
  try {
    loading.value = true

    // 确定要导出的数据：全选模式或未勾选时，导出当前筛选条件下的全部用例
    const useSelection = selectedTestCases.value.length > 0 && !selectAllMode.value
    const testCasesToExport = useSelection
      ? selectedTestCases.value
      : await fetchAllMatchingTestCases()

    if (testCasesToExport.length === 0) {
      ElMessage.warning(t('testcase.noDataToExport'))
      loading.value = false
      return
    }

    // 创建工作簿
    const workbook = XLSX.utils.book_new()
    const modulePaths = await getExportModulePaths(testCasesToExport)
    const moduleLevelLabels = ['一', '二', '三', '四', '五', '六', '七', '八']
    const moduleLevelCount = Math.max(0, ...modulePaths.map(path => path.length))
    const moduleHeaders = Array.from({ length: moduleLevelCount }, (_, index) => (
      t('testcase.excelModuleLevel', {
        level: locale.value.startsWith('zh') ? moduleLevelLabels[index] : index + 1
      })
    ))

    // 准备Excel数据
    const worksheetData = [
      [t('testcase.excelNumber'), ...moduleHeaders, t('testcase.excelTitle'), t('testcase.excelPreconditions'), t('testcase.excelSteps'), t('testcase.excelExpectedResult'), t('testcase.excelPriority'), t('testcase.excelTestType'), t('testcase.excelAuthor'), t('testcase.excelCreatedAt'), t('testcase.updatedAt'), t('testcase.excelNotes')]
    ]

    testCasesToExport.forEach((testcase, index) => {
      const { stepsText, expectedText } = formatStepPairs(testcase.steps || [])
      worksheetData.push([
        testcase.id,
        ...Array.from({ length: moduleLevelCount }, (_, level) => modulePaths[index][level] || ''),
        testcase.title || '',
        convertBrToNewline(testcase.preconditions || ''),
        stepsText,
        expectedText,
        getPriorityText(testcase.priority),
        getTypeText(testcase.test_type),
        testcase.author?.username || '',
        formatDate(testcase.created_at),
        formatDate(testcase.updated_at),
        getNotesText(testcase.notes)
      ])
    })
    
    // 创建工作表
    const worksheet = XLSX.utils.aoa_to_sheet(worksheetData)
    
    // 设置列宽
    const colWidths = [
      { wch: 12 }, // Test case ID
      ...Array.from({ length: moduleLevelCount }, () => ({ wch: 24 })), // Module hierarchy
      { wch: 30 }, // Case title
      { wch: 30 }, // Preconditions
      { wch: 40 }, // Steps
      { wch: 30 }, // Expected result
      { wch: 10 }, // Priority
      { wch: 15 }, // Test type
      { wch: 15 }, // Author
      { wch: 20 }, // Created at
      { wch: 20 }, // Updated at
      { wch: 30 }  // Notes
    ]
    worksheet['!cols'] = colWidths
    
    // 设置表头样式
    for (let col = 0; col < worksheetData[0].length; col++) {
      const cellAddress = XLSX.utils.encode_cell({ r: 0, c: col })
      if (!worksheet[cellAddress]) continue
      worksheet[cellAddress].s = {
        font: { bold: true },
        alignment: { horizontal: 'center', vertical: 'center', wrapText: true }
      }
    }
    
    // 设置其他行的样式
    for (let row = 1; row < worksheetData.length; row++) {
      for (let col = 0; col < worksheetData[row].length; col++) {
        const cellAddress = XLSX.utils.encode_cell({ r: row, c: col })
        if (worksheet[cellAddress]) {
          worksheet[cellAddress].s = {
            alignment: { vertical: 'top', wrapText: true }
          }
        }
      }
    }

    // Add worksheet to workbook
    XLSX.utils.book_append_sheet(workbook, worksheet, t('testcase.excelSheetName'))

    // Generate filename
    const fileName = t('testcase.excelFileName', { date: new Date().toISOString().slice(0, 10) })

    // Export file
    XLSX.writeFile(workbook, fileName)

    ElMessage.success(t('testcase.exportSuccess'))
  } catch (error) {
    console.error('Export test cases failed:', error)
    ElMessage.error(t('testcase.exportFailed') + ': ' + (error.message || t('common.error')))
  } finally {
    loading.value = false
  }
}

const downloadBlob = (blob, fileName) => {
  const url = window.URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = fileName
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  window.URL.revokeObjectURL(url)
}

const downloadImportTemplate = async () => {
  try {
    const response = await api.get('/testcases/import/template/', {
      responseType: 'blob'
    })
    downloadBlob(response.data, 'testcase_import_template.xlsx')
    ElMessage.success(t('testcase.downloadTemplateSuccess'))
  } catch (error) {
    console.error('Download import template failed:', error)
    ElMessage.error(t('testcase.downloadTemplateFailed'))
  }
}

const openImportDialog = () => {
  importForm.value.projectId = projectFilter.value || ''
  selectedImportFile.value = null
  importUploadRef.value?.clearFiles()
  importDialogVisible.value = true
}

const beforeImportUpload = (file) => {
  const isXlsx = file.name.toLowerCase().endsWith('.xlsx')
  if (!isXlsx) {
    ElMessage.error(t('testcase.invalidImportFile'))
  }
  return isXlsx
}

const handleImportFileChange = (uploadFile) => {
  if (uploadFile?.raw && beforeImportUpload(uploadFile.raw)) {
    selectedImportFile.value = uploadFile.raw
  } else if (uploadFile?.raw) {
    selectedImportFile.value = null
    importUploadRef.value?.clearFiles()
  }
}

const handleImportFileExceed = (files) => {
  const file = files[0]
  // Replace the hidden upload entry so the next file selection can be accepted.
  importUploadRef.value?.clearFiles()
  if (file && beforeImportUpload(file)) {
    selectedImportFile.value = file
  } else {
    selectedImportFile.value = null
  }
}

const submitImport = async () => {
  if (!importForm.value.projectId) {
    ElMessage.warning(t('testcase.importProjectRequired'))
    return
  }
  if (!selectedImportFile.value) {
    ElMessage.warning(t('testcase.importFileRequired'))
    return
  }

  const formData = new FormData()
  formData.append('project_id', importForm.value.projectId)
  formData.append('file', selectedImportFile.value)

  isCreatingImport.value = true
  try {
    await api.post('/testcases/import-records/', formData, {
      headers: {
        'Content-Type': 'multipart/form-data'
      }
    })
    ElMessage.success(t('testcase.importCreated'))
    importDialogVisible.value = false
    goToImportRecords()
  } catch (error) {
    console.error('Create import record failed:', error)
    ElMessage.error(error.response?.data?.error || t('testcase.importCreateFailed'))
  } finally {
    isCreatingImport.value = false
  }
}

const goToImportRecords = () => {
  router.push('/ai-generation/testcases/import-records')
}

const fetchProjects = async () => {
  try {
    const response = await api.get('/projects/')
    projects.value = response.data.results || response.data || []
  } catch (error) {
    ElMessage.error(t('testcase.fetchProjectsFailed'))
  }
}

const fetchMaintainers = async () => {
  const memberMap = new Map()
  // 维护人候选来自当前用户可访问项目的成员集合，去重后供筛选使用。
  const responses = await Promise.allSettled(
    projects.value.map(project => api.get(`/projects/${project.id}/members/`))
  )
  responses.forEach(result => {
    if (result.status !== 'fulfilled') return
    ;(result.value.data || []).forEach(member => memberMap.set(member.id, member))
  })
  maintainers.value = [...memberMap.values()].sort((left, right) =>
    (left.username || '').localeCompare(right.username || '')
  )
}

onMounted(async () => {
  restoreTestcaseFilters()
  await fetchProjects()
  const preferredProjectId = getPreferredProjectId(projects.value)
  const savedSelection = restoreModuleSelection()
  const savedProject = savedSelection && projects.value.find(project => String(project.id) === String(savedSelection.projectId))
  moduleProjectId.value = savedProject?.id ?? preferredProjectId ?? (projects.value[0]?.id ?? '')
  if (moduleProjectId.value) rememberSelectedProject(moduleProjectId.value, projects.value)
  if (savedProject) {
    selectedModule.value = String(savedSelection.moduleId ?? '')
    expandedModuleKeys.value = savedSelection.expandedKeys || []
  }
  projectFilter.value = moduleProjectId.value || ''
  // 维护人只用于筛选下拉，不阻塞首屏；列表与模块树互不依赖，并行加载。
  fetchMaintainers()
  await Promise.all([fetchTestCases(), loadModuleTree()])
  const selectedPath = selectedModule.value && selectedModule.value !== 'none'
    ? findModulePath(moduleTree.value, selectedModule.value)
    : []
  const selectionWasRemoved = selectedModule.value !== 'none' && Boolean(selectedModule.value) && !selectedPath.length
  if (selectionWasRemoved) selectedModule.value = ''
  const validModuleIds = new Set()
  const collectModuleIds = nodes => nodes.forEach(node => {
    validModuleIds.add(String(node.id))
    collectModuleIds(node.children || [])
  })
  collectModuleIds(moduleTree.value)
  expandedModuleKeys.value = [...new Set([
    ...expandedModuleKeys.value.filter(id => validModuleIds.has(String(id))),
    ...selectedPath.slice(0, -1).map(node => node.id)
  ])]
  projectFilter.value = moduleProjectId.value || ''
  moduleTreeRef.value?.setCurrentKey(selectedModule.value && selectedModule.value !== 'none' ? Number(selectedModule.value) : null)
  applyExpandedModuleKeys()
  rememberModuleSelection()
  if (selectionWasRemoved) await fetchTestCases()
})
</script>

<style lang="scss" scoped>
.page-container {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  padding: 0;
  box-sizing: border-box;
  overflow: hidden;
}

.page-header {
  flex-shrink: 0;

  .header-actions {
    gap: 0;
  }
}

/* 批量操作弹窗：提示和字段行的间距与测试计划保持一致。 */
.batch-dialog-hint {
  margin: 0 0 14px;
  color: var(--el-text-color-secondary);
}

.batch-dialog-form :deep(.el-form-item:last-child) {
  margin-bottom: 0;
}

.card-container {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-width: 0;
  overflow: hidden;
}

.resizable-split-pane { flex: 1; min-height: 0; }
.module-sidebar { width: 100%; height: 100%; display: flex; flex-direction: column; overflow: hidden; border-right: 1px solid #e4e7ed; background: #fff; box-shadow: 2px 0 6px rgba(0, 0, 0, 0.05); }
.sidebar-header { display: flex; flex-direction: column; gap: 12px; padding: 10px; border-bottom: 1px solid #e4e7ed; background: #fff; }
.sidebar-title-row { display: flex; align-items: center; gap: 8px; }
.sidebar-title-row .el-input { flex: 1; min-width: 0; }
.sidebar-title-row .el-button { flex: 0 0 36px; width: 36px; }
.collection-tree { flex: 1; min-width: 0; overflow: auto; padding: 8px; }
.move-module-tree {
  width: 100%;
  max-height: 360px;
  overflow-y: auto;
  padding: 8px 10px;
  border: 1px solid var(--el-border-color);
  border-radius: 4px;
}
.collection-tree :deep(.el-tree-node__content) { min-width: 0; overflow: hidden; }
.collection-tree :deep(.el-tree-node__content > .el-tree-node__label) { display: none; }
.tree-node { display: flex; align-items: center; gap: 4px; flex: 1; min-width: 0; overflow: hidden; padding: 4px 8px 4px 0; }
.tree-node > .el-icon { flex-shrink: 0; color: #606266; font-size: 16px; }
.node-label { flex: 1; min-width: 0; overflow: hidden; color: #303133; font-size: 14px; text-overflow: ellipsis; white-space: nowrap; transition: color 0.2s; }
.tree-node:hover .node-label, .tree-node.is-active .node-label { color: #409eff; }
/* 悬停前保留操作按钮的位置，让模块名省略，数量按实际宽度显示。 */
.node-actions { display: flex; visibility: hidden; flex-shrink: 0; align-items: center; }
.tree-node:hover .node-actions { visibility: visible; }
.node-actions .el-button { padding: 2px; color: #909399; }
.node-actions .el-button:hover { color: #409eff; }
.tree-entry { display: flex; align-items: center; gap: 8px; min-width: 0; padding: 8px; border-radius: 3px; cursor: pointer; color: #303133; }
.tree-entry.root-module-level { padding-left: 24px; }
.tree-entry:hover, .tree-entry.active { color: #409eff; background: #ecf5ff; }
.tree-entry-label { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tree-count { flex-shrink: 0; color: #909399; font-size: 12px; text-align: right; }
.filter-bar {
  padding: 0px 0px 10px 0px;
  margin-bottom: 0;
  border-bottom: 1px solid #ebeef5;
  flex-shrink: 0;
}

.filter-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;

  // el-date-picker 根节点不携带 scoped 属性，需用 :deep 才能覆盖 Element 的 flex-grow
  :deep(.filter-search) {
    width: 200px;
    flex: 0 0 200px;
  }

  :deep(.filter-select) {
    width: 140px;
    flex: 0 0 140px;
  }

  :deep(.filter-date) {
    width: 230px;
    flex: 0 0 230px;
  }

  .filter-date-wrapper {
    display: inline-flex;
    width: 230px;
    flex: 0 0 230px;
    min-width: 0;
  }

  .filter-date-wrapper :deep(.filter-date) {
    width: 100%;
    flex: 1 1 auto;
  }
}

.table-container {
  flex: 1;
  overflow: hidden;
  
  :deep(.el-table) {
    height: 100% !important;
  }
  
  :deep(.el-table__body-wrapper) {
    overflow-y: auto !important;
  }

  /* 缩窄排序箭头占位，避免 Element Plus 默认 24px 宽度挤压表头文字。 */
  :deep(.el-table__header .caret-wrapper) {
    width: 14px;
  }
}

.case-title {
  display: -webkit-box;
  overflow: hidden;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  line-height: 20px;
  overflow-wrap: anywhere;
  cursor: pointer;
}

.row-actions {
  display: flex;
  flex-wrap: nowrap;
  align-items: center;
  gap: 4px;
}

.list-summary {
  display: flex;
  flex-shrink: 0;
  align-items: center;
  padding: 10px;
  border-bottom: 1px solid #ebeef5;
  font-size: 14px;
  color: #303133;
}

.automation-summary {
  display: flex;
  align-items: center;
  gap: 18px;
  margin-left: auto;
  color: #606266;
}

.automation-summary-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  white-space: nowrap;
  font-size: 14px;
}

.automation-summary-item :deep(.automation-summary-icon-ui) {
  color: #e6a23c;
}

.automation-summary-item :deep(.automation-summary-icon-api) {
  color: #67c23a;
}

.automation-disabled-mark {
  color: var(--el-text-color-secondary);
  font-size: 18px;
  line-height: 1;
  margin-left: 5px;
}

.summary-text {
  color: #303133;
}

/* 与计划详情统一底部加载提示，最小高度允许长文案换行。 */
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

.import-alert {
  margin-bottom: 20px;
}

.import-alert-content {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  width: 100%;
}

.import-upload {
  width: 100%;

  :deep(.el-upload),
  :deep(.el-upload-dragger) {
    width: 100%;
  }
}

.priority-tag {
  &.low { color: #67c23a; }
  &.medium { color: #e6a23c; }
  &.high { color: #f56c6c; }
  &.critical { color: #f56c6c; font-weight: bold; }
}

@media (max-width: 1200px) {
  .card-container {
    min-height: 0;
  }
  
  .table-container {
    min-height: 0;
  }
}

@media (max-width: 768px) {
  .header-actions {
    width: 100%;
  }

  .filter-bar {
    padding: 10px 15px;
  }
}

.step-content {
  min-height: 200px;
}

.preview-info {
  padding: 15px;
  background-color: #f5f7fa;
  border-radius: 4px;

  p {
    margin: 5px 0;
  }
}
</style>
