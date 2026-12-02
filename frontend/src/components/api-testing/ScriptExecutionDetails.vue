<template>
  <div v-if="stage || (details && Object.keys(details).length)" class="script-execution-details">
    <template v-if="!stage && showSummary">
      <el-tag v-if="details.status" :type="executionStatusType(details.status)">{{ executionStatusLabel($t, details.status) }}</el-tag>
      <span v-if="details.duration_ms != null"> {{ $t('apiTesting.execution.duration', { duration: Number(details.duration_ms).toFixed(1) }) }}</span>
    </template>
    <el-alert v-if="!stage && details.error" :title="executionErrorSummary($t, details.error) || executionStatusLabel($t, details.status)" type="error" :closable="false" />
    <p v-if="!stage && details.deadline_exceeded">{{ $t('apiTesting.execution.overrun', { duration: Number(details.deadline_overrun_ms || 0).toFixed(1) }) }}</p>
    <p v-if="!stage && details.body_truncated">{{ $t('apiTesting.execution.incompleteBody') }}</p>
    <details v-if="!stage && (showOverallDiagnostics || details.body_truncated)">
      <summary>{{ $t('apiTesting.execution.diagnostics') }}</summary>
      <p v-if="showOverallDiagnostics">{{ errorDiagnostic(details.error) }}</p>
      <!-- Incomplete responses can have headers and a bounded diagnostic preview. -->
      <template v-if="details.body_truncated">
        <template v-if="Object.keys(details.response_headers || {}).length">
          <p>{{ $t('apiTesting.execution.responseHeaders') }}</p>
          <pre>{{ JSON.stringify(details.response_headers, null, 2) }}</pre>
        </template>
        <template v-if="details.body_preview">
          <p>{{ $t('apiTesting.execution.bodyPreview') }}</p>
          <pre>{{ details.body_preview }}</pre>
        </template>
      </template>
    </details>
    <!-- 阶段页签直接呈现内容，复用同一份日志与错误展示模板。 -->
    <component :is="stage ? 'div' : ElCollapse" v-if="stages.length">
      <component
        :is="stage ? 'div' : ElCollapseItem"
        v-for="(result, index) in stages"
        :key="index"
        v-bind="stage ? {} : {
          name: result.stage || 'script',
          title: `${scriptStageLabel($t, result.stage || 'script')} · ${executionStatusLabel($t, result.status)}`
        }"
      >
        <p v-if="result.duration_ms != null">{{ $t('apiTesting.execution.duration', { duration: Number(result.duration_ms).toFixed(1) }) }}</p>
        <p v-if="result.error">
          {{ errorDiagnostic(result.error) }}
          <span v-if="result.error.line">{{ $t(result.error.column ? 'apiTesting.execution.lineColumn' : 'apiTesting.execution.line', result.error) }}</span>
        </p>
        <pre v-if="result.error?.traceback?.length">{{ result.error.traceback.map(frame => `${frame.filename} · ${frame.name} · ${frame.line}:${frame.column || '?'}`).join('\n') }}</pre>
        <pre v-if="result.logs?.length">{{ result.logs.join('\n') }}</pre>
        <pre v-if="result.journal?.length">{{ JSON.stringify(result.journal, null, 2) }}</pre>
        <p v-if="result.truncated">{{ $t('apiTesting.execution.logsTruncated') }}</p>
        <p v-if="result.partial_result_lost">{{ $t('apiTesting.execution.changesDiscarded') }}</p>
      </component>
    </component>
    <p v-else-if="stage" class="empty-tip">{{ $t('apiTesting.execution.noScriptResult') }}</p>
  </div>
</template>
<script setup>
import { computed } from 'vue'
import { ElCollapse, ElCollapseItem } from 'element-plus'
import { executionErrorSummary, executionStatusLabel, executionStatusType, scriptStageLabel } from '@/utils/scriptPresentation'

const props = defineProps({
  details: { type: Object, default: null },
  stage: { type: String, default: '' },
  showSummary: { type: Boolean, default: true }
})
const stages = computed(() => {
  const items = props.details?.stages || (props.details?.stage ? [props.details] : [])
  return props.stage ? items.filter(item => item.stage === props.stage) : items
})
const errorDiagnostic = error => [error.code, error.message].filter(Boolean).join(' · ')

// An error already shown in a stage does not need a second technical disclosure.
const showOverallDiagnostics = computed(() => {
  const error = props.details?.error
  return error?.code && !stages.value.some(stage => stage.error?.code === error.code && stage.error?.message === error.message)
})
</script>
<style scoped>.script-execution-details { padding: 12px; } pre { white-space: pre-wrap; overflow-wrap: anywhere; } .empty-tip { color: var(--el-text-color-secondary); }</style>
