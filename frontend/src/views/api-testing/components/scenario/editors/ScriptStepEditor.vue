<template>
  <div class="script-step-editor">
    <EditableStepTitle
      :reference-id="node.reference_id"
      :name="node.name"
      :placeholder="$t('apiTesting.script.name')"
      :saving="saving"
      @update:name="emit('patch', { name: $event })"
      @save="emit('save')"
    />
    <ScriptEditor ref="scriptEditor" :model-value="node.config.code" :language="scriptLanguage" @update:model-value="changeCode">
      <template #toolbar>
        <el-button size="small" :icon="MagicStick" @click="dataFactoryVisible = true">
          {{ $t('apiTesting.interface.referDataFactory') }}
        </el-button>
        <el-button size="small" :icon="MagicStick" @click="variableHelperVisible = true">
          {{ $t('apiTesting.interface.variableHelper') }}
        </el-button>
        <el-button size="small" type="primary" plain :icon="VideoPlay" :loading="busy" :disabled="!scenarioId" @click="debug">
          {{ $t('apiTesting.script.debug') }}
        </el-button>
      </template>
    </ScriptEditor>
    <ScriptExecutionDetails v-if="result" :details="result" :script="result.executed_script" stage="script" />
    <el-alert v-else-if="debugError" class="debug-error" :title="debugError" type="error" :closable="false" />
    <DataFactorySelector v-if="dataFactoryVisible" v-model="dataFactoryVisible" @select="insertFactoryData" />
    <VariableFunctionPicker v-if="variableHelperVisible" v-model="variableHelperVisible" @insert="insertText" />
  </div>
</template>
<script setup>
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { useI18n } from 'vue-i18n'
import { MagicStick, VideoPlay } from '@element-plus/icons-vue'
import { debugScenarioStep } from '@/api/api-testing'
import EditableStepTitle from './EditableStepTitle.vue'
import ScriptEditor from '@/components/api-testing/ScriptEditor.vue'
import ScriptExecutionDetails from '@/components/api-testing/ScriptExecutionDetails.vue'
import DataFactorySelector from '@/components/DataFactorySelector.vue'
import VariableFunctionPicker from '@/components/api-testing/VariableFunctionPicker.vue'
import { DEFAULT_SCRIPT_LANGUAGE } from '@/utils/scriptLanguages'
import { executionResponseError } from '@/utils/scriptPresentation'
const props = defineProps({
  node: { type: Object, required: true },
  scenarioId: [Number, String],
  environmentId: [Number, String],
  saving: { type: Boolean, default: false }
})
const emit = defineEmits(['patch', 'save'])
const { t } = useI18n()
const scriptLanguage = computed(() => {
  const { code, language } = props.node.config
  return (code?.trim() && language) || DEFAULT_SCRIPT_LANGUAGE
})
const busy = ref(false), result = ref(null), debugError = ref('')
const scriptEditor = ref(null)
const dataFactoryVisible = ref(false)
const variableHelperVisible = ref(false)
function insertText(text) {
  scriptEditor.value?.insertText(text)
}
function insertFactoryData(record) {
  if (!record || record.output_data === undefined) return
  let value = record.output_data
  // 兼容数据工厂各工具的结果字段，保留 0、false 和空字符串。
  if (value && typeof value === 'object' && !Array.isArray(value)) {
    const field = ['result', 'output_data', 'value', 'data', 'output', 'content'].find(key => Object.hasOwn(value, key))
    if (field) value = value[field]
  }
  const text = typeof value === 'string' ? value : JSON.stringify(value)
  // 数据以转义后的字符串写入 Python 源码，避免内容被当作脚本执行。
  insertText(`\n# Data factory output\nfactory_output = ${JSON.stringify(text)}\n`)
  dataFactoryVisible.value = false
}
function changeCode(code) {
  // Clearing legacy code lets the next script start in Python.
  const language = code.trim() ? scriptLanguage.value : DEFAULT_SCRIPT_LANGUAGE
  emit('patch', { config: { ...props.node.config, code, language } })
}
async function debug() {
  if (busy.value || !props.scenarioId) return
  if (!props.environmentId) {
    ElMessage.warning(t('apiTesting.scenarioEditor.selectEnvironment'))
    return
  }
  busy.value = true
  result.value = null
  debugError.value = ''
  try {
    // 直接调试当前草稿，沿用步骤已有的输入映射与所选环境。
    const { data } = await debugScenarioStep(props.scenarioId, {
      type: 'script', config: { ...props.node.config }, environment_id: props.environmentId })
    result.value = data.execution_details
  } catch (error) {
    const data = error.response?.data
    result.value = data?.execution_details || null
    // 源码语法和配置校验发生在执行前，直接显示后端返回的字段错误。
    const fieldError = Object.values(data?.errors || {}).flat().join('；')
    debugError.value = executionResponseError(t, data) || fieldError || data?.detail || t('apiTesting.script.debugFailed')
  } finally { busy.value = false }
}
</script>
<style scoped>
.script-step-editor { min-width: 0; }
.debug-error { margin-top: 12px; }
</style>
