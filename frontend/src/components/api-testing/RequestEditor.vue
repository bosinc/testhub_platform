<template>
  <div ref="editorElementRef" class="request-editor">
    <div class="request-line">
      <div class="request-target">
        <el-select v-if="draft.request_type !== 'WEBSOCKET'" v-model="draft.method" class="method-select" :class="draft.method.toLowerCase()">
          <el-option v-for="method in methods" :key="method" :label="method" :value="method" />
        </el-select>
        <div class="url-shell">
          <el-dropdown v-if="showBaseUrlTag && baseUrlOptions.length > 1" trigger="click" @command="selectBaseUrl">
            <el-tag class="base-url-tag base-url-select" type="info" :title="baseUrl">{{ baseUrl }}</el-tag>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item
                  v-for="option in baseUrlOptions"
                  :key="option.name"
                  :command="option.name"
                  :class="{ 'base-url-option-active': option.name === activeBaseUrlName }"
                >
                  {{ option.url }}
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
          <el-tag v-else-if="showBaseUrlTag && baseUrl" class="base-url-tag" type="info" :title="baseUrl">{{ baseUrl }}</el-tag>
          <el-input v-model="urlInput" :placeholder="$t('apiTesting.requestEditor.pathPlaceholder', { id: '{id}' })" class="url-input" />
        </div>
      </div>
      <el-button v-if="showSend && draft.request_type !== 'WEBSOCKET'" type="primary" :loading="busy" @click="emit('send')">
        {{ $t('apiTesting.interface.send') }}
      </el-button>
      <!-- 暂时隐藏 WebSocket 连接入口，保留原实现便于后续恢复。
      <el-button v-else-if="draft.request_type === 'WEBSOCKET'" :loading="wsStatus === 'connecting'" :disabled="busy" @click="emit(wsStatus === 'disconnected' ? 'wsConnect' : 'wsDisconnect')">
        {{ $t(wsStatus === 'disconnected' ? 'apiTesting.interface.connect' : wsStatus === 'connecting' ? 'apiTesting.interface.connecting' : 'apiTesting.interface.disconnect') }}
      </el-button>
      -->
      <!-- 页面级操作（如保存）紧跟在发送按钮右侧 -->
      <slot name="request-actions" />
    </div>
    <slot name="meta" />
    <el-tabs v-model="activeTab" class="request-tabs">
      <el-tab-pane label="Params" name="params">
        <template #label><CountedTabLabel label="Params" :count="tabCounts.params" /></template>
        <KeyValueEditor :show-type="true" v-model="draft.params" auto-height :placeholder-key="$t('apiTesting.interface.paramName')" :placeholder-value="$t('apiTesting.interface.paramValue')" />
        <div v-if="draft.path_params.length" class="path-parameters-panel">
          <div class="path-parameters-title">Path Params</div>
          <KeyValueEditor :show-type="true" v-model="draft.path_params" auto-height :placeholder-key="$t('apiTesting.interface.paramName')" :placeholder-value="$t('apiTesting.interface.paramValue')" />
        </div>
      </el-tab-pane>
      <el-tab-pane label="Headers" name="headers">
        <template #label><CountedTabLabel label="Headers" :count="tabCounts.headers" /></template>
        <KeyValueEditor v-model="draft.headers" auto-height :placeholder-key="$t('apiTesting.interface.headerName')" :placeholder-value="$t('apiTesting.interface.headerValue')" />
      </el-tab-pane>
      <el-tab-pane label="Body" name="body" v-if="draft.request_type !== 'WEBSOCKET'">
        <template #label><CountedTabLabel label="Body" :count="bodyCount" /></template>
        <div class="body-container">
          <el-radio-group :model-value="draft.body.type" @update:model-value="changeBodyType">
            <el-radio v-for="type in BODY_TYPES" :key="type" :value="type">{{ type }}</el-radio>
          </el-radio-group>
          <div class="body-content body-none" v-if="draft.body.type === 'none'">
            {{ $t('apiTesting.requestEditor.noBody') }}
          </div>
          <div class="body-content body-table" v-else-if="['form-data', 'x-www-form-urlencoded'].includes(draft.body.type)">
            <KeyValueEditor v-model="draft.body.data" auto-height :show-file="draft.body.type === 'form-data'" />
          </div>
          <div class="body-content" v-else-if="draft.body.type === 'binary'">
            <el-upload :auto-upload="false" :show-file-list="false" :on-change="uploadBinary"><el-button>{{ $t('apiTesting.component.keyValueEditor.selectFile') }}</el-button></el-upload>
            <span>{{ draft.body.data?.filename }}</span>
            <el-button @click="draft.body = { type: 'binary', data: null }">{{ $t('apiTesting.interface.clear') }}</el-button>
          </div>
          <div class="body-content body-text" v-else>
            <div class="raw-options">
              <el-button :icon="MagicStick" @click="emit('data-factory', { field: 'rawBody' })">{{ $t('apiTesting.interface.referDataFactory') }}</el-button>
              <el-button :icon="MagicStick" @click="emit('variable-helper', { field: 'rawBody' })">{{ $t('apiTesting.interface.variableHelper') }}</el-button>
            </div>
            <el-input ref="rawBodyInputRef" :model-value="bodyText" @update:model-value="draft.body.data = $event" type="textarea" :rows="10" :placeholder="$t('apiTesting.interface.inputRequestBody')" class="raw-body" />
          </div>
        </div>
      </el-tab-pane>
      <el-tab-pane label="Auth" name="auth">
        <el-form label-width="120px" class="auth-settings">
          <el-form-item label="Auth"><el-select v-model="draft.auth.type"><el-option v-for="type in ['none', 'basic', 'bearer', 'api_key']" :key="type" :label="type" :value="type" /></el-select></el-form-item>
          <template v-if="draft.auth.type === 'basic'">
            <el-form-item :label="$t('apiTesting.requestEditor.username')"><el-input v-model="draft.auth.username" /></el-form-item>
            <el-form-item :label="$t('apiTesting.requestEditor.password')"><el-input v-model="draft.auth.password" show-password /></el-form-item>
          </template>
          <el-form-item v-if="draft.auth.type === 'bearer'" label="Token"><el-input v-model="draft.auth.token" show-password /></el-form-item>
          <template v-if="draft.auth.type === 'api_key'">
            <el-form-item label="Key"><el-input v-model="draft.auth.key" /></el-form-item>
            <el-form-item :label="$t('apiTesting.interface.value')"><el-input v-model="draft.auth.value" show-password /></el-form-item>
            <el-form-item :label="$t('apiTesting.requestEditor.addTo')"><el-select v-model="draft.auth.addTo"><el-option label="Header" value="header" /><el-option label="Query" value="query" /></el-select></el-form-item>
          </template>
        </el-form>
      </el-tab-pane>
      <template v-if="draft.request_type !== 'WEBSOCKET'">
        <el-tab-pane v-for="script in scripts" :key="script.stage" :label="scriptStageLabel(t, script.stage)" :name="script.stage" lazy>
          <template #label><CountedTabLabel :label="scriptStageLabel(t, script.stage)" :count="tabCounts[script.stage]" /></template>
          <ScriptEditor v-model="draft.scripts[script.stage]" :language="draft.script_language" fill-height>
            <template #toolbar>
              <el-button size="small" :icon="MagicStick" @click="emit('data-factory', { field: script.stage })">{{ $t('apiTesting.interface.referDataFactory') }}</el-button>
              <el-button size="small" :icon="MagicStick" @click="emit('variable-helper', { field: script.stage })">{{ $t('apiTesting.interface.variableHelper') }}</el-button>
            </template>
          </ScriptEditor>
        </el-tab-pane>
        <el-tab-pane :label="$t('apiTesting.interface.assertions')" name="assertions">
          <template #label><CountedTabLabel :label="$t('apiTesting.interface.assertions')" :count="tabCounts.assertions" /></template>
          <AssertionEditor v-model="draft.assertions" :show-helpers="true" @data-factory="helper('data-factory', $event)" @variable-helper="helper('variable-helper', $event)" />
        </el-tab-pane>
        <el-tab-pane :label="$t('apiTesting.interface.variableExtraction')" name="extractors">
          <template #label><CountedTabLabel :label="$t('apiTesting.interface.variableExtraction')" :count="tabCounts.extractors" /></template>
          <VariableExtractorEditor v-model="draft.extractors" :results="extractionResults" />
        </el-tab-pane>
        <el-tab-pane :label="$t('apiTesting.requestEditor.settings')" name="settings">
          <div class="settings-panel">
            <el-form label-width="180px" class="settings-form">
              <el-form-item :label="$t('apiTesting.requestEditor.timeout')"><el-input-number :model-value="draft.settings.timeout ?? 30" @update:model-value="draft.settings.timeout = $event" :min="0.1" :max="300" /></el-form-item>
              <el-form-item :label="$t('apiTesting.requestEditor.redirects')"><el-switch :model-value="draft.settings.follow_redirects ?? true" @update:model-value="draft.settings.follow_redirects = $event" /></el-form-item>
              <el-form-item :label="$t('apiTesting.requestEditor.verifySsl')"><el-switch :model-value="draft.settings.verify_ssl ?? true" @update:model-value="draft.settings.verify_ssl = $event" /></el-form-item>
            </el-form>
          </div>
        </el-tab-pane>
      </template>
      <el-tab-pane v-else label="Message" name="message"><slot name="ws-message" :send="() => emit('wsSend')" /></el-tab-pane>
    </el-tabs>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessage } from 'element-plus'
import { MagicStick } from '@element-plus/icons-vue'
import ScriptEditor from './ScriptEditor.vue'
import CountedTabLabel from './CountedTabLabel.vue'
import KeyValueEditor from '@/views/api-testing/components/KeyValueEditor.vue'
import AssertionEditor from './AssertionEditor.vue'
import VariableExtractorEditor from './VariableExtractorEditor.vue'
import { BODY_TYPES, cloneDraft, createRequestDraft, effectiveBaseUrl, rewriteBaseUrlPrefix, serializeFile, splitBaseUrlPrefix } from '@/utils/requestDraft'
import { scriptStageLabel } from '@/utils/scriptPresentation'

const props = defineProps({
  modelValue: { type: Object, required: true }, environment: { type: Object, default: null },
  extractionResults: { type: Array, default: () => [] }, busy: { type: Boolean, default: false },
  allowedProtocols: { type: Array, default: () => ['HTTP', 'WEBSOCKET'] },
  wsStatus: { type: String, default: 'disconnected' },
  // Scenario steps reuse the editor without the single-request send button.
  showSend: { type: Boolean, default: true },
  // Some scenario URLs use custom variables and should not imply a selected environment URL.
  showBaseUrlTag: { type: Boolean, default: true }
})
const emit = defineEmits(['update:modelValue', 'send', 'wsConnect', 'wsDisconnect', 'wsSend', 'preview', 'data-factory', 'variable-helper', 'header-height-change'])
const { t } = useI18n()
const draft = ref(createRequestDraft(props.modelValue))
const activeTab = ref('params')
const rawBodyInputRef = ref(null)
const editorElementRef = ref(null)
// 最小分区高度只保留地址行、元信息和页签栏，不包含页签内容及其上方间距。
watch(editorElementRef, (element, _, onCleanup) => {
  if (!element) return
  const header = element.querySelector('.request-tabs > .el-tabs__header')
  if (!header) return
  const updateHeaderHeight = () => {
    if (!element.clientWidth) return
    emit('header-height-change', Math.ceil(header.getBoundingClientRect().bottom - element.getBoundingClientRect().top))
  }
  const observer = new ResizeObserver(updateHeaderHeight)
  observer.observe(header)
  observer.observe(element)
  // 地址和插槽中的元信息变高时，页签栏的位置也会变化。
  for (const child of element.children) observer.observe(child)
  updateHeaderHeight()
  onCleanup(() => observer.disconnect())
}, { flush: 'post' })
// Keep the editor list identical to the backend DTO allow-list.
const methods = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS']
const scripts = ['pre_request', 'post_request'].map(stage => ({ stage }))
// Params 同时包含 Query 和路径参数；空白占位行、停用项不计入数量。
const countEnabledRows = (rows, key = 'key') => Array.isArray(rows)
  ? rows.filter(row => row?.enabled !== false && String(row?.[key] ?? '').trim()).length
  : 0
const tabCounts = computed(() => ({
  params: countEnabledRows(draft.value.params) + countEnabledRows(draft.value.path_params),
  headers: countEnabledRows(draft.value.headers),
  assertions: draft.value.assertions.length,
  extractors: countEnabledRows(draft.value.extractors, 'name'),
  // 每个阶段只有一个脚本，填写内容后显示 1。
  pre_request: Number(Boolean(draft.value.scripts.pre_request.trim())),
  post_request: Number(Boolean(draft.value.scripts.post_request.trim()))
}))
const bodyCount = computed(() => {
  const { type, data } = draft.value.body
  if (type === 'none') return 0
  if (['form-data', 'x-www-form-urlencoded'].includes(type)) return countEnabledRows(data)
  if (type === 'binary') return Number(Boolean(data))
  if (typeof data === 'string' && !data.trim()) return 0
  // JSON 和 raw 都按完整请求体计为一项，不按字段或数组元素拆分；JSON null 也是有效正文。
  return Number(type === 'json' ? data !== undefined : data != null && data !== '')
})
let syncing = false
let unmounted = false
onBeforeUnmount(() => { unmounted = true })
watch(() => props.modelValue, value => {
  const next = createRequestDraft(value)
  if (JSON.stringify(next) === JSON.stringify(draft.value)) return
  syncing = true
  draft.value = next
  syncing = false
}, { deep: true, flush: 'sync' })
// Children only receive this detached draft; even legacy nested v-model never mutates props.
watch(draft, value => {
  if (!syncing) emit('update:modelValue', cloneDraft(value))
}, { deep: true, flush: 'sync' })
watch(() => draft.value.url, url => {
  if (syncing) return
  const names = [...new Set(Array.from(String(url).matchAll(/(?<!\{)\{([^{}]+)\}(?!\})/g), match => match[1]))]
  const missing = names.filter(key => !draft.value.path_params.some(row => row.key === key))
  if (missing.length) draft.value.path_params = [...draft.value.path_params, ...missing.map(key => ({ key, value: '', enabled: true, type: 'text', description: '' }))]
}, { flush: 'sync', immediate: true })
// The environment base URL is shown inside the path input, matching the
// reference layout; the backend still owns the final address. A path prefix
// selects one of the environment's named base URLs, so the tag shows the
// address the request will actually use.
const baseUrlOptions = computed(() => {
  const options = []
  const base = props.environment?.base_url
  if (base) options.push({ name: 'base_url', url: base })
  for (const entry of props.environment?.extra_base_urls || []) {
    if (entry?.name && entry?.url) options.push({ name: entry.name, url: entry.url })
  }
  return options
})
const prefixInfo = computed(() => splitBaseUrlPrefix(draft.value.url))
const activeBaseUrlName = computed(() => baseUrlOptions.value.some(option => option.name === prefixInfo.value.name) ? prefixInfo.value.name : 'base_url')
const baseUrl = computed(() => {
  const resolved = effectiveBaseUrl(draft.value, props.environment)
  if (!resolved) return ''
  const trimmed = String(resolved).replace(/\/+$/, '')
  return draft.value.request_type === 'WEBSOCKET' ? trimmed.replace(/^http/, 'ws') : trimmed
})
// A visible address tag represents the configured prefix. Keep that prefix in
// the DTO for save/send while displaying and editing only its remaining path.
const hasTaggedPrefix = computed(() => props.showBaseUrlTag && Boolean(baseUrl.value) &&
  baseUrlOptions.value.some(option => option.name === prefixInfo.value.name))
const urlInput = computed({
  get: () => hasTaggedPrefix.value ? prefixInfo.value.rest : draft.value.url,
  set(value) {
    const inputPrefix = splitBaseUrlPrefix(value)
    const hasExplicitPrefix = inputPrefix.name === 'base_url' ||
      baseUrlOptions.value.some(option => option.name === inputPrefix.name)
    // Pasting an explicit prefix switches the selected address. Path edits
    // retain its original spelling, including legacy env/vars namespaces.
    const prefix = hasTaggedPrefix.value && !hasExplicitPrefix
      ? draft.value.url.slice(0, draft.value.url.length - prefixInfo.value.rest.length)
      : ''
    draft.value.url = `${prefix}${value}`
  }
})
// Picking a base URL rewrites the prefix in the shorthand the editor generates;
// picking the default drops any existing prefix, whatever spelling it used.
function selectBaseUrl(name) {
  draft.value.url = rewriteBaseUrlPrefix(draft.value.url, name, props.environment)
}
const bodyText = computed(() => typeof draft.value.body.data === 'string' ? draft.value.body.data : JSON.stringify(draft.value.body.data, null, 2))
function changeBodyType(type) {
  if (type === 'none') {
    // The `none` body must not carry a data key.
    draft.value.body = { type: 'none' }
    return
  }
  draft.value.body = { type, data: ['form-data', 'x-www-form-urlencoded'].includes(type) ? [] : type === 'binary' ? null : '' }
}
function helper(event, { field, index }) { emit(event, { field, index, target: 'assertion' }) }
async function uploadBinary(upload) {
  const current = draft.value
  const body = current.body
  try {
    const value = await serializeFile(upload.raw)
    if (!unmounted && draft.value === current && current.body === body) body.data = value
  } catch {
    ElMessage.error(t('apiTesting.requestEditor.fileReadFailed'))
  }
}
function insertText(field, text) {
  if (field === 'pre_request' || field === 'post_request') {
    draft.value.scripts[field] = `${draft.value.scripts[field] || ''}${text}`
    return
  }
  if (field !== 'rawBody') { draft.value[field] = `${draft.value[field] || ''}${text}`; return }
  const textarea = rawBodyInputRef.value?.textarea || rawBodyInputRef.value?.$el?.querySelector('textarea')
  const value = bodyText.value || ''
  const start = textarea?.selectionStart ?? value.length
  const end = textarea?.selectionEnd ?? value.length
  draft.value.body.data = value.slice(0, start) + text + value.slice(end)
  nextTick(() => { textarea?.setSelectionRange(start + text.length, start + text.length); textarea?.focus() })
}
defineExpose({ insertText })
</script>

<style scoped>
.request-editor { display: flex; flex-direction: column; min-width: 0; min-height: 0; overflow: hidden; }
.request-line, .request-target, .raw-options { display: flex; align-items: center; gap: 8px; }
.request-line { flex-shrink: 0; flex-wrap: wrap; margin-bottom: 10px; }
.request-target { flex: 1; min-width: 240px; gap: 0; }
.method-select { width: 110px; flex: 0 0 110px; }
.url-shell {
  display: flex; align-items: center; flex: 1; min-width: 0;
  border: 1px solid var(--el-border-color); border-radius: 0 6px 6px 0;
  background: var(--el-fill-color-blank); overflow: visible;
}
.url-shell:focus-within { border-color: var(--el-color-primary); }
.base-url-tag { flex: 0 0 auto; margin: 0 8px; }
.base-url-tag :deep(.el-tag__content) { white-space: nowrap; }
.base-url-select { cursor: pointer; }
.base-url-option-active { font-weight: 600; color: var(--el-color-primary); }
.url-shell :deep(.el-input__wrapper) { box-shadow: none !important; background: transparent; }
.method-select.get { --method-color: #61affe; }
.method-select.post { --method-color: #49cc90; }
.method-select.put { --method-color: #fca130; }
.method-select.delete { --method-color: #f93e3e; }
.method-select.patch { --method-color: #50e3c2; }
.method-select.head { --method-color: #9013fe; }
.method-select.options { --method-color: #0ebeff; }
.method-select.connect { --method-color: #7f8c8d; }
.method-select.trace { --method-color: #e67e22; }
.method-select :deep(.el-select__selected-item), .method-select :deep(.el-input__inner) { color: var(--method-color); }
.request-target .method-select :deep(.el-input__wrapper) { border-radius: 6px 0 0 6px; }
.request-tabs :deep(.el-tabs__item) { height: 36px; font-size: 13px; }
/* 页签占满请求分区，表单在页签内滚动，正文和脚本编辑器随分区高度伸缩。 */
.request-tabs { display: flex; flex: 1; flex-direction: column; min-height: 0; }
.request-tabs > :deep(.el-tabs__header) { flex-shrink: 0; }
.request-tabs > :deep(.el-tabs__content) { flex: 1; min-height: 0; overflow: hidden; }
.request-tabs > :deep(.el-tabs__content > .el-tab-pane) { height: 100%; overflow: auto; }
.body-container { display: flex; flex-direction: column; height: 100%; min-height: 0; }
.body-container > .el-radio-group, .raw-options { flex-shrink: 0; }
/* 表单 Body 按行数自然增高，避免 flex 拉伸短表单或压缩长表单。 */
.body-table { flex: 0 0 auto; }
.body-text { display: flex; flex: 1; flex-direction: column; min-height: 100px; }
.raw-body { display: flex; flex: 1; min-height: 0; }
.raw-body :deep(.el-textarea__inner) { height: 100%; min-height: 0 !important; resize: none; }
/* 仅收紧请求页签栏，避免影响页签内容中的弹窗等嵌套组件。 */
.request-tabs > :deep(.el-tabs__header .el-tabs__item) { padding: 0 10px; }
@media (max-width: 768px) { .request-target { min-width: 0; width: 100%; flex-basis: 100%; } .raw-options { flex-wrap: wrap; } }
.url-input { flex: 1; min-width: 0; }
.path-parameters-panel { margin-top: 16px; border-top: 1px solid #ebeef5; padding-top: 12px; }
.path-parameters-title { margin-bottom: 8px; font-weight: 600; }
.body-content { margin-top: 12px; }
.body-none { color: #909399; font-size: 13px; padding: 12px 0; }
.raw-options { margin-bottom: 12px; }
.auth-settings { max-width: 640px; padding-top: 12px; }
/* Settings 与 Params 一样使用紧凑的边框面板：8px 内边距与行间距。 */
.settings-panel { padding: 8px; background: white; border: 1px solid #e4e7ed; border-radius: 4px; }
.settings-form { max-width: 560px; }
.settings-form :deep(.el-form-item) { margin-bottom: 8px; }
.settings-form :deep(.el-form-item:last-child) { margin-bottom: 0; }
</style>
