<template>
  <div class="page-container">
    <div class="page-header">
      <h1 class="page-title">{{ $t('uiAutomation.suite.title') }}</h1>
      <div class="suite-header-actions">
        <el-select v-model="projectId" :placeholder="$t('uiAutomation.common.selectProject')" class="project-select" @change="onProjectChange">
          <el-option v-for="project in projects" :key="project.id" :label="project.name" :value="project.id" />
        </el-select>
        <el-button type="primary" @click="handleNewSuite">
          <el-icon><Plus /></el-icon>
          {{ $t('uiAutomation.suite.newSuite') }}
        </el-button>
      </div>
    </div>

    <div class="card-container">
      <div class="filter-bar">
        <el-row :gutter="20">
          <el-col :span="6">
            <el-input
              v-model="searchText"
              :placeholder="$t('uiAutomation.suite.searchPlaceholder')"
              clearable
              @input="handleSearch"
            >
              <template #prefix>
                <el-icon><Search /></el-icon>
              </template>
            </el-input>
          </el-col>
        </el-row>
      </div>

      <el-table :data="suites" v-loading="loading" style="width: 100%">
        <el-table-column prop="id" label="ID" width="60" align="center" />
        <el-table-column prop="name" :label="$t('uiAutomation.suite.suiteName')" min-width="400">
          <template #default="{ row }">
            <el-link @click="editSuite(row.id)" type="primary">
              {{ row.name }}
            </el-link>
          </template>
        </el-table-column>
        <el-table-column :label="$t('uiAutomation.suite.testCaseCount')" width="100">
          <template #default="{ row }">
            {{ row.test_case_count || 0 }}
          </template>
        </el-table-column>
        <el-table-column :label="$t('uiAutomation.suite.executionStatus')" width="100">
          <template #default="{ row }">
            <el-tag :type="getExecutionStatusTag(row.execution_status)">
              {{ getExecutionStatusText(row.execution_status) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column :label="$t('uiAutomation.suite.passedCount')" width="80">
          <template #default="{ row }">
            <span style="color: #67c23a; font-weight: bold;">{{ row.passed_count || 0 }}</span>
          </template>
        </el-table-column>
        <el-table-column :label="$t('uiAutomation.suite.failedCount')" width="80">
          <template #default="{ row }">
            <span style="color: #f56c6c; font-weight: bold;">{{ row.failed_count || 0 }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="created_at" :label="$t('uiAutomation.common.createTime')" width="180" :formatter="formatDate" />
        <el-table-column prop="updated_at" :label="$t('uiAutomation.common.updateTime')" width="180" :formatter="formatDate" />
        <el-table-column :label="$t('uiAutomation.common.operation')" width="130" fixed="right">
          <template #default="{ row }">
            <div class="row-actions">
              <el-button size="small" text type="primary" @click="editSuite(row.id)">
                <el-icon><Edit /></el-icon>
                {{ $t('uiAutomation.common.edit') }}
              </el-button>
              <el-button
                v-if="row.active_execution_id"
                size="small"
                text
                type="danger"
                :loading="stoppingSuiteIds.has(row.id)"
                @click="stopSuite(row)"
              >
                <el-icon><CircleClose /></el-icon>
                {{ $t('uiAutomation.suite.stopExecution') }}
              </el-button>
              <el-button v-else size="small" text type="success" @click="runSuite(row)">
                <el-icon><VideoPlay /></el-icon>
                {{ $t('uiAutomation.common.run') }}
              </el-button>
              <el-tooltip :content="$t('uiAutomation.common.delete')">
                <el-button
                  size="small"
                  text
                  type="danger"
                  :aria-label="$t('uiAutomation.common.delete')"
                  @click="deleteSuite(row.id)"
                >
                  <el-icon><Delete /></el-icon>
                </el-button>
              </el-tooltip>
            </div>
          </template>
        </el-table-column>
      </el-table>

      <div class="pagination">
        <el-pagination
          v-model:current-page="pagination.currentPage"
          v-model:page-size="pagination.pageSize"
          :page-sizes="[10, 20, 50, 100]"
          layout="total, sizes, prev, pager, next, jumper"
          :total="total"
          @size-change="handleSizeChange"
          @current-change="handleCurrentChange"
        />
      </div>
    </div>

    <!-- 创建/编辑套件对话框 -->
    <el-dialog
      v-model="showCreateDialog"
      :title="isEditing ? $t('uiAutomation.suite.editSuite') : $t('uiAutomation.suite.createSuite')"
      width="min(1300px, 96vw)"
      class="ui-case-selector-dialog"
      modal-class="ui-case-selector-overlay"
      align-center
      append-to-body
      destroy-on-close
      :close-on-click-modal="false"
    >
      <el-form ref="createFormRef" class="suite-editor-form" :model="createForm" :rules="formRules" label-width="100px">
        <el-form-item :label="$t('uiAutomation.suite.suiteName')" prop="name">
          <el-input v-model="createForm.name" :placeholder="$t('uiAutomation.suite.rules.nameRequired')" />
        </el-form-item>
        <el-form-item :label="$t('uiAutomation.common.description')" prop="description">
          <el-input v-model="createForm.description" type="textarea" resize="none" :placeholder="$t('uiAutomation.common.description')" />
        </el-form-item>
        <el-form-item class="suite-cases-form-item" :label="$t('uiAutomation.suite.testCases')">
          <TestCaseSelector
            v-model="selectedTestCases"
            v-model:dragging="draggingSelectedCases"
            :tree="testCaseTree"
            :loading="testCasesLoading"
            :selected-loading="suiteCasesLoading"
            :saving="saving"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <span class="dialog-footer">
          <el-button @click="cancelCreate">{{ $t('uiAutomation.common.cancel') }}</el-button>
          <el-button type="primary" @click="handleCreate" :disabled="testCasesLoading || suiteCasesLoading || draggingSelectedCases" :loading="saving">{{ $t('uiAutomation.common.confirm') }}</el-button>
        </span>
      </template>
    </el-dialog>

    <!-- 运行配置对话框 -->
    <el-button v-if="remoteSessionId" @click="openRemoteDesktop(remoteSessionId)">{{ t('uiAutomation.remote.latestView') }}</el-button>
    <el-dialog v-model="showRunDialog" :title="$t('uiAutomation.suite.runConfig')" width="600px" :close-on-click-modal="false">
      <el-form :model="runConfig" label-width="120px">
        <el-form-item :label="$t('uiAutomation.suite.testEngine')">
          <el-select v-model="runConfig.engine" :placeholder="$t('uiAutomation.suite.testEngine')">
            <el-option label="Playwright" value="playwright" />
            <el-option label="Selenium" value="selenium" />
          </el-select>
        </el-form-item>
        <el-form-item :label="$t('uiAutomation.suite.browser')">
          <el-select v-model="runConfig.browser" :placeholder="$t('uiAutomation.suite.browser')">
            <el-option label="Chrome" value="chrome" />
            <el-option label="Firefox" value="firefox" />
            <el-option label="Safari" value="safari" />
            <el-option label="Edge" value="edge" />
          </el-select>
        </el-form-item>
        <!-- 套件运行使用同一个初始登录态，登录态步骤仍由用例自身控制。 -->
        <el-form-item v-if="runConfig.engine === 'playwright'" :label="$t('uiAutomation.storageState.label')">
          <el-select v-model="runConfig.storage_state_id" :placeholder="$t('uiAutomation.suite.noLoginState')" clearable>
            <el-option v-for="state in storageStates" :key="state.id" :label="state.name" :value="state.id">
              <template #default>
                <span class="storage-state-option-name">{{ state.name }}</span>
                <span class="storage-state-option-note">{{ state.note || '' }}</span>
              </template>
            </el-option>
          </el-select>
        </el-form-item>
        <el-form-item :label="$t('uiAutomation.suite.executionMode')">
          <el-radio-group v-model="runConfig.headless">
            <el-radio :label="false">{{ $t('uiAutomation.suite.headedMode') }}</el-radio>
            <el-radio :label="true">{{ $t('uiAutomation.suite.headlessMode') }}</el-radio>
          </el-radio-group>
        </el-form-item>
      </el-form>
      <template #footer>
        <span class="dialog-footer">
          <el-button @click="showRunDialog = false">{{ $t('uiAutomation.common.cancel') }}</el-button>
          <el-button
            type="primary"
            @click="confirmRunSuite"
            :loading="running"
          >
            {{ $t('uiAutomation.suite.startExecution') }}
          </el-button>
        </span>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, onBeforeUnmount } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, Search, Edit, Delete, VideoPlay, CircleClose } from '@element-plus/icons-vue'
import TestCaseSelector from '@/components/ui-automation/TestCaseSelector.vue'
import {
  getUiProjects,
  getTestSuites,
  createTestSuite,
  updateTestSuite,
  deleteTestSuite,
  getTestCaseTree,
  getTestSuiteTestCases,
  syncTestCasesToTestSuite,
  runTestSuite,
  abortTestExecution,
  getStorageStates
} from '@/api/ui_automation'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import { getPreferredProjectId, useRememberedProject } from '@/utils/projectSelection'
import { closeReservedUiRemoteWindow, loadUiRemoteCapabilities, openUiRemoteSession, reserveUiRemoteWindow } from '@/utils/ui-automation'

const { t } = useI18n()
const router = useRouter()

// 响应式数据
const projects = ref([])
const projectId = ref('')
useRememberedProject(projectId, projects)
const suites = ref([])
const loading = ref(true)
let suiteListRequestId = 0
let suiteListRefreshTimer
const searchText = ref('')
const total = ref(0)
const pagination = reactive({
  currentPage: 1,
  pageSize: 20
})

// 对话框控制
const showCreateDialog = ref(false)
const showRunDialog = ref(false)
const isEditing = ref(false)
const currentSuiteId = ref(null)
const saving = ref(false)
const running = ref(false)
const stoppingSuiteIds = reactive(new Set())
const suiteStatusPolls = new Map()
const remoteSessionId = ref(null)
const openRemoteDesktop = (id, target = null) => openUiRemoteSession(router, id, target)
const onRemoteFinished = event => {
  if (event.origin !== window.location.origin || event.data?.type !== 'testhub-ui-remote-finished') return
  if (String(event.data.sessionId) !== String(remoteSessionId.value)) return
  remoteSessionId.value = null
  loadSuites()
  if (event.data.session?.execution_status === 'SUCCESS') ElMessage.success(t('uiAutomation.suite.messages.executeSuccess'))
  else if (event.data.session?.error) ElMessage.error(event.data.session.error)
}
window.addEventListener('message', onRemoteFinished)
onBeforeUnmount(() => window.removeEventListener('message', onRemoteFinished))

// 表单数据
const createForm = reactive({
  name: '',
  description: ''
})

// 表单验证规则 - 使用 computed 实现动态国际化
const formRules = computed(() => ({
  name: [{ required: true, message: t('uiAutomation.suite.rules.nameRequired'), trigger: 'blur' }]
}))

// 测试用例相关
// 服务端已返回目录和用例混合树，节点 key 与业务 id 分开使用。
const testCaseTree = ref([])
let testCaseTreeRequestId = 0
const testCasesLoading = ref(false)
const suiteCasesLoading = ref(false)
let suiteEditorRequestId = 0
const selectedTestCases = ref([])
const draggingSelectedCases = ref(false)

// 运行配置
const runConfig = reactive({
  engine: 'playwright',
  browser: 'chrome',
  headless: true,
  storage_state_id: null
})
const storageStates = ref([])
const currentRunningSuite = ref(null)

// 加载项目列表
const loadProjects = async () => {
  try {
    const response = await getUiProjects({ page_size: 100 })
    projects.value = response.data.results || response.data
  } catch (error) {
    console.error('获取项目列表失败:', error)
    ElMessage.error(t('uiAutomation.project.messages.loadFailed'))
  }
}

// 加载测试套件列表
const loadSuites = async ({ silent = false } = {}) => {
  if (silent && loading.value) return
  const requestId = ++suiteListRequestId
  if (!projectId.value) {
    suites.value = []
    total.value = 0
    loading.value = false
    return
  }

  if (!silent) loading.value = true
  try {
    const response = await getTestSuites({
      project: projectId.value,
      page: pagination.currentPage,
      page_size: pagination.pageSize,
      search: searchText.value
    })
    if (requestId !== suiteListRequestId) return

    if (response.data.results) {
      suites.value = response.data.results
      total.value = response.data.count || 0
    } else {
      suites.value = response.data
      total.value = response.data.length
    }
  } catch (error) {
    if (requestId !== suiteListRequestId) return
    console.error('获取测试套件列表失败:', error)
    if (!silent) ElMessage.error(t('uiAutomation.suite.messages.loadFailed'))
  } finally {
    if (requestId === suiteListRequestId) loading.value = false
  }
}

// 加载可用测试用例
const loadAvailableTestCases = async () => {
  const requestId = ++testCaseTreeRequestId
  const project = projectId.value
  testCaseTree.value = []
  if (!project) return

  testCasesLoading.value = true
  try {
    const { data } = await getTestCaseTree({ project })
    if (requestId !== testCaseTreeRequestId || project !== projectId.value) return
    testCaseTree.value = data
  } catch (error) {
    if (requestId !== testCaseTreeRequestId || project !== projectId.value) return
    console.error('获取测试用例列表失败:', error)
    ElMessage.error(t('uiAutomation.suite.messages.loadCasesFailed'))
  } finally {
    if (requestId === testCaseTreeRequestId) testCasesLoading.value = false
  }
}

// 项目切换
const onProjectChange = async () => {
  pagination.currentPage = 1
  await loadSuites()
}

// 搜索处理
const handleSearch = async () => {
  pagination.currentPage = 1
  await loadSuites()
}

// 分页处理
const handleSizeChange = async () => {
  pagination.currentPage = 1
  await loadSuites()
}

const handleCurrentChange = async () => {
  await loadSuites()
}

// 新增套件
const handleCreate = async () => {
  if (saving.value || draggingSelectedCases.value) return
  if (!createForm.name) {
    ElMessage.warning(t('uiAutomation.suite.messages.inputName'))
    return
  }

  if (!projectId.value) {
    ElMessage.warning(t('uiAutomation.suite.messages.selectProject'))
    return
  }

  // 固定本次提交的顺序，保存过程中的异步请求不能读到另一份正在变化的列表。
  const selectedCaseIds = selectedTestCases.value.map(testCase => testCase.id)
  saving.value = true
  try {
    const suiteData = {
      project: projectId.value,
      name: createForm.name,
      description: createForm.description
    }

    let suiteId
    if (isEditing.value) {
      // 更新套件
      await updateTestSuite(currentSuiteId.value, suiteData)
      suiteId = currentSuiteId.value
    } else {
      // 创建套件
      const response = await createTestSuite(suiteData)
      suiteId = response.data.id
    }

    // 通过一个原子请求同步关联，保留未变更的用例，空列表也能清除旧关联。
    await syncTestCasesToTestSuite(suiteId, selectedCaseIds)

    ElMessage.success(t(isEditing.value ? 'uiAutomation.suite.messages.updateSuccess' : 'uiAutomation.suite.messages.createSuccess'))
    showCreateDialog.value = false
    await loadSuites()
    resetForm()
  } catch (error) {
    console.error('保存测试套件失败:', error)
    ElMessage.error(t('uiAutomation.suite.messages.saveFailed'))
  } finally {
    saving.value = false
  }
}

// 编辑套件
const editSuite = async (id) => {
  let requestId
  try {
    // 加载套件详情
    const suites_data = suites.value.find(s => s.id === id)
    if (!suites_data) return

    resetForm()
    requestId = suiteEditorRequestId
    currentSuiteId.value = id
    isEditing.value = true
    createForm.name = suites_data.name
    createForm.description = suites_data.description
    showCreateDialog.value = true
    suiteCasesLoading.value = true

    // 两侧数据独立请求，先打开弹窗显示各自的加载状态。
    await Promise.all([
      getTestSuiteTestCases(id).then(response => {
        if (requestId === suiteEditorRequestId) {
          selectedTestCases.value = [...response.data].sort((a, b) => a.order - b.order).map(item => item.test_case)
        }
      }).finally(() => {
        if (requestId === suiteEditorRequestId) suiteCasesLoading.value = false
      }),
      loadAvailableTestCases()
    ])
  } catch (error) {
    if (requestId !== suiteEditorRequestId) return
    showCreateDialog.value = false
    console.error('加载套件详情失败:', error)
    ElMessage.error(t('uiAutomation.suite.messages.loadDetailFailed'))
  }
}

// 删除套件
const deleteSuite = async (id) => {
  try {
    await ElMessageBox.confirm(t('uiAutomation.suite.messages.deleteConfirm'), t('uiAutomation.messages.confirm.tip'), {
      confirmButtonText: t('uiAutomation.common.confirm'),
      cancelButtonText: t('uiAutomation.common.cancel'),
      type: 'warning'
    })

    await deleteTestSuite(id)
    ElMessage.success(t('uiAutomation.suite.messages.deleteSuccess'))
    await loadSuites()
  } catch (error) {
    if (error !== 'cancel') {
      console.error('删除测试套件失败:', error)
      ElMessage.error(t('uiAutomation.suite.messages.deleteFailed'))
    }
  }
}

// 运行套件
const runSuite = async (suite) => {
  // 检查是否包含测试用例
  if (!suite.test_case_count || suite.test_case_count === 0) {
    ElMessage.warning(t('uiAutomation.suite.messages.noCases'))
    return
  }

  currentRunningSuite.value = suite
  // 每次打开运行对话框都重新按套件项目加载登录态。
  runConfig.storage_state_id = null
  runConfig.headless = true
  try {
    const response = await getStorageStates({ project: suite.project, page_size: 200 })
    storageStates.value = response.data.results || response.data
  } catch { storageStates.value = [] }
  showRunDialog.value = true
}

// 确认运行套件
const confirmRunSuite = async () => {
  running.value = true
  const needsRemoteView = !runConfig.headless && !(runConfig.engine === 'selenium' && runConfig.browser === 'safari')
  const reservedRemoteWindow = needsRemoteView ? reserveUiRemoteWindow(t('uiAutomation.remote.preparing')) : null
  try {
    const requestData = {
      use_ai: false,
      engine: runConfig.engine,
      browser: runConfig.browser,
      headless: runConfig.headless,
      storage_state_id: runConfig.engine === 'playwright' ? runConfig.storage_state_id : null
    }

    const response = await runTestSuite(currentRunningSuite.value.id, requestData)
    if (response.data.remote_session_id) {
      remoteSessionId.value = response.data.remote_session_id
      openRemoteDesktop(remoteSessionId.value, reservedRemoteWindow)
    } else {
      closeReservedUiRemoteWindow(reservedRemoteWindow)
    }

    ElMessage.success(t('uiAutomation.suite.messages.startSuccess'))
    showRunDialog.value = false

    // 立即刷新一次以显示"运行中"状态
    await loadSuites()

    // 开始轮询检查执行状态
    if (!response.data.remote_session_id) pollSuiteStatus(currentRunningSuite.value.id)
  } catch (error) {
    closeReservedUiRemoteWindow(reservedRemoteWindow)
    console.error('执行测试套件失败:', error)
    // 如果后端返回了错误消息，显示具体错误
    const errorMsg = error.response?.data?.error || t('uiAutomation.suite.messages.executeFailed')
    ElMessage.error(errorMsg)
  } finally {
    running.value = false
  }
}

const stopSuite = async (suite) => {
  // 确认期间列表可能刷新，停止的是点击时对应的执行记录。
  const executionId = suite.active_execution_id
  if (!executionId || stoppingSuiteIds.has(suite.id)) return
  stoppingSuiteIds.add(suite.id)
  try {
    await ElMessageBox.confirm(
      t('uiAutomation.suite.messages.stopConfirm', { name: suite.name }),
      t('uiAutomation.messages.confirm.tip'),
      { type: 'warning' }
    )
    try {
      await abortTestExecution(executionId)
      clearSuiteStatusPoll(suite.id)
      ElMessage.success(t('uiAutomation.suite.messages.stopSuccess'))
    } catch (error) {
      ElMessage.error(error.response?.data?.error || t('uiAutomation.suite.messages.stopFailed'))
    }
    await loadSuites()
  } catch (action) {
    // 关闭确认框时不向服务器提交停止请求。
    if (action !== 'cancel' && action !== 'close') console.error(action)
  } finally {
    stoppingSuiteIds.delete(suite.id)
  }
}

const clearSuiteStatusPoll = (suiteId) => {
  clearInterval(suiteStatusPolls.get(suiteId))
  suiteStatusPolls.delete(suiteId)
}

// 轮询检查手动运行的套件，并显示完成消息。
const pollSuiteStatus = (suiteId) => {
  clearSuiteStatusPoll(suiteId)
  let pollCount = 0
  const maxPolls = 120

  const pollInterval = setInterval(async () => {
    pollCount++

    try {
      // 重新加载套件列表
      await loadSuites({ silent: true })
      if (suiteStatusPolls.get(suiteId) !== pollInterval) return

      // 查找当前套件的状态
      const currentSuite = suites.value.find(s => s.id === suiteId)

      if (currentSuite && currentSuite.execution_status !== 'running') {
        // 执行完成，停止轮询
        clearSuiteStatusPoll(suiteId)

        // 根据状态显示消息
        if (currentSuite.execution_status === 'passed') {
          ElMessage.success(`${t('uiAutomation.suite.messages.executionComplete')}: ${t('uiAutomation.suite.messages.allPassed')} (${currentSuite.passed_count}/${currentSuite.passed_count + currentSuite.failed_count})`)
        } else if (currentSuite.execution_status === 'failed') {
          ElMessage.warning(`${t('uiAutomation.suite.messages.executionComplete')}: ${t('uiAutomation.suite.messages.partialFailed')} (${t('uiAutomation.suite.messages.passed')}: ${currentSuite.passed_count}, ${t('uiAutomation.status.failed')}: ${currentSuite.failed_count})`)
        }
        return
      }

      // 超过最大轮询次数，停止轮询
      if (pollCount >= maxPolls) {
        clearSuiteStatusPoll(suiteId)
        ElMessage.info(t('uiAutomation.suite.messages.longExecution'))
      }
    } catch (error) {
      console.error('轮询套件状态失败:', error)
      // 发生错误时停止轮询
      clearSuiteStatusPoll(suiteId)
    }
  }, 3000) // 每3秒轮询一次
  suiteStatusPolls.set(suiteId, pollInterval)
}

// 重置表单
const resetForm = () => {
  suiteEditorRequestId += 1
  draggingSelectedCases.value = false
  suiteCasesLoading.value = false
  createForm.name = ''
  createForm.description = ''
  selectedTestCases.value = []
  isEditing.value = false
  currentSuiteId.value = null
}

// 取消创建
const cancelCreate = () => {
  showCreateDialog.value = false
  resetForm()
}

// 辅助方法
const formatDate = (row, column, cellValue) => {
  if (!cellValue) return ''
  return new Date(cellValue).toLocaleString()
}

const getExecutionStatusTag = (status) => {
  const statusMap = {
    'not_run': 'info',
    'passed': 'success',
    'failed': 'danger',
    'running': 'warning'
  }
  return statusMap[status] || 'info'
}

const getExecutionStatusText = (status) => {
  const statusKey = {
    'not_run': 'notRun',
    'passed': 'passed',
    'failed': 'failed',
    'running': 'running'
  }[status]
  return statusKey ? t(`uiAutomation.status.${statusKey}`) : t('uiAutomation.status.unknown')
}

onMounted(async () => {
  // 登录后预加载可选远程能力，不阻塞套件列表。
  void loadUiRemoteCapabilities()
  // 同步定时任务、MCP 和其他页面触发的执行，后台刷新不遮挡操作按钮。
  suiteListRefreshTimer = setInterval(() => {
    if (!document.hidden && !suiteStatusPolls.size) void loadSuites({ silent: true })
  }, 5000)
  await loadProjects()
  if (projects.value.length > 0) {
    projectId.value = getPreferredProjectId(projects.value, projects.value[0].id)
  }
  await loadSuites()
})

onBeforeUnmount(() => {
  suiteListRequestId += 1
  clearInterval(suiteListRefreshTimer)
  for (const suiteId of suiteStatusPolls.keys()) clearSuiteStatusPoll(suiteId)
})

const handleNewSuite = async () => {
  resetForm()
  showCreateDialog.value = true
  await loadAvailableTestCases()
}
</script>

<style scoped lang="scss">
.page-container {
  min-height: 100vh;
}

.suite-header-actions {
  display: flex;
  align-items: center;
  gap: 15px;
  margin-left: auto;
}

.project-select {
  width: 200px;
}

// 与脚本列表一致：文字按钮 + 紧凑间距，避免每行三个实心按钮挤占宽度。
.row-actions {
  display: flex;
  align-items: center;
  flex-wrap: nowrap;
  gap: 2px;
  white-space: nowrap;
}

.row-actions :deep(.el-button) {
  margin: 0;
  padding: 0 4px;
}

.suite-editor-form {
  display: flex;
  flex-direction: column;
  height: 100%;
}

.suite-editor-form > :deep(.el-form-item) {
  flex: 0 0 auto;
}

// 选择区占用表单的剩余空间，逐层允许收缩，避免树或表格将弹窗撑出视口。
.suite-editor-form > .suite-cases-form-item {
  flex: 1;
  min-height: 0;
  margin-bottom: 0;
}

.suite-cases-form-item :deep(.el-form-item__content) {
  min-height: 0;
  flex-wrap: nowrap;
  align-items: stretch;
}

:deep(.el-table__row) {
  cursor: pointer;

  &:hover {
    background-color: #f5f7fa;
  }
}

.mode-description {
  margin-top: 8px;

  .description-text {
    font-size: 12px;
    color: #909399;
    line-height: 1.5;
  }
}

.storage-state-option-note {
  display: inline-block;
  width: 50%;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  text-align: right;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.storage-state-option-name {
  display: inline-block;
  width: 50%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

</style>
