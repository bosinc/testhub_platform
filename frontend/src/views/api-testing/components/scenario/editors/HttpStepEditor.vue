<template>
  <div class="http-step-editor">
    <EditableStepTitle
      :reference-id="node.reference_id"
      :name="node.name"
      :placeholder="$t('apiTesting.scenarioEditor.httpNamePlaceholder')"
      :saving="saving"
      @update:name="patch({ name: $event })"
      @save="emit('save')"
    >
      <template #tags>
        <el-tag v-if="node.source_type === 'api_request'" size="small" type="warning">
          {{ $t('apiTesting.scenarioEditor.fromApiRequest', { id: node.source_id }) }}
        </el-tag>
      </template>
    </EditableStepTitle>
    <!-- 与接口管理共用同一请求/响应组件：编辑之外还能直接调试该步骤 -->
    <RequestResponsePanel
      :model-value="request"
      :environment="environment"
      :show-base-url-tag="false"
      :response="runtimeState?.response"
      :busy="debugging"
      @update:model-value="patch({ config: { ...node.config, request: $event } })"
      @send="debugRequest"
    />
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { useI18n } from 'vue-i18n'
import RequestResponsePanel from '@/components/api-testing/RequestResponsePanel.vue'
import EditableStepTitle from './EditableStepTitle.vue'
import { createRequestDraft, serializeStepRequest } from '@/utils/requestDraft'
import { executionResponseError } from '@/utils/scriptPresentation'
import { debugScenarioStep } from '@/api/api-testing'

const props = defineProps({
  node: { type: Object, required: true },
  environment: { type: Object, default: null },
  scenarioId: { type: [Number, String], default: null },
  environmentId: { type: [Number, String], default: null },
  saving: { type: Boolean, default: false },
  runtimeState: { type: Object, default: null }
})
const emit = defineEmits(['patch', 'save', 'runtime-update'])
const { t, te } = useI18n()

const debugging = ref(false)

const request = computed(() => createRequestDraft(props.node.config?.request || {}))

function patch(fields) {
  emit('patch', fields)
}

async function debugRequest() {
  if (debugging.value || !props.scenarioId) return
  debugging.value = true
  try {
    const payload = await serializeStepRequest(request.value)
    const { data } = await debugScenarioStep(props.scenarioId, {
      request: payload, step_id: props.node.id,
      environment_id: props.environmentId || null
    })
    emit('runtime-update', {
      response: {
        ...data,
        // 某些调试响应不带请求快照，使用发送时的请求补齐响应页请求信息。
        request_data: data.request_data || payload
      },
      requestSnapshot: payload,
      sentAt: new Date().toISOString()
    })
  } catch (error) {
    if (error.response?.data?.execution_details) emit('runtime-update', { response: error.response.data, sentAt: new Date().toISOString() })
    ElMessage.error(errorMessage(error))
  } finally {
    debugging.value = false
  }
}

function errorMessage(error) {
  const data = error?.response?.data
  const summary = executionResponseError(t, data)
  if (summary) return summary
  const raw = data?.errors ? flatten(data.errors) : data?.error || data?.detail || error?.message || ''
  if (!raw) return t('apiTesting.common.failed')
  return te(raw) ? t(raw) : String(raw)
}

function flatten(value) {
  if (typeof value === 'string') return value
  if (Array.isArray(value)) return value.join('；')
  if (value && typeof value === 'object') {
    return Object.entries(value).map(([key, item]) => `${key}: ${flatten(item)}`).join('；')
  }
  return String(value)
}
</script>

<style scoped>
/* 标题保持可见，请求/响应面板占据标题之外的全部高度。 */
.http-step-editor { display: flex; flex: 1; flex-direction: column; min-height: 0; overflow: hidden; }
.http-step-editor > :deep(.step-title-row) { flex-shrink: 0; }
</style>

