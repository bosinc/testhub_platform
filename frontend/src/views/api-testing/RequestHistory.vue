<template>
  <div class="page-container">
    <div class="page-header">
      <div class="title-group">
        <h1 class="page-title">{{ $t('apiTesting.history.title') }}</h1>
        <el-tag v-if="scheduledTaskId" closable class="task-filter-tag" @close="clearTaskFilter">
          {{ $t('apiTesting.scheduledTask.relatedTask') }}: {{ route.query.task_name || `#${scheduledTaskId}` }}
        </el-tag>
      </div>
    </div>

    <div class="card-container">
      <div class="filter-bar">
        <el-form :inline="true">
          <el-form-item>
            <el-input
              v-model="searchText"
              :placeholder="$t('apiTesting.history.searchRequest')"
              style="width: 240px"
              clearable
              @input="loadHistory"
            />
          </el-form-item>
          <el-form-item>
            <el-button
              type="danger"
              :disabled="selectedIds.length === 0"
              @click="handleBatchDelete"
            >
              {{ $t('apiTesting.history.batchDelete') }}
            </el-button>
            <el-button @click="clearHistory" type="danger" plain>
              {{ $t('apiTesting.history.clearHistory') }}
            </el-button>
          </el-form-item>
        </el-form>
      </div>

      <HistoryTable
        :data="httpHistory"
        :loading="loading"
        @view-detail="viewDetail"
        @retry-request="retryRequest"
        @selection-change="handleSelectionChange"
        @delete-item="handleDelete"
      />

      <!-- 暂时隐藏请求类型 Tab，默认直接展示 HTTP 请求历史；原实现保留便于后续恢复。
      <el-tabs v-model="activeTab" @tab-change="onTabChange">
        <el-tab-pane :label="$t('apiTesting.history.httpRequest')" name="HTTP">
          <HistoryTable
            :data="httpHistory"
            :loading="loading"
            @view-detail="viewDetail"
            @retry-request="retryRequest"
            @selection-change="handleSelectionChange"
            @delete-item="handleDelete"
          />
        </el-tab-pane>
        暂时隐藏 WebSocket 历史记录入口，保留原实现便于后续恢复。
        <el-tab-pane :label="$t('apiTesting.history.websocketRequest')" name="WEBSOCKET">
          <HistoryTable
            :data="websocketHistory"
            :loading="loading"
            @view-detail="viewDetail"
            @retry-request="retryRequest"
            @selection-change="handleSelectionChange"
            @delete-item="handleDelete"
          />
        </el-tab-pane>
      </el-tabs>
      -->

      <div class="pagination">
        <el-pagination
          v-model:current-page="currentPage"
          v-model:page-size="pageSize"
          :page-sizes="[10, 20, 50, 100]"
          :total="total"
          layout="total, sizes, prev, pager, next, jumper"
          @size-change="handleSizeChange"
          @current-change="handleCurrentChange"
        />
      </div>
    </div>

    <!-- 详情对话框 -->
    <el-dialog
      v-model="showDetailDialog"
      :title="$t('apiTesting.history.requestDetail')"
      width="80%"
      :top="'5vh'"
      destroy-on-close
    >
      <div v-if="selectedHistory" class="history-detail">
        <div v-if="selectedHistory.execution_details?.status" class="history-execution-summary">
          <el-tag :type="executionStatusType(selectedHistory.execution_details.status)">
            {{ executionStatusLabel($t, selectedHistory.execution_details.status) }}
          </el-tag>
          <span v-if="selectedHistory.execution_details.duration_ms != null">
            {{ $t('apiTesting.execution.duration', { duration: Number(selectedHistory.execution_details.duration_ms).toFixed(1) }) }}
          </span>
        </div>
        <el-descriptions :title="$t('apiTesting.history.basicInfo')" :column="2" border>
          <el-descriptions-item :label="$t('apiTesting.interface.requestName')">
            {{ selectedHistory.request.name }}
          </el-descriptions-item>
          <el-descriptions-item :label="$t('apiTesting.history.requestMethod')">
            <el-tag :type="getMethodType(selectedHistory.request_data?.method || selectedHistory.request.method)">
              {{ selectedHistory.request_data?.method || selectedHistory.request.method }}
            </el-tag>
          </el-descriptions-item>
          <el-descriptions-item :label="$t('apiTesting.history.statusCode')">
            <el-tag :type="getStatusType(selectedHistory.status_code)">
              {{ selectedHistory.status_code || $t('apiTesting.history.noResponse') }}
            </el-tag>
          </el-descriptions-item>
          <el-descriptions-item :label="$t('apiTesting.history.responseTime')">
            {{ selectedHistory.response_time?.toFixed(0) || 0 }}ms
          </el-descriptions-item>
          <el-descriptions-item :label="$t('apiTesting.history.executionTime')">
            {{ formatDate(selectedHistory.executed_at) }}
          </el-descriptions-item>
          <el-descriptions-item :label="$t('apiTesting.history.executor')">
            {{ selectedHistory.executed_by?.username || '—' }}
          </el-descriptions-item>
        </el-descriptions>

        <!-- 直接展示本次执行快照，断言与诊断统一由公共响应面板呈现。 -->
        <ResponseViewer
          :key="selectedHistory.id"
          class="history-response"
          :response="selectedHistory"
          result-placement="right"
        />
      </div>

      <template #footer>
        <span>{{ $t('apiTesting.history.retryNotice') }}</span>
        <el-button @click="showDetailDialog = false">{{ $t('apiTesting.common.close') }}</el-button>
        <el-button type="primary" @click="retryRequest(selectedHistory)">
          {{ $t('apiTesting.history.retryRequest') }}
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import ResponseViewer from '@/components/api-testing/ResponseViewer.vue'
import { ref, onMounted, computed } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useI18n } from 'vue-i18n'
import { useRoute, useRouter } from 'vue-router'
import api from '@/utils/api'
import { executionStatusLabel, executionStatusType } from '@/utils/scriptPresentation'
import { deleteRequestHistory, batchDeleteRequestHistory } from '@/api/api-testing'
import dayjs from 'dayjs'
import HistoryTable from './components/HistoryTable.vue'

const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const scheduledTaskId = computed(() => route.query.scheduled_task || '')
const httpHistory = ref([])
// 暂时隐藏 WebSocket 历史状态，保留原实现便于后续恢复。
// const websocketHistory = ref([])
const loading = ref(false)
const searchText = ref('')
const currentPage = ref(1)
const pageSize = ref(20)
const total = ref(0)
const showDetailDialog = ref(false)
const selectedHistory = ref(null)
const selectedIds = ref([])

const clearTaskFilter = async () => {
  const query = { ...route.query }
  delete query.scheduled_task
  delete query.task_name
  await router.replace({ query })
  await loadHistory()
}

// 暂时隐藏请求类型 Tab 状态，默认只展示 HTTP 请求历史。
// const activeTab = ref('HTTP')
// const currentHistory = computed(() => {
//   return activeTab.value === 'HTTP' ? httpHistory.value : websocketHistory.value
// })

const getMethodType = (method) => {
  const typeMap = {
    'GET': 'success',
    'POST': 'primary',
    'PUT': 'warning',
    'DELETE': 'danger',
    'PATCH': 'info'
  }
  return typeMap[method] || 'info'
}

const getStatusType = (status) => {
  if (!status) return 'info'
  if (status >= 200 && status < 300) return 'success'
  if (status >= 300 && status < 400) return 'warning'
  if (status >= 400) return 'danger'
  return 'info'
}

const formatDate = (dateString) => {
  return dayjs(dateString).format('YYYY-MM-DD HH:mm:ss')
}

const loadHistory = async () => {
  loading.value = true
  try {
    const params = {
      page: currentPage.value,
      page_size: pageSize.value,
      // 暂时固定查询 HTTP 历史，恢复 Tab 后改回 activeTab.value。
      request__request_type: 'HTTP'
    }

    if (route.query.scheduled_task) {
      params.scheduled_task = route.query.scheduled_task
    }

    if (searchText.value) {
      params.search = searchText.value
    }

    let response
    try {
      response = await api.get('/api-testing/histories/', { params })
    } catch (error) {
      // 删除当前页最后一条记录后，原页码可能超出范围，回退到上一页再加载。
      if (error.response?.status === 404 && currentPage.value > 1) {
        currentPage.value -= 1
        await loadHistory()
        return
      }
      throw error
    }
    const data = response.data.results || response.data

    httpHistory.value = data

    total.value = response.data.count || data.length
  } catch (error) {
    ElMessage.error(t('apiTesting.messages.error.loadHistory'))
    console.error(error)
  } finally {
    loading.value = false
  }
}

// 暂时隐藏请求类型 Tab 切换逻辑，保留原实现便于后续恢复。
// const onTabChange = () => {
//   currentPage.value = 1
//   selectedIds.value = []
//   loadHistory()
// }

const handleSizeChange = (size) => {
  pageSize.value = size
  loadHistory()
}

const handleCurrentChange = (page) => {
  currentPage.value = page
  loadHistory()
}

const viewDetail = (history) => {
  selectedHistory.value = history
  showDetailDialog.value = true
}

const retryRequest = async (history) => {
  try {
    const response = await api.post(`/api-testing/requests/${history.request.id}/execute/`, {
      environment_id: history.environment?.id
    })
    ElMessage.success(t('apiTesting.messages.success.requestRetried'))
    showDetailDialog.value = false
    await loadHistory()
  } catch (error) {
    ElMessage.error(t('apiTesting.messages.error.sendFailed'))
    console.error(error)
  }
}

const clearHistory = async () => {
  try {
    await ElMessageBox.confirm(
      t('apiTesting.history.confirmClearHistory'),
      t('apiTesting.messages.confirm.clearTitle'),
      {
        confirmButtonText: t('apiTesting.common.confirm'),
        cancelButtonText: t('apiTesting.common.cancel'),
        type: 'warning'
      }
    )

    // 这里需要后端提供批量删除接口
    // 目前先用批量删除当前页的方式模拟，或者需要后端增加清空接口
    // 暂时提示未实现
    ElMessage.warning(t('apiTesting.history.clearNotImplemented'))
  } catch (error) {
    if (error !== 'cancel') {
      console.error(error)
    }
  }
}

const handleSelectionChange = (selection) => {
  selectedIds.value = selection.map(item => item.id)
}

const handleDelete = (row) => {
  ElMessageBox.confirm(t('apiTesting.history.confirmDelete'), t('apiTesting.common.tip'), {
    confirmButtonText: t('apiTesting.common.confirm'),
    cancelButtonText: t('apiTesting.common.cancel'),
    type: 'warning'
  }).then(async () => {
    try {
      await deleteRequestHistory(row.id)
      ElMessage.success(t('apiTesting.messages.success.delete'))
      loadHistory()
    } catch (error) {
      console.error('Delete failed:', error)
      ElMessage.error(t('apiTesting.messages.error.deleteFailed'))
    }
  })
}

const handleBatchDelete = () => {
  if (selectedIds.value.length === 0) return

  ElMessageBox.confirm(t('apiTesting.history.confirmBatchDelete', { n: selectedIds.value.length }), t('apiTesting.common.tip'), {
    confirmButtonText: t('apiTesting.common.confirm'),
    cancelButtonText: t('apiTesting.common.cancel'),
    type: 'warning'
  }).then(async () => {
    try {
      await batchDeleteRequestHistory(selectedIds.value)
      ElMessage.success(t('apiTesting.messages.success.batchDeleteSuccess'))
      selectedIds.value = []
      loadHistory()
    } catch (error) {
      console.error('Batch delete failed:', error)
      ElMessage.error(t('apiTesting.messages.error.batchDeleteFailed'))
    }
  })
}

onMounted(() => {
  loadHistory()
})
</script>

<style scoped>
.page-container {
  height: 100%;
  overflow-y: auto;
}

.title-group {
  display: flex;
  align-items: center;
  gap: 12px;
}

.history-detail {
  max-height: 70vh;
  overflow-y: auto;
}

.history-execution-summary {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
}

.history-response {
  margin-top: 20px;
}
</style>
