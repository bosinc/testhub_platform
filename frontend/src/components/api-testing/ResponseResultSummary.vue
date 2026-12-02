<template>
  <div class="result-assertions">
    <template v-if="assertions.length">
      <div class="result-assertions-title">{{ $t('apiTesting.interface.assertionResults') }}</div>
      <div
        v-for="(assertion, index) in assertions"
        :key="index"
        class="result-assertion"
        :class="{ failed: !assertion.passed }"
      >
        <span class="result-assertion-index">{{ index + 1 }}.</span>
        <span
          class="status-dot"
          :class="assertion.passed ? 'is-passed' : 'is-failed'"
          :aria-label="$t(assertion.passed ? 'apiTesting.interface.passed' : 'apiTesting.interface.failed')"
          role="img"
        />
        <span class="result-assertion-content">
          <span class="result-assertion-expression">{{ assertionExpression(assertion) }}</span>
          <span v-if="assertion.error" class="result-assertion-error"> | {{ assertion.error }}</span>
          <span v-else class="result-assertion-values">
            · {{ $t('apiTesting.interface.expected') }} {{ formatValue(assertion.type === 'header' ? assertion.expected_value : assertion.expected) }}
            · {{ $t('apiTesting.interface.actual') }} {{ formatValue(assertion.actual) }}
          </span>
        </span>
      </div>
    </template>
    <!-- 诊断与断言共用结果容器，正文区域只保留响应内容和操作。 -->
    <div v-if="diagnostics" class="result-diagnostics" :class="{ 'has-assertions': assertions.length }">
      <div class="result-assertions-title">{{ $t('apiTesting.execution.diagnosticInfo') }}</div>
      <ScriptExecutionDetails :details="diagnostics" :show-summary="false" />
    </div>
  </div>
</template>

<script setup>
import { useI18n } from 'vue-i18n'
import ScriptExecutionDetails from './ScriptExecutionDetails.vue'

defineProps({
  assertions: { type: Array, default: () => [] },
  diagnostics: { type: Object, default: null }
})
const { t } = useI18n()

// 沿用步骤详情的断言表达式，接口调试和执行记录保持一致。
function assertionExpression(assertion) {
  const hasValue = value => value !== null && value !== undefined && value !== ''
  const expected = hasValue(assertion.expected) ? formatValue(assertion.expected) : ''
  const jsonPath = assertion.json_path || '$'
  const operatorKeys = {
    equals: 'equals',
    not_equals: 'notEquals',
    exists: 'exists',
    not_exists: 'notExists',
    is_not_empty: 'isNotEmpty',
    is_empty: 'isEmpty',
    is_string: 'isString',
    is_number: 'isNumber',
    is_boolean: 'isBoolean',
    is_array: 'isArray',
    is_object: 'isObject',
    includes: 'includes',
    not_includes: 'notIncludes',
    contains: 'contains',
    not_contains: 'notContains',
    at_least: 'atLeast',
    greater_than: 'greaterThan',
    less_than: 'lessThan',
    close_to: 'closeTo',
    length: 'length',
    matches: 'matches'
  }
  const operator = assertion.operator || 'equals'
  const operatorLabel = operatorKeys[operator]
    ? t(`apiTesting.interface.assertionOperators.${operatorKeys[operator]}`)
    : operator
  const withExpected = value => value == null || value === '' ? '' : ` ${value}`

  if (assertion.type === 'status_code') return `HTTP 状态码 ${operatorLabel}${withExpected(expected)}`
  if (assertion.type === 'response_time') return `响应时间 ≤ ${expected} ms`
  if (assertion.type === 'contains') return `响应内容 ${operatorLabel}${withExpected(expected)}`
  if (assertion.type === 'json_path') {
    return `${jsonPath} ${operatorLabel}${withExpected(expected)}`.trim()
  }
  if (assertion.type === 'header') {
    const headerExpected = hasValue(assertion.expected_value) ? formatValue(assertion.expected_value) : ''
    return `Header ${assertion.header_name || '—'} ${operatorLabel}${withExpected(headerExpected)}`
  }
  if (assertion.type === 'equals') return `响应内容 ${operatorLabel}${withExpected(expected)}`
  return assertion.name || assertion.type || '—'
}

function formatValue(value) {
  if (value == null) return '—'
  if (typeof value === 'string') return value
  try { return JSON.stringify(value, null, 2) } catch { return String(value) }
}
</script>

<style scoped>
.result-assertions { min-width: 0; padding: 12px 14px; border-radius: 8px; background: #f8f9fb; }
.result-assertions-title { margin-bottom: 9px; font-size: 13px; font-weight: 600; color: #303133; }
.result-assertion { display: flex; align-items: flex-start; gap: 7px; min-width: 0; padding: 7px 0; color: #606266; font-size: 13px; line-height: 1.5; }
.result-assertion + .result-assertion { border-top: 1px solid #ebeef5; }
.result-assertion-index { flex: 0 0 16px; color: #909399; text-align: right; }
.result-assertion > .status-dot { margin-top: 6px; }
.result-assertion-content { flex: 1 1 auto; min-width: 0; overflow-wrap: anywhere; }
.result-assertion-expression, .result-assertion-values, .result-assertion-error { overflow-wrap: anywhere; }
.result-assertion-expression { color: #606266; }
.result-assertion-values, .result-assertion-error { color: #909399; }
.result-assertion-error { color: var(--el-color-danger); }
.status-dot { display: inline-block; width: 7px; height: 7px; flex: 0 0 7px; border-radius: 50%; }
.status-dot.is-passed { background: #67c23a; }
.status-dot.is-failed { background: #f56c6c; }
.result-diagnostics { min-width: 0; color: #606266; font-size: 13px; line-height: 1.5; overflow-wrap: anywhere; }
.result-diagnostics.has-assertions { margin-top: 12px; padding-top: 12px; border-top: 1px solid #ebeef5; }
.result-diagnostics :deep(.script-execution-details) { padding: 0; }
</style>
