<template>
  <div class="history-table">
    <el-table
      :data="data"
      v-loading="loading"
      style="width: 100%"
      @selection-change="$emit('selection-change', $event)"
    >
      <el-table-column type="selection" width="30" align="center" :selectable="canDelete" />
      <el-table-column prop="id" label="ID" width="50" align="center" />
      <el-table-column prop="request.name" :label="$t('apiTesting.component.historyTable.requestName')" min-width="200" />
      <el-table-column :label="$t('apiTesting.scheduledTask.relatedTask')" min-width="140" show-overflow-tooltip>
        <template #default="{ row }">{{ row.scheduled_task_name || '-' }}</template>
      </el-table-column>
      <el-table-column prop="request.method" :label="$t('apiTesting.component.historyTable.method')" width="80">
        <template #default="scope">
          <el-tag :type="getMethodType(scope.row.request.method)" size="small">
            {{ scope.row.request.method }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="request_data.url" :label="$t('apiTesting.component.historyTable.url')" min-width="300" show-overflow-tooltip />
      <el-table-column prop="status_code" :label="$t('apiTesting.component.historyTable.statusCode')" width="100">
        <template #default="scope">
          <el-tag
            v-if="scope.row.status_code"
            :type="getStatusType(scope.row.status_code)"
            size="small"
          >
            {{ scope.row.status_code }}
          </el-tag>
          <el-tag v-else type="danger" size="small">{{ $t('apiTesting.component.historyTable.error') }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column :label="$t('apiTesting.execution.result')" min-width="125">
        <template #default="scope">
          <el-tag v-if="scope.row.execution_details?.status" :type="executionStatusType(scope.row.execution_details.status)">
            {{ executionStatusLabel($t, scope.row.execution_details.status) }}
          </el-tag>
          <span v-else>—</span>
        </template>
      </el-table-column>
      <el-table-column prop="response_time" :label="$t('apiTesting.component.historyTable.responseTime')" width="100">
        <template #default="scope">
          {{ scope.row.response_time?.toFixed(0) || 0 }}ms
        </template>
      </el-table-column>
      <el-table-column prop="environment.name" :label="$t('apiTesting.component.historyTable.environment')" width="100">
        <template #default="scope">
          {{ scope.row.environment?.name || $t('apiTesting.component.historyTable.noEnvironment') }}
        </template>
      </el-table-column>
      <el-table-column prop="executed_by.username" :label="$t('apiTesting.component.historyTable.executor')" width="120" />
      <el-table-column prop="executed_at" :label="$t('apiTesting.component.historyTable.executionTime')" width="180">
        <template #default="scope">
          {{ formatDate(scope.row.executed_at) }}
        </template>
      </el-table-column>
      <el-table-column :label="$t('apiTesting.common.operation')" width="180" fixed="right" align="center">
        <template #default="scope">
          <div class="row-actions">
          <el-button link type="primary" @click="$emit('view-detail', scope.row)" size="small">
            {{ $t('apiTesting.component.historyTable.viewDetail') }}
          </el-button>
          <el-button link type="primary" @click="$emit('retry-request', scope.row)" size="small">
            {{ $t('apiTesting.component.historyTable.retryRequest') }}
          </el-button>
          <el-button v-if="canDelete(scope.row)" link type="danger" @click="$emit('delete-item', scope.row)" size="small">
            {{ $t('apiTesting.component.historyTable.delete') }}
          </el-button>
          </div>
        </template>
      </el-table-column>
    </el-table>
  </div>
</template>

<script setup>
import dayjs from 'dayjs'
import { executionStatusLabel, executionStatusType } from '@/utils/scriptPresentation'

defineProps({
  data: {
    type: Array,
    default: () => []
  },
  loading: {
    type: Boolean,
    default: false
  }
})

defineEmits(['view-detail', 'retry-request', 'selection-change', 'delete-item'])

// 只允许选择有删除权限的记录进行批量删除。
const canDelete = (row) => row.can_delete !== false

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
  if (status >= 200 && status < 300) return 'success'
  if (status >= 300 && status < 400) return 'warning'
  if (status >= 400) return 'danger'
  return 'info'
}

const formatDate = (dateString) => {
  return dayjs(dateString).format('YYYY-MM-DD HH:mm:ss')
}
</script>

<style scoped>
.history-table {
  height: 100%;
}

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
</style>
