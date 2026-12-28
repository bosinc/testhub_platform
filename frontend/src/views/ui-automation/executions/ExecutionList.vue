<template>
  <div class="page-container">
    <div class="page-header">
      <div class="title-group">
        <h1 class="page-title">{{ $t('uiAutomation.execution.title') }}</h1>
        <el-tag v-if="scheduledTaskId" closable class="task-filter-tag" @close="clearTaskFilter">
          {{ $t('uiAutomation.scheduledTask.relatedTask') }}: {{ route.query.task_name || `#${scheduledTaskId}` }}
        </el-tag>
      </div>
      <el-select v-model="projectId" :placeholder="$t('uiAutomation.common.selectProject')" style="width: 200px; margin-right: 15px" @change="onProjectChange">
        <el-option v-for="project in projects" :key="project.id" :label="project.name" :value="project.id" />
      </el-select>
    </div>

    <div class="card-container">
      <div class="filter-bar">
        <el-form :inline="true" :model="queryParams" class="demo-form-inline">
          <el-form-item :label="$t('uiAutomation.common.search')">
            <el-input
              v-model="queryParams.search"
              :placeholder="$t('uiAutomation.execution.searchPlaceholder')"
              clearable
              @keyup.enter="handleSearch"
            >
              <template #prefix>
                <el-icon><Search /></el-icon>
              </template>
            </el-input>
          </el-form-item>
          <el-form-item :label="$t('uiAutomation.common.status')">
            <el-select v-model="queryParams.status" :placeholder="$t('uiAutomation.execution.statusFilter')" clearable style="width: 150px">
              <el-option :label="$t('uiAutomation.status.pending')" value="pending" />
              <el-option :label="$t('uiAutomation.status.running')" value="running" />
              <el-option :label="$t('uiAutomation.status.stopping')" value="stopping" />
              <el-option :label="$t('uiAutomation.status.aborted')" value="aborted" />
              <el-option :label="$t('uiAutomation.status.passed')" value="passed" />
              <el-option :label="$t('uiAutomation.status.failed')" value="failed" />
              <el-option :label="$t('uiAutomation.status.error')" value="error" />
            </el-select>
          </el-form-item>
          <el-form-item>
            <el-button type="primary" @click="handleSearch">{{ $t('uiAutomation.common.query') }}</el-button>
            <el-button @click="resetQuery">{{ $t('uiAutomation.common.reset') }}</el-button>
            <el-button
              type="danger"
              :disabled="selectedIds.length === 0"
              @click="handleBatchDelete"
            >
              {{ $t('uiAutomation.common.batchDelete') }}
            </el-button>
          </el-form-item>
        </el-form>
      </div>

      <el-table :data="executions" v-loading="loading" style="width: 100%" @selection-change="handleSelectionChange">
        <el-table-column type="selection" width="40" align="center" />
        <el-table-column prop="id" label="ID" width="60" align="center" />
        <el-table-column prop="test_case_name" :label="$t('uiAutomation.execution.caseName')" min-width="200" show-overflow-tooltip>
          <template #default="{ row }">
            <!-- 链接内容单独约束宽度，长用例名称由表格统一显示省略号和 tooltip。 -->
            <el-link
              class="case-name-link"
              type="primary"
              :disabled="!row.test_case"
              @click="viewTestCase(row)"
            >
              <span class="case-name-text">{{ row.test_case_name }}</span>
            </el-link>
          </template>
        </el-table-column>
        <el-table-column :label="$t('uiAutomation.scheduledTask.relatedTask')" min-width="100" show-overflow-tooltip>
          <template #default="{ row }">{{ row.scheduled_task_name || '-' }}</template>
        </el-table-column>
        <el-table-column prop="status" :label="$t('uiAutomation.execution.statusFilter')" width="100" align="center">
          <template #default="{ row }">
            <el-tag :type="getStatusType(row.status)" size="small">{{ getStatusText(row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="created_by_name" :label="$t('uiAutomation.execution.executor')" width="120" align="center" />
        <el-table-column :label="$t('uiAutomation.execution.duration')" width="90" align="center">
          <template #default="{ row }">
            {{ formatDuration(row.execution_time) }}
          </template>
        </el-table-column>
        <el-table-column prop="started_at" :label="$t('uiAutomation.execution.startTime')" width="165" align="center">
          <template #default="{ row }">
            {{ formatDateTime(row.started_at) }}
          </template>
        </el-table-column>
        <el-table-column prop="finished_at" :label="$t('uiAutomation.execution.endTime')" width="165" align="center">
          <template #default="{ row }">
            {{ formatDateTime(row.finished_at) }}
          </template>
        </el-table-column>
        <el-table-column :label="$t('uiAutomation.common.operation')" width="130" fixed="right" align="center" class-name="action-col">
          <template #default="{ row }">
            <div class="row-actions">
              <el-button size="small" text type="primary" @click="viewExecutionDetail(row)">
                <el-icon><View /></el-icon>
                {{ $t('uiAutomation.common.details') }}
              </el-button>
              <el-button
                v-if="row.status === 'running'"
                size="small"
                text
                type="danger"
                :loading="stoppingIds.has(row.id)"
                @click="handleStop(row)"
              >
                <el-icon><CircleClose /></el-icon>
                {{ $t('uiAutomation.execution.stop') }}
              </el-button>
              <el-button
                v-else-if="['failed', 'error', 'aborted'].includes(row.status)"
                size="small"
                text
                type="warning"
                @click="showRerunDialog(row)"
              >
                <el-icon><Refresh /></el-icon>
                {{ $t('uiAutomation.common.rerun') }}
              </el-button>
              <el-tooltip :content="$t('uiAutomation.common.delete')">
                <el-button
                  size="small"
                  text
                  type="danger"
                  :aria-label="$t('uiAutomation.common.delete')"
                  @click="handleDelete(row)"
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

    <!-- 执行详情对话框 -->
    <el-dialog v-model="showDetailDialog" :title="$t('uiAutomation.execution.executionDetail')" width="900px">
      <div v-if="currentExecution" class="execution-detail">
        <!-- 基本信息 -->
        <el-descriptions :column="2" border>
          <el-descriptions-item :label="$t('uiAutomation.scheduledTask.relatedTask')">{{ currentExecution.scheduled_task_name || '-' }}</el-descriptions-item>
          <el-descriptions-item :label="$t('uiAutomation.execution.caseName')">{{ currentExecution.test_case_name }}</el-descriptions-item>
          <el-descriptions-item :label="$t('uiAutomation.execution.statusFilter')">
            <el-tag :type="getStatusType(currentExecution.status)">{{ getStatusText(currentExecution.status) }}</el-tag>
          </el-descriptions-item>
          <el-descriptions-item :label="$t('uiAutomation.execution.browserFilter')">{{ getBrowserText(currentExecution.browser) }}</el-descriptions-item>
          <el-descriptions-item :label="$t('uiAutomation.execution.executor')">{{ currentExecution.created_by_name }}</el-descriptions-item>
          <el-descriptions-item :label="$t('uiAutomation.execution.startTime')">{{ formatDateTime(currentExecution.started_at) }}</el-descriptions-item>
          <el-descriptions-item :label="$t('uiAutomation.execution.endTime')">{{ formatDateTime(currentExecution.finished_at) }}</el-descriptions-item>
          <el-descriptions-item :label="$t('uiAutomation.execution.duration')" :span="2">{{ formatDuration(currentExecution.execution_time) }}</el-descriptions-item>
        </el-descriptions>

        <!-- 执行结果选项卡 -->
        <el-tabs v-model="activeTab" class="execution-tabs" style="margin-top: 5px;">
          <!-- 执行日志 - 所有状态都显示 -->
          <el-tab-pane :label="$t('uiAutomation.execution.executionLogs')" name="logs">
            <div class="logs-container">
              <div v-if="currentExecution.execution_logs">
                <div v-for="(step, index) in parseExecutionLogs(currentExecution.execution_logs)" :key="index" class="log-item">
                  <ExecutionStepHeader :step="step" />
                  <div v-if="step.error" class="log-error">
                    <el-icon><WarningFilled /></el-icon>
                    <pre class="error-message">{{ step.error }}</pre>
                  </div>
                </div>
              </div>
              <el-empty v-else :description="$t('uiAutomation.execution.noLogs')" />
            </div>
          </el-tab-pane>

          <!-- 失败截图 - 仅失败或错误状态显示 -->
          <el-tab-pane :label="$t('uiAutomation.execution.failedScreenshots')" name="screenshots" v-if="currentExecution.status === 'failed' || currentExecution.status === 'error'">
            <div class="screenshots-container">
              <div v-if="currentExecution.screenshots && currentExecution.screenshots.length > 0">
                <div v-for="(screenshot, index) in currentExecution.screenshots" :key="index" class="screenshot-item">
                  <h5>{{ screenshot.description || `${$t('uiAutomation.execution.screenshot')} ${index + 1}` }}</h5>
                  <!-- 检查截图URL是否有效 -->
                  <div v-if="screenshot.url" class="screenshot-wrapper">
                    <img
                      :src="screenshot.url"
                      :alt="screenshot.description"
                      class="screenshot-img"
                      @error="handleImageError($event, screenshot)"
                      @click="openScreenshotPreview(screenshot)"
                    />
                  </div>
                  <div v-else class="screenshot-error">
                    <el-icon><WarningFilled /></el-icon>
                    <span>{{ $t('uiAutomation.execution.screenshotFailed') }}{{ screenshot.error || $t('uiAutomation.execution.unknownReason') }}</span>
                  </div>
                  <p class="screenshot-time">{{ formatDateTime(screenshot.timestamp) }}</p>
                </div>
              </div>
              <el-empty v-else :description="$t('uiAutomation.execution.noScreenshots')" />
            </div>
          </el-tab-pane>

        <!-- 失败和手动中止的原因随执行详情显示。 -->
        <el-tab-pane :label="$t('uiAutomation.execution.errorInfo')" name="error" v-if="['failed', 'error', 'aborted'].includes(currentExecution.status)">
            <div class="errors-container">
              <div v-if="currentExecution.error_message" class="error-item">
                <div class="error-content">
                  <pre class="error-text">{{ currentExecution.error_message }}</pre>
                </div>
              </div>
              <el-empty v-else :description="$t('uiAutomation.execution.noError')" />
            </div>
          </el-tab-pane>
        </el-tabs>
      </div>
      <template #footer>
        <el-button @click="showDetailDialog = false">{{ $t('uiAutomation.common.close') }}</el-button>
      </template>
    </el-dialog>

    <!-- 重跑测试用例对话框 -->
    <el-dialog v-model="showRerunDialogVisible" :title="$t('uiAutomation.execution.rerunTitle')" width="500px">
      <el-form :model="rerunFormData" label-width="100px">
        <el-form-item :label="$t('uiAutomation.execution.testEngine')">
          <el-radio-group v-model="rerunFormData.engine">
            <el-radio label="playwright">Playwright</el-radio>
            <el-radio label="selenium">Selenium</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item :label="$t('uiAutomation.execution.browserFilter')">
          <el-select v-model="rerunFormData.browser" style="width: 100%">
            <el-option label="Chrome" value="chrome" />
            <el-option label="Firefox" value="firefox" />
            <el-option label="Safari" value="safari" />
            <el-option label="Edge" value="edge" />
          </el-select>
        </el-form-item>
        <el-form-item :label="$t('uiAutomation.execution.executionMode')">
          <el-radio-group v-model="rerunFormData.headless">
            <el-radio :label="false">{{ $t('uiAutomation.execution.headedMode') }}</el-radio>
            <el-radio :label="true">{{ $t('uiAutomation.execution.headlessMode') }}</el-radio>
          </el-radio-group>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="showRerunDialogVisible = false">{{ $t('uiAutomation.common.cancel') }}</el-button>
        <el-button type="primary" @click="handleRerun" :loading="rerunning">{{ $t('uiAutomation.execution.confirmRerun') }}</el-button>
      </template>
    </el-dialog>

    <!-- 失败截图放大预览 -->
    <ScreenshotViewer
      v-model="showScreenshotPreview"
      :screenshot="currentScreenshot"
    />
  </div>
</template>

<script setup>
import { ref, reactive, onMounted, onBeforeUnmount, computed, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Search, View, WarningFilled, Refresh, Delete, CircleClose } from '@element-plus/icons-vue'
import { useI18n } from 'vue-i18n'
import { useRoute, useRouter } from 'vue-router'
import { getPreferredProjectId, useRememberedProject } from '@/utils/projectSelection'
import ExecutionStepHeader from '@/components/ui-automation/ExecutionStepHeader.vue'
import ScreenshotViewer from '@/components/ui-automation/ScreenshotViewer.vue'
import {
  getTestCaseExecutions,
  getTestCaseExecutionDetail,
  stopTestCaseExecution,
  getUiProjectOptions,
  deleteTestCaseExecution,
  batchDeleteTestCaseExecutions,
  runTestCase
} from '@/api/ui_automation'

const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const scheduledTaskId = computed(() => route.query.scheduled_task || undefined)
let initialized = false

// 任务筛选保存在 URL 中，刷新、前进后退和同页面切换任务都能恢复。
const clearTaskFilter = () => {
  const query = { ...route.query }
  delete query.scheduled_task
  delete query.task_name
  router.replace({ query })
}

// 项目和执行数据
const projects = ref([])
const projectId = ref('')
useRememberedProject(projectId, projects, 'ui-automation')
const executions = ref([])
const loading = ref(true)
const total = ref(0)
const pagination = reactive({
  currentPage: 1,
  pageSize: 20
})

// 搜索和筛选
const queryParams = reactive({
  project: undefined,
  search: '',
  status: ''
})
const selectedIds = ref([])
const stoppingIds = reactive(new Set())

// 详情对话框相关
const showDetailDialog = ref(false)
const activeTab = ref('logs')
const currentExecution = ref(null)
let executionDetailRequestId = 0

// 失败截图放大预览
const showScreenshotPreview = ref(false)
const currentScreenshot = ref(null)
const openScreenshotPreview = (screenshot) => {
  if (!screenshot?.url) return
  currentScreenshot.value = screenshot
  showScreenshotPreview.value = true
}

// 重跑对话框相关
const showRerunDialogVisible = ref(false)
const rerunning = ref(false)
const rerunFormData = reactive({
  testCaseId: null,
  engine: 'playwright',
  browser: 'chrome',
  headless: false
})

// 格式化日期时间
const formatDateTime = (dateString) => {
  if (!dateString) return '-'
  const date = new Date(dateString)
  if (isNaN(date.getTime())) return '-'
  return date.toLocaleString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit'
  })
}

// 处理图片加载错误
const handleImageError = (event, screenshot) => {
  console.error('Screenshot load failed:', screenshot)
  const img = event.target
  img.style.display = 'none'
  // Show error message after image
  const errorDiv = img.parentElement.querySelector('.img-load-error')
  if (!errorDiv) {
    const div = document.createElement('div')
    div.className = 'img-load-error'
    div.innerHTML = `
      <i class="el-icon-warning"></i>
      <span>${t('uiAutomation.execution.imageLoadFailed')}</span>
    `
    img.parentElement.appendChild(div)
  }
}

// 格式化持续时间（execution_time单位是秒）
const formatDuration = (seconds) => {
  if (!seconds && seconds !== 0) return '-'

  const totalSeconds = Math.floor(seconds)
  const hours = Math.floor(totalSeconds / 3600)
  const minutes = Math.floor((totalSeconds % 3600) / 60)
  const secs = totalSeconds % 60

  if (hours > 0) {
    return `${hours}h ${minutes}m ${secs}s`
  } else if (minutes > 0) {
    return `${minutes}m ${secs}s`
  } else {
    return `${secs}s`
  }
}

// 获取状态样式
const getStatusType = (status) => {
  const statusMap = {
    'pending': 'info',
    'running': 'warning',
    'stopping': 'warning',
    'aborted': 'info',
    'passed': 'success',
    'failed': 'danger',
    'error': 'danger'
  }
  return statusMap[status] || 'info'
}

// 获取状态文本
const getStatusText = (status) => {
  const statusMap = {
    'pending': t('uiAutomation.status.pending'),
    'running': t('uiAutomation.status.running'),
    'stopping': t('uiAutomation.status.stopping'),
    'aborted': t('uiAutomation.status.aborted'),
    'passed': t('uiAutomation.status.passed'),
    'failed': t('uiAutomation.status.failed'),
    'error': t('uiAutomation.status.error')
  }
  return statusMap[status] || status
}

// 获取浏览器文本
const getBrowserText = (browser) => {
  const browserMap = {
    'chrome': 'Chrome',
    'firefox': 'Firefox',
    'safari': 'Safari',
    'edge': 'Edge'
  }
  return browserMap[browser] || browser || 'Chrome'
}

// 解析执行日志
const parseExecutionLogs = (logs) => {
  if (!logs) return []
  try {
    return typeof logs === 'string' ? JSON.parse(logs) : logs
  } catch (e) {
    console.error('解析执行日志失败:', e)
    return []
  }
}

// 加载项目列表
const loadProjects = async () => {
  try {
    projects.value = await getUiProjectOptions()
  } catch (error) {
    ElMessage.error(t('uiAutomation.project.messages.loadFailed'))
    console.error('获取项目列表失败:', error)
  }
}

// 加载执行列表
let listRequestId = 0
let stopRefreshTimer
let disposed = false
const loadExecutions = async ({ background = false } = {}) => {
  if (disposed) return
  // 切换任务或项目时，忽略上一个筛选条件的慢响应。
  clearTimeout(stopRefreshTimer)
  const requestId = ++listRequestId
  if (!background) loading.value = true
  try {
    const params = {
      page: pagination.currentPage,
      page_size: pagination.pageSize,
      ...queryParams
    }

    // 添加项目筛选
    if (projectId.value) {
      params.project = projectId.value
    } else {
      params.project = undefined // Ensure project is undefined if not selected
    }

    if (scheduledTaskId.value) params.scheduled_task = scheduledTaskId.value
    const response = await getTestCaseExecutions(params)
    if (requestId !== listRequestId) return
    executions.value = response.data.results || response.data
    total.value = response.data.count || executions.value.length
  } catch (error) {
    if (requestId !== listRequestId) return
    if (!background) ElMessage.error(t('uiAutomation.execution.messages.loadFailed'))
    console.error('获取执行列表失败:', error)
  } finally {
    if (requestId === listRequestId) {
      loading.value = false
      // 停止请求和实际退出分开，列表刷新直到浏览器回收完成。
      if (executions.value.some(row => row.status === 'stopping')) {
        stopRefreshTimer = setTimeout(() => loadExecutions({ background: true }), 1500)
      }
    }
  }
}

// 项目变更处理
const onProjectChange = () => {
  if (scheduledTaskId.value) {
    const query = { ...route.query, project: projectId.value }
    delete query.scheduled_task
    delete query.task_name
    router.replace({ query })
    return
  }
  // 项目切换使在途详情请求失效，避免回显上一个项目的执行信息。
  executionDetailRequestId++
  showDetailDialog.value = false
  currentExecution.value = null
  queryParams.search = ''
  queryParams.status = ''
  pagination.currentPage = 1
  loadExecutions()
}

// 搜索处理
const handleSearch = () => {
  pagination.currentPage = 1
  loadExecutions()
}

// 重置查询
const resetQuery = () => {
  queryParams.search = ''
  queryParams.status = ''
  pagination.currentPage = 1
  loadExecutions()
}

// 分页处理
const handleSizeChange = (val) => {
  pagination.pageSize = val
  pagination.currentPage = 1
  loadExecutions()
}

const handleCurrentChange = (val) => {
  pagination.currentPage = val
  loadExecutions()
}

// 表格多选
const handleSelectionChange = (selection) => {
  selectedIds.value = selection.map(item => item.id)
}

const handleStop = async (row) => {
  if (stoppingIds.has(row.id)) return
  stoppingIds.add(row.id)
  try {
    await ElMessageBox.confirm(
      t('uiAutomation.execution.messages.stopConfirm', { name: row.test_case_name }),
      t('uiAutomation.messages.confirm.tip'),
      { type: 'warning' }
    )
    const response = await stopTestCaseExecution(row.id)
    row.status = response.data.status
    ElMessage.success(t('uiAutomation.execution.messages.stopSuccess'))
  } catch (error) {
    if (error === 'cancel' || error === 'close') return
    ElMessage.error(error.response?.data?.error || t('uiAutomation.execution.messages.stopFailed'))
  } finally {
    stoppingIds.delete(row.id)
  }
  await loadExecutions()
}

// 删除单个执行记录
const handleDelete = (row) => {
  ElMessageBox.confirm(t('uiAutomation.execution.messages.deleteConfirm'), t('uiAutomation.messages.confirm.tip'), {
    confirmButtonText: t('uiAutomation.common.confirm'),
    cancelButtonText: t('uiAutomation.common.cancel'),
    type: 'warning'
  }).then(async () => {
    try {
      await deleteTestCaseExecution(row.id)
      ElMessage.success(t('uiAutomation.execution.messages.deleteSuccess'))
      loadExecutions()
    } catch (error) {
      console.error('删除失败:', error)
      ElMessage.error(t('uiAutomation.execution.messages.deleteFailed'))
    }
  })
}

// 批量删除执行记录
const handleBatchDelete = () => {
  if (selectedIds.value.length === 0) return

  ElMessageBox.confirm(t('uiAutomation.execution.messages.batchDeleteConfirm', { count: selectedIds.value.length }), t('uiAutomation.messages.confirm.tip'), {
    confirmButtonText: t('uiAutomation.common.confirm'),
    cancelButtonText: t('uiAutomation.common.cancel'),
    type: 'warning'
  }).then(async () => {
    try {
      await batchDeleteTestCaseExecutions(selectedIds.value)
      ElMessage.success(t('uiAutomation.execution.messages.batchDeleteSuccess'))
      selectedIds.value = []
      loadExecutions()
    } catch (error) {
      console.error('批量删除失败:', error)
      ElMessage.error(t('uiAutomation.execution.messages.batchDeleteFailed'))
    }
  })
}

// 与报告结果列表一致，由用例页面按 test_case_id 定位并选中用例。
const viewTestCase = (execution) => {
  if (!execution.test_case) return
  router.push({ name: 'UiTestCases', query: { test_case_id: execution.test_case } })
}

// 查看执行详情
const viewExecutionDetail = async (execution) => {
  // 列表只含摘要；按需加载完整详情，并忽略快速切换记录后的过期响应。
  const requestId = ++executionDetailRequestId
  try {
    const response = await getTestCaseExecutionDetail(execution.id)
    if (requestId !== executionDetailRequestId) return
    currentExecution.value = response.data
    activeTab.value = 'logs'
    showDetailDialog.value = true
  } catch (error) {
    if (requestId !== executionDetailRequestId) return
    ElMessage.error(t('uiAutomation.execution.messages.loadDetailFailed'))
    console.error('加载执行详情失败:', error)
  }
}

// 显示重跑对话框
const showRerunDialog = (execution) => {
  rerunFormData.testCaseId = execution.test_case
  rerunFormData.engine = execution.engine || 'playwright'
  rerunFormData.browser = execution.browser || 'chrome'
  rerunFormData.headless = execution.headless || false
  showRerunDialogVisible.value = true
}

// 执行重跑
const handleRerun = async () => {
  if (!rerunFormData.testCaseId) {
    ElMessage.error(t('uiAutomation.execution.messages.invalidCaseId'))
    return
  }

  rerunning.value = true
  try {
    const response = await runTestCase(rerunFormData.testCaseId, {
      engine: rerunFormData.engine,
      browser: rerunFormData.browser,
      headless: rerunFormData.headless
    })

    // 无论成功失败，都关闭弹框并刷新列表
    showRerunDialogVisible.value = false

    // 延迟一下再刷新，确保后端已经保存完成
    setTimeout(async () => {
      await loadExecutions()
    }, 500)

    // 根据返回结果显示消息
    if (response.data.success) {
      ElMessage.success(t('uiAutomation.execution.messages.rerunSuccess'))
    } else {
      ElMessage.warning(t('uiAutomation.execution.messages.rerunCompleteWithFailure') + ': ' + (response.data.errors?.[0]?.message || t('uiAutomation.execution.messages.viewDetails')))
    }
  } catch (error) {
    showRerunDialogVisible.value = false
    ElMessage.error(t('uiAutomation.execution.messages.rerunFailed') + ': ' + (error.response?.data?.error || error.response?.data?.message || error.message || t('uiAutomation.messages.error.unknown')))
    console.error('重跑失败:', error)
    // 即使失败也刷新列表，因为可能已经创建了执行记录
    setTimeout(async () => {
      await loadExecutions()
    }, 500)
  } finally {
    rerunning.value = false
  }
}

// 路由参数变化时重新加载；首次加载等待项目候选项就绪。
watch(() => [route.query.scheduled_task, route.query.project], () => {
  if (!initialized) return
  executionDetailRequestId++
  if (route.query.project) {
    projectId.value = projects.value.find(item => String(item.id) === String(route.query.project))?.id || ''
  }
  showDetailDialog.value = false
  currentExecution.value = null
  pagination.currentPage = 1
  loadExecutions()
})

onMounted(async () => {
  await loadProjects()
  if (route.query.project) {
    projectId.value = projects.value.find(item => String(item.id) === String(route.query.project))?.id || ''
  } else if (projects.value.length > 0) {
    projectId.value = getPreferredProjectId(projects.value, projects.value[0].id)
  }
  initialized = true
  await loadExecutions()
})

onBeforeUnmount(() => {
  disposed = true
  listRequestId++
  clearTimeout(stopRefreshTimer)
})
</script>

<style scoped lang="scss">
.page-container {
  height: 100%;
  overflow-y: auto;
}

.title-group {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.task-filter-tag {
  flex-shrink: 0;
}

// 用例名称较长时保持单行并显示省略号，悬停时通过 title 查看完整名称。
.case-name-link {
  display: flex;
  justify-content: flex-start;
  min-width: 0;
  max-width: 100%;
}

.case-name-link :deep(.el-link__inner) {
  display: block;
  min-width: 0;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 固定操作列宽度并禁止按钮换行，确保三项操作保持在同一行。 */
:deep(.action-col .cell) {
  white-space: nowrap;
}

// 与脚本/套件列表一致：文字按钮 + 紧凑间距，操作列居中。
.row-actions {
  display: flex;
  align-items: center;
  justify-content: center;
  flex-wrap: nowrap;
  gap: 2px;
  white-space: nowrap;
}

.row-actions :deep(.el-button) {
  margin: 0;
  padding: 0 4px;
}

.execution-detail {
  .execution-tabs {
    margin-top: 20px;
  }

  .logs-container {
    max-height: 500px;
    overflow-y: auto;
    background: #f5f7fa;
    padding: 10px;
    border-radius: 4px;

    .log-item {
      margin-bottom: 10px;
      padding: 12px;
      background: white;
      border-radius: 4px;
      border-left: 3px solid #409eff;

      &:last-child {
        margin-bottom: 0;
      }

      .log-error {
        display: flex;
        align-items: flex-start;  /* 改为 flex-start，适配多行文本 */
        gap: 8px;
        color: #f56c6c;
        background: #fef0f0;
        padding: 8px 12px;
        border-radius: 4px;
        margin-top: 8px;
        font-size: 14px;

        .error-message {
          margin: 0;
          padding: 0;
          font-family: 'Consolas', 'Monaco', 'Courier New', monospace;
          font-size: 13px;
          line-height: 1.6;
          white-space: pre-wrap;  /* 保留换行符和空格 */
          word-break: break-word;  /* 长单词换行 */
          flex: 1;
        }

        .el-icon {
          margin-top: 2px;  /* 图标与文本顶部对齐 */
          flex-shrink: 0;  /* 图标不缩小 */
        }
      }
    }
  }

  .screenshots-container {
    max-height: 600px;
    overflow-y: auto;

    .screenshot-item {
      text-align: center;

      h5 {
        margin: 0 0 10px 0;
        color: #303133;
        font-size: 14px;
      }

      .screenshot-wrapper {
        position: relative;
      }

      .screenshot-img {
        max-width: 100%;
        border: 1px solid #dcdfe6;
        border-radius: 4px;
        box-shadow: 0 2px 12px rgba(0, 0, 0, 0.1);
        cursor: zoom-in;
      }

      .screenshot-error {
        display: inline-flex;
        align-items: center;
        gap: 8px;
        padding: 12px 20px;
        background: #fef0f0;
        color: #f56c6c;
        border: 1px solid #fbc4c4;
        border-radius: 4px;
        font-size: 14px;

        .el-icon {
          font-size: 16px;
        }
      }

      .img-load-error {
        display: inline-flex;
        align-items: center;
        gap: 8px;
        padding: 12px 20px;
        background: #fff7e6;
        color: #e6a23c;
        border: 1px solid #f5dab1;
        border-radius: 4px;
        font-size: 14px;
        margin-top: 10px;

        i {
          font-size: 16px;
        }
      }

      .screenshot-time {
        margin: 10px 0 0 0;
        color: #909399;
        font-size: 12px;
      }
    }
  }

  .errors-container {
    height: 100%;
    overflow-y: auto;
  }

  .error-item {
    background: #fff;
    border-radius: 4px;
  }

  .error-item:last-child {
    margin-bottom: 0;
  }

  .error-content {
    display: flex;
    flex-direction: column;
  }

  .error-text {
    margin: 0;
    padding: 15px;
    background: #2d2d2d;
    color: #ff6b6b;
    border-radius: 4px;
    font-family: 'Courier New', Courier, monospace;
    font-size: 13px;
    line-height: 1.6;
    white-space: pre-wrap;
    word-wrap: break-word;
    overflow-x: auto;
  }

}
</style>
