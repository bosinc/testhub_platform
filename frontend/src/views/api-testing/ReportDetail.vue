<template>
  <div class="report-detail-page page-container">
    <div class="page-header">
      <div class="header-left">
        <el-button
          link
          class="back-btn"
          :icon="ArrowLeft"
          :aria-label="$t('apiTesting.common.back')"
          @click="goBack"
        />
        <h1 class="page-title">{{ $t('apiTesting.report.reportDetail') }}</h1>
        <span class="report-no">#{{ reportId }}</span>
        <el-tag v-if="report" :type="getStatusType(report.status)">
          {{ getStatusText(report.status) }}
        </el-tag>
      </div>
      <el-button :icon="Refresh" :loading="loading" @click="loadReport">
        {{ $t('apiTesting.common.refresh') }}
      </el-button>
    </div>

    <div class="page-body" v-loading="loading">
      <el-empty v-if="!loading && !report" :description="$t('apiTesting.report.notFound')" />

      <template v-else-if="report">
        <el-card shadow="never" class="detail-card">
          <template #header>
            <span class="card-title">{{ $t('apiTesting.report.basicInfo') }}</span>
          </template>
          <el-descriptions :column="3" border>
            <!-- 与 UI 报告对齐首行信息；手动执行或关联任务已删除时显示占位符。 -->
            <el-descriptions-item :label="$t('apiTesting.report.reportId')">{{ report.id }}</el-descriptions-item>
            <el-descriptions-item :label="$t('apiTesting.report.testSuite')">{{ report.test_suite_name || '-' }}</el-descriptions-item>
            <el-descriptions-item :label="$t('apiTesting.scheduledTask.relatedTask')">{{ report.scheduled_task_name || '-' }}</el-descriptions-item>
            <el-descriptions-item :label="$t('apiTesting.report.executionStatus')">
              <el-tag :type="getStatusType(report.status)">{{ getStatusText(report.status) }}</el-tag>
            </el-descriptions-item>
            <el-descriptions-item :label="$t('apiTesting.report.executor')">{{ report.executed_by_name || '-' }}</el-descriptions-item>
            <el-descriptions-item :label="$t('apiTesting.report.environment')">{{ report.environment_name || '-' }}</el-descriptions-item>
            <el-descriptions-item :label="$t('apiTesting.report.executionTime')">{{ formatDate(report.created_at) }}</el-descriptions-item>
            <el-descriptions-item :label="$t('apiTesting.report.startTime')">{{ formatDate(report.start_time) }}</el-descriptions-item>
            <el-descriptions-item :label="$t('apiTesting.report.endTime')">{{ formatDate(report.end_time) }}</el-descriptions-item>
            <el-descriptions-item :label="$t('apiTesting.report.duration')">{{ formatDuration(report.duration) }}</el-descriptions-item>
          </el-descriptions>
        </el-card>

        <div class="report-metrics" :title="progressTooltip">
          <div class="report-metrics__stat">
            <span class="report-metrics__label">{{ $t('apiTesting.report.passRate') }}</span>
            <span class="report-metrics__value">{{ stats.passRate }}%</span>
          </div>
          <div class="report-metrics__stat">
            <span class="report-metrics__label">{{ $t('apiTesting.report.totalTestCases') }}</span>
            <span class="report-metrics__value">{{ stats.total }}</span>
          </div>
          <div class="report-metrics__track">
            <div
              v-for="segment in progressSegments"
              :key="segment.key"
              class="report-metrics__segment"
              :class="segment.class"
              :style="{ flexGrow: segment.value }"
            />
          </div>
          <div class="report-metrics__legend">
            <span v-for="segment in legendSegments" :key="segment.key" class="legend" :class="segment.legendClass">
              {{ $t(segment.labelKey) }} {{ segment.value }}
            </span>
          </div>
        </div>

        <el-card shadow="never" class="detail-card result-card">
          <template #header>
            <div class="card-header">
              <div class="result-card-heading">
                <span class="card-title">{{ $t('apiTesting.report.executionResultDetail') }}</span>
                <div class="result-filters" role="group" :aria-label="$t('apiTesting.report.executionResultDetail')">
                  <button
                    v-for="filter in resultFilters"
                    :key="filter.key"
                    type="button"
                    class="result-filter"
                    :class="{ active: scenarioResultFilter === filter.key }"
                    :aria-pressed="scenarioResultFilter === filter.key"
                    @click="scenarioResultFilter = filter.key"
                  >
                    {{ filter.label }} ({{ filter.count }})
                  </button>
                </div>
              </div>
            </div>
          </template>

          <el-table
            :data="filteredScenarioResults"
            row-key="key"
            :expand-row-keys="visibleExpandedScenarioKeys"
            :empty-text="$t('apiTesting.report.noTestCaseResults')"
            border
            @expand-change="handleScenarioExpand"
          >
            <el-table-column type="index" :label="$t('apiTesting.report.sequence')" width="60" />
            <el-table-column :label="$t('apiTesting.report.testCase')" min-width="220">
              <template #default="{ row }">
                <!-- 沿用场景编排页的用例定位入口，标题链接可直接访问或在新标签页打开。 -->
                <div class="scenario-name-cell">
                  <router-link
                    v-if="row.scenario.scenario_case_id"
                    :to="{ name: 'ApiAutomation', query: { scenario_case_id: row.scenario.scenario_case_id } }"
                    custom
                    v-slot="{ href, navigate }"
                  >
                    <el-link class="scenario-name-link" type="primary" :href="href" @click="navigate">{{ row.name }}</el-link>
                  </router-link>
                  <span v-else class="scenario-name-link">{{ row.name }}</span>
                </div>
              </template>
            </el-table-column>
            <el-table-column :label="$t('apiTesting.report.executionStatus')" width="110" align="center">
              <template #default="{ row: { scenario } }">
                <el-tag size="small" :type="scenarioStatusType(scenario)">{{ scenarioStatusText(scenario) }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column :label="$t('apiTesting.report.requestPassCount')" width="130" align="center">
              <template #default="{ row: { scenario } }">
                {{ scenario.passed_requests ?? 0 }} / {{ scenario.total_requests ?? 0 }}
              </template>
            </el-table-column>
            <el-table-column :label="$t('apiTesting.report.startTime')" width="180" align="center">
              <template #default="{ row: { scenario } }">{{ formatDate(scenario.start_time) }}</template>
            </el-table-column>
            <el-table-column
              type="expand"
              :label="$t('apiTesting.common.operation')"
              width="100"
              align="center"
            >
              <!-- 展开列在摘要行下方渲染整行步骤明细。 -->
              <template #default="{ row: { scenario } }">
                <el-alert
                  v-if="!scenario.detail_available || !scenario.id"
                  type="info"
                  :closable="false"
                  :title="scenario.error || $t('apiTesting.report.executionRecordUnavailable')"
                />
                <div
                  v-else
                  v-loading="scenarioDetails[scenario.id]?.loading"
                  :class="{ 'scenario-detail-loading': scenarioDetails[scenario.id]?.loading }"
                >
                  <div v-if="scenarioDetails[scenario.id]?.failed" class="scenario-load-error">
                    <span>{{ $t('apiTesting.report.stepsLoadFailed') }}</span>
                    <el-button :icon="Refresh" @click="loadScenarioDetail(scenario)">{{ $t('apiTesting.report.retryLoad') }}</el-button>
                  </div>
                  <StepResultPanel
                    v-else-if="scenarioDetails[scenario.id]?.data"
                    :execution="toPanelExecution(scenario, scenarioDetails[scenario.id].data)"
                    :steps="scenarioDetails[scenario.id].data.steps || []"
                    :load-step-detail="sequence => loadScenarioStepDetail(scenario.id, sequence)"
                    :show-execution-error="false"
                    scroll-with-page
                  />
                </div>
              </template>
            </el-table-column>
          </el-table>
        </el-card>

        <el-card v-if="report.error_message" shadow="never" class="detail-card">
          <template #header><span class="card-title">{{ $t('apiTesting.report.errorInfo') }}</span></template>
          <pre class="error-text">{{ report.error_message }}</pre>
        </el-card>
      </template>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute, useRouter } from 'vue-router'
import { ArrowLeft, Refresh } from '@element-plus/icons-vue'
import { getApiSuiteExecution, getExecutionStepDetail, getExecutionSteps } from '@/api/api-testing'
import StepResultPanel from './components/scenario/StepResultPanel.vue'

const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const reportId = computed(() => route.params.id)
const report = ref(null)
const loading = ref(false)
const expandedScenarioKeys = ref(new Set())
const scenarioDetails = ref({})
const scenarioResultFilter = ref('all')
let reportRequestId = 0

const scenarioResults = computed(() => report.value?.scenario_results || [])
const resultFilters = computed(() => {
  const passed = scenarioResults.value.filter(isScenarioPassed).length
  const failed = scenarioResults.value.filter(isScenarioFailed).length
  return [
    { key: 'all', label: t('apiTesting.scenarioEditor.resultFilterAll'), count: scenarioResults.value.length },
    { key: 'passed', label: t('apiTesting.scenarioEditor.resultFilterPassed'), count: passed },
    { key: 'failed', label: t('apiTesting.scenarioEditor.resultFilterFailed'), count: failed }
  ]
})
const scenarioRows = computed(() => scenarioResults.value.map((scenario, index) => ({
  // 历史快照可能没有执行 ID，按报告中的顺序生成筛选前后的稳定行键。
  key: String(index),
  scenario,
  name: scenario.scenario_case_name || scenario.scenario_case?.name || scenario.name || '-'
})))
const filteredScenarioResults = computed(() => scenarioRows.value
  .filter(({ scenario }) => scenarioResultFilter.value === 'all' ||
    (scenarioResultFilter.value === 'passed' ? isScenarioPassed(scenario) : isScenarioFailed(scenario))))
const visibleExpandedScenarioKeys = computed(() => filteredScenarioResults.value
  .filter(({ key }) => expandedScenarioKeys.value.has(key))
  .map(({ key }) => key))
const stats = computed(() => {
  const total = Number(report.value?.total_scenarios) || scenarioResults.value.length
  const passed = Number(report.value?.passed_scenarios) || 0
  const failed = Number(report.value?.failed_scenarios) || 0
  return {
    total,
    passed,
    failed,
    passRate: total ? ((passed / total) * 100).toFixed(1) : '0.0'
  }
})

const metricSegments = [
  { key: 'passed', class: 'seg--passed', legendClass: 'legend--passed', labelKey: 'apiTesting.report.passedTestCases' },
  { key: 'failed', class: 'seg--failed', legendClass: 'legend--failed', labelKey: 'apiTesting.report.failedTestCases' }
]
const withValues = () => metricSegments.map((segment) => ({ ...segment, value: stats.value[segment.key] || 0 }))
const progressSegments = computed(() => withValues().filter((segment) => segment.value > 0))
const legendSegments = computed(withValues)
const progressTooltip = computed(() => progressSegments.value.map((segment) => `${t(segment.labelKey)} ${segment.value}`).join(' · '))

const loadReport = async () => {
  if (!reportId.value) return
  const requestId = ++reportRequestId
  loading.value = true
  report.value = null
  expandedScenarioKeys.value.clear()
  scenarioDetails.value = {}
  scenarioResultFilter.value = 'all'
  try {
    const response = await getApiSuiteExecution(reportId.value)
    if (requestId !== reportRequestId) return
    report.value = response.data
  } catch (error) {
    if (requestId !== reportRequestId) return
    report.value = null
    console.error('加载接口测试报告详情失败:', error)
  } finally {
    if (requestId === reportRequestId) loading.value = false
  }
}

// 同一报告内复用已加载的明细；刷新、切换报告或卸载后忽略旧响应。
const loadScenarioDetail = async (scenario) => {
  if (!scenario?.detail_available || !scenario.id) return
  const cached = scenarioDetails.value[scenario.id]
  if (cached?.loading || cached?.data) return
  const requestId = reportRequestId
  scenarioDetails.value[scenario.id] = { loading: true, failed: false, data: null }
  try {
    const { data } = await getExecutionSteps(scenario.id)
    if (requestId !== reportRequestId) return
    scenarioDetails.value[scenario.id] = { loading: false, failed: false, data }
  } catch (error) {
    if (requestId !== reportRequestId) return
    scenarioDetails.value[scenario.id] = { loading: false, failed: true, data: null }
    console.error('加载场景步骤明细失败:', error)
  }
}

// 报告首屏只加载步骤摘要，抽屉打开后再读取当前步骤的完整内容。
const loadScenarioStepDetail = async (executionId, sequence) => {
  const { data } = await getExecutionStepDetail(executionId, sequence)
  return data
}

const handleScenarioExpand = (row, expandedRows) => {
  // 筛选暂时隐藏的行也保留展开状态，切回时复用原来的步骤明细。
  if (expandedRows.some(({ key }) => key === row.key)) {
    expandedScenarioKeys.value.add(row.key)
    loadScenarioDetail(row.scenario)
  } else {
    expandedScenarioKeys.value.delete(row.key)
  }
}

const goBack = () => router.push('/api-testing/reports')

const getStatusType = (status) => ({
  PENDING: 'info', RUNNING: 'warning', COMPLETED: 'success', FAILED: 'danger', CANCELLED: 'info'
}[status] || 'info')

const getStatusText = (status) => {
  const key = { PENDING: 'pending', RUNNING: 'running', COMPLETED: 'completed', FAILED: 'failed', CANCELLED: 'cancelled' }[status]
  return key ? t(`apiTesting.report.status.${key}`) : status || '-'
}

const isScenarioPassed = (scenario) => {
  // 套件结果是场景在本次套件执行中的最终结论，优先于单次执行记录状态。
  if (scenario.suite_status) return scenario.suite_status === 'COMPLETED'
  // 已有明确结论时必须尊重结论，控制流步骤失败但请求失败数为 0 时也应显示失败。
  if (scenario.conclusion) return scenario.conclusion === 'PASSED'
  return scenario.status === 'COMPLETED' && !scenario.failed_requests
}
const isScenarioFailed = (scenario) => {
  if (scenario.suite_status) return scenario.suite_status === 'FAILED'
  if (scenario.conclusion) return scenario.conclusion === 'FAILED'
  return scenario.status === 'FAILED' || Number(scenario.failed_requests) > 0
}
const scenarioStatusType = (scenario) => isScenarioPassed(scenario) ? 'success' : 'danger'
const scenarioStatusText = (scenario) => scenarioStatusType(scenario) === 'success' ? t('apiTesting.report.passed') : t('apiTesting.report.failed')
const toPanelExecution = (scenario, detail) => ({
  // 步骤数（含脚本、循环等）取 summary，请求数只统计 HTTP 步骤。
  summary: detail?.summary || {},
  passed: detail?.passed ?? scenario.passed_requests ?? 0,
  failed: detail?.failed ?? scenario.failed_requests ?? 0,
  skipped: detail?.skipped ?? scenario.skipped_steps ?? 0,
  total: detail?.total ?? scenario.total_requests ?? 0
})
const formatDate = (value) => value ? new Date(value).toLocaleString() : '-'
const formatDuration = (seconds) => {
  const value = Number(seconds)
  if (!Number.isFinite(value)) return '-'
  if (value < 60) return `${value.toFixed(1)}s`
  return `${Math.floor(value / 60)}m${Math.round(value % 60)}s`
}

watch(reportId, () => {
  report.value = null
  loadReport()
}, { immediate: true })

onBeforeUnmount(() => { reportRequestId++ })
</script>

<style scoped lang="scss">
.report-detail-page { height: 100%; display: flex; flex-direction: column; overflow: hidden; }
.page-header { flex: none; }
.header-left { display: flex; align-items: center; gap: 8px; min-width: 0; }
.back-btn { flex: none; padding: 0; font-size: 18px; }
.page-title { white-space: nowrap; }
.report-no { color: #909399; font-size: 14px; }
/* 预留滚动条位置，展开行撑高页面时表格列宽不变。 */
.page-body { flex: 1; min-height: 200px; overflow-y: auto; scrollbar-gutter: stable; padding-bottom: 10px; }
.detail-card { margin-bottom: 10px; border: none; border-radius: 4px; }
.detail-card :deep(.el-card__header) { padding: 12px 20px; background: #fafafa; }
.detail-card :deep(.el-card__body) { padding: 20px; }
.card-header { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.card-title { color: #303133; font-size: 16px; font-weight: 600; }
.result-card-heading { display: flex; align-items: center; gap: 18px; min-width: 0; }
.result-filters { display: flex; align-items: center; gap: 6px; }
.result-filter { padding: 7px 14px; border: 0; border-radius: 8px; background: transparent; color: #606266; cursor: pointer; font-size: 13px; white-space: nowrap; }
.result-filter:hover { color: var(--el-color-primary); }
.result-filter.active { background: #f5f7fa; color: #303133; box-shadow: 0 1px 4px rgb(0 0 0 / 8%); }
.card-subtitle { color: #909399; font-size: 13px; }
.report-metrics { display: flex; align-items: center; gap: 18px; flex-wrap: wrap; margin-bottom: 10px; padding: 10px 14px; background: #fff; border: 1px solid var(--el-border-color-lighter); border-radius: 4px; }
.report-metrics__stat { display: inline-flex; align-items: baseline; gap: 6px; }
.report-metrics__label { color: var(--el-text-color-secondary); font-size: 14px; font-weight: 500; }
.report-metrics__value { color: var(--el-text-color-primary); font-size: 14px; font-weight: 600; }
.report-metrics__track { display: flex; flex: 1 1 160px; gap: 1px; min-width: 110px; height: 8px; }
.report-metrics__segment { min-width: 2px; border-radius: 4px; transition: flex-grow 300ms ease; }
.seg--passed { background: var(--el-color-success); }
.seg--failed { background: var(--el-color-danger); }
.report-metrics__legend { display: flex; gap: 12px; flex-wrap: wrap; color: var(--el-text-color-secondary); font-size: 14px; }
.legend { display: inline-flex; align-items: center; gap: 5px; }
.legend::before { width: 7px; height: 7px; content: ''; border-radius: 50%; background: var(--el-border-color-lighter); }
.legend--passed::before { background: var(--el-color-success); }
.legend--failed::before { background: var(--el-color-danger); }
.result-card :deep(.el-table__cell.el-table__expanded-cell) { padding: 14px 16px; }
/* 只在加载期间预留加载动画需要的高度。 */
.scenario-detail-loading { min-height: 64px; }
.scenario-load-error { display: flex; align-items: center; gap: 12px; padding: 16px 0; color: var(--el-color-danger); }
.scenario-name-cell { width: 100%; min-width: 0; overflow: hidden; }
.scenario-name-link { display: inline-block; max-width: 100%; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.error-text { margin: 0; padding: 14px; overflow: auto; color: var(--el-color-danger); background: #fff5f5; border-radius: 4px; white-space: pre-wrap; }
@media screen and (max-width: 720px) { .page-title { font-size: 18px; } .report-metrics__track { flex-basis: 100%; order: 3; } .result-card-heading { flex-wrap: wrap; gap: 8px; } .result-filter { padding: 6px 9px; } }
</style>
