<template>
  <div class="curl-import-panel">
    <el-input
      v-model="command"
      type="textarea"
      :rows="rows"
      spellcheck="false"
      :placeholder="placeholder"
    />
    <div v-if="preview" class="curl-preview">
      <p>{{ $t('apiTesting.requestEditor.hostSuggestion') }} <code>{{ preview.model.baseURL || '' }}</code></p>
      <p>{{ $t('apiTesting.requestEditor.importPath') }} <code>{{ preview.draft.url }}</code></p>
      <template v-if="showDetails">
        <p>{{ $t('apiTesting.requestEditor.curlPreviewHint') }}</p>
        <pre>{{ JSON.stringify(preview.draft, null, 2) }}</pre>
      </template>
    </div>
  </div>
</template>

<script setup>
import { onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessage } from 'element-plus'
import { RequestModelParser } from '@/utils/requestModel'
import { curlModelToDraft } from '@/utils/requestDraft'

const props = defineProps({
  modelValue: { type: String, default: '' },
  placeholder: { type: String, default: '' },
  rows: { type: Number, default: 12 },
  // 是否展示完整 DTO 预览（接口管理使用，场景步骤只展示必要信息）
  showDetails: { type: Boolean, default: false }
})
const emit = defineEmits(['update:modelValue', 'parsed', 'error'])
const { t } = useI18n()

const command = ref(props.modelValue)
const preview = ref(null)
const parsing = ref(false)
let parseVersion = 0

function clearPreview() {
  if (preview.value) {
    preview.value = null
    emit('parsed', null)
  }
}

watch(() => props.modelValue, value => {
  if (value !== command.value) command.value = value
})
watch(command, value => {
  parseVersion += 1
  clearPreview()
  emit('update:modelValue', value)
})
onBeforeUnmount(() => { parseVersion += 1 })

async function parse() {
  if (parsing.value) return null
  if (!command.value.trim()) {
    ElMessage.warning(t('apiTesting.interface.curlRequired'))
    return null
  }
  // 首次解析会加载 WASM，忽略输入更新或弹窗关闭后返回的解析结果。
  const version = ++parseVersion
  clearPreview()
  parsing.value = true
  try {
    const model = await RequestModelParser.parseCurl(command.value)
    if (version !== parseVersion) return null
    preview.value = { model, draft: curlModelToDraft(model) }
    emit('parsed', preview.value)
    return preview.value
  } catch (error) {
    if (version !== parseVersion) return null
    emit('error', error)
    ElMessage.error(t('apiTesting.interface.curlParseFailed'))
    return null
  } finally {
    parsing.value = false
  }
}

function reset() {
  command.value = ''
  clearPreview()
}

defineExpose({ parse, reset, preview, parsing })
</script>

<style scoped>
.curl-preview { margin-top: 12px; font-size: 12px; color: #606266; }
.curl-preview code { color: var(--el-color-primary); }
.curl-preview pre { max-height: 280px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; }
</style>
