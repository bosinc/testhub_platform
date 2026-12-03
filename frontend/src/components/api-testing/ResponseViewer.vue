<template>
  <div
    v-if="response"
    ref="responseSectionRef"
    class="response-section"
    :class="{ 'is-fill-height': fillHeight, 'is-result-right': resultPlacement === 'right', 'is-header-only': fillHeight && headerOnly }"
  >
    <ResponseResultSummary
      v-if="assertionResults.length || responseDiagnostics"
      class="response-result-summary"
      :assertions="assertionResults"
      :diagnostics="responseDiagnostics"
    />
    <div class="response-main">
      <div class="response-meta">
        <el-tag size="small" :type="httpStatusType">{{ statusCode ?? $t('apiTesting.history.noResponse') }}</el-tag>
        <span v-if="responseTime != null" :title="$t('apiTesting.history.responseTime')">{{ Number(responseTime).toFixed(1) }} ms</span>
      </div>
      <el-tabs v-model="resultActiveTab" class="result-tabs">
        <el-tab-pane :label="$t('apiTesting.interface.response')" name="response">
          <el-tabs v-model="responseActiveTab" class="nested-tabs">
            <el-tab-pane label="Body" name="body">
              <div class="response-body">
                <div class="response-actions"><el-button-group>
                  <el-button @click="formatResponse">{{ $t('apiTesting.interface.format') }}</el-button>
                  <el-button @click="copyResponse">{{ $t('apiTesting.interface.copy') }}</el-button>
                  <el-button @click="showJsonPathExtractor = !showJsonPathExtractor">{{ $t('apiTesting.interface.jsonPathExtract') }}</el-button>
                </el-button-group></div>
                <div v-if="showJsonPathExtractor" class="jsonpath-extractor">
                  <el-input v-model="jsonPathExpression" :placeholder="$t('apiTesting.interface.jsonPathExample')" @input="evaluateJsonPath"><template #append><el-button @click="copyJsonPathResult">{{ $t('apiTesting.interface.copyResult') }}</el-button></template></el-input>
                  <div v-if="jsonPathResult !== null" class="jsonpath-result"><strong>{{ $t('apiTesting.interface.extractResult') }}</strong><pre>{{ jsonPathResult }}</pre></div>
                </div>
                <div ref="responseEditorHost" class="response-content"></div>
              </div>
            </el-tab-pane>
            <el-tab-pane label="Headers" name="headers">
              <template #label><CountedTabLabel label="Headers" :count="responseHeaders.length" /></template>
              <div class="response-headers"><div v-for="(header, index) in responseHeaders" :key="index" class="header-row"><strong>{{ header.key }}:</strong> {{ header.value }}</div></div>
            </el-tab-pane>
            <el-tab-pane v-if="response.extraction_results?.length" :label="$t('apiTesting.interface.extractionResults')" name="extractors">
              <template #label><CountedTabLabel :label="$t('apiTesting.interface.extractionResults')" :count="response.extraction_results.length" /></template>
              <div v-for="(result, index) in response.extraction_results" :key="index" class="header-row">{{ result.name }} <el-tag :type="result.success ? 'success' : 'danger'">{{ result.success ? formatValue(result.value) : result.error }}</el-tag></div>
            </el-tab-pane>
            <el-tab-pane :label="$t('apiTesting.script.stages.post_request')" name="post_request" class="script-result-pane">
              <template #label><CountedTabLabel :label="$t('apiTesting.script.stages.post_request')" :count="scriptResultCounts.post_request" /></template>
              <ScriptExecutionDetails :details="executionDetails" stage="post_request" />
            </el-tab-pane>
          </el-tabs>
        </el-tab-pane>
        <el-tab-pane :label="$t('apiTesting.interface.requestInfo')" name="request">
          <div class="header-row request-line">
            <span class="method-tag" :class="(response.request_data?.method || 'GET').toLowerCase()">
              {{ response.request_data?.method || 'GET' }}
            </span>
            <span class="request-url">{{ response.request_data?.url }}</span>
          </div>
          <el-tabs v-model="requestActiveTab" class="nested-tabs">
            <el-tab-pane label="Body" name="body"><pre v-if="hasRequestBodyData" class="request-content">{{ formattedRequestBody }}</pre><div v-else class="empty-tip">{{ $t('apiTesting.interface.noRequestBody') }}</div></el-tab-pane>
            <el-tab-pane v-if="requestParams.length" label="Params" name="params">
              <template #label><CountedTabLabel label="Params" :count="requestParams.length" /></template>
              <div v-for="(param, index) in requestParams" :key="index" class="header-row"><strong>{{ param.key }}:</strong> {{ param.value }}</div>
            </el-tab-pane>
            <el-tab-pane label="Headers" name="headers">
              <template #label><CountedTabLabel label="Headers" :count="requestHeaders.length" /></template>
              <div v-if="requestHeaders.length" class="response-headers"><div v-for="(header, index) in requestHeaders" :key="index" class="header-row"><strong>{{ header.key }}:</strong> {{ header.value }}</div></div><div v-else class="empty-tip">{{ $t('apiTesting.interface.noRequestHeaders') }}</div>
            </el-tab-pane>
            <el-tab-pane :label="$t('apiTesting.script.stages.pre_request')" name="pre_request" class="script-result-pane">
              <template #label><CountedTabLabel :label="$t('apiTesting.script.stages.pre_request')" :count="scriptResultCounts.pre_request" /></template>
              <ScriptExecutionDetails :details="executionDetails" stage="pre_request" />
            </el-tab-pane>
          </el-tabs>
        </el-tab-pane>
      </el-tabs>
    </div>
  </div>
</template>

<script setup>
import ScriptExecutionDetails from './ScriptExecutionDetails.vue'
import ResponseResultSummary from './ResponseResultSummary.vue'
import CountedTabLabel from './CountedTabLabel.vue'
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessage } from 'element-plus'
import * as monaco from 'monaco-editor/esm/vs/editor/editor.api'
// 按需引入 Monaco 的基础样式、图标字体和折叠贡献模块，确保折叠按钮正常显示。
import 'monaco-editor/esm/vs/editor/browser/widget/codeEditor/editor.css'
import 'monaco-editor/esm/vs/base/browser/ui/codicons/codiconStyles'
import 'monaco-editor/esm/vs/editor/contrib/folding/browser/folding'
import 'monaco-editor/esm/vs/language/json/monaco.contribution'
import 'monaco-editor/esm/vs/editor/contrib/contextmenu/browser/contextmenu'
import 'monaco-editor/esm/vs/editor/contrib/clipboard/browser/clipboard'

const props = defineProps({
  response: { type: Object, default: null },
  // 接口管理和请求历史使用右侧结果栏；步骤调试和详情抽屉沿用顶部布局。
  resultPlacement: { type: String, default: 'top', validator: value => ['top', 'right'].includes(value) },
  // 详情抽屉和请求/响应分栏需要让编辑器占满分配到的剩余高度。
  fillHeight: { type: Boolean, default: false }
})
const emit = defineEmits(['header-height-change'])
const responseSectionRef = ref(null)
const headerOnly = ref(false)
// 响应区可收至主页签栏；顶部断言摘要在此状态下让出空间，避免遮住页签。
watch(responseSectionRef, (element, _, onCleanup) => {
  if (!element) return
  const header = element.querySelector('.result-tabs > .el-tabs__header')
  if (!header) return
  const updateHeaderHeight = () => {
    if (!element.clientWidth) return
    const height = Math.ceil(header.getBoundingClientRect().height)
    headerOnly.value = element.clientHeight <= height + 1
    emit('header-height-change', height)
  }
  const observer = new ResizeObserver(updateHeaderHeight)
  observer.observe(element)
  observer.observe(header)
  updateHeaderHeight()
  onCleanup(() => observer.disconnect())
}, { flush: 'post' })
const { t } = useI18n()
const resultActiveTab = ref('response')
const responseActiveTab = ref('body')
const requestActiveTab = ref('body')
// 页面调试和历史使用顶层字段，场景步骤的响应指标存放在 response_data 中。
const executionDetails = computed(() => props.response?.execution_details || {})
// 兼容历史记录的数组格式和当前快照的对象格式，保留同名参数/请求头。
function keyValueRows(value) {
  if (Array.isArray(value)) return value
  return value && typeof value === 'object' ? Object.entries(value).map(([key, value]) => ({ key, value })) : []
}
const requestHeaders = computed(() => keyValueRows(props.response?.request_data?.headers))
const responseHeaders = computed(() => keyValueRows(props.response?.response_data?.headers))
const requestParams = computed(() => keyValueRows(props.response?.request_data?.query ?? props.response?.request_data?.params))
// 响应侧统计实际执行的脚本阶段，未配置而跳过的阶段不显示数量。
const scriptResultCounts = computed(() => Object.fromEntries(['pre_request', 'post_request'].map(stage => [
  stage, (executionDetails.value.stages || []).filter(item => item.stage === stage && item.status !== 'SKIPPED').length
])))
const assertionResults = computed(() => props.response?.assertions_results || [])
const statusCode = computed(() => props.response?.status_code ?? props.response?.response_data?.status_code ?? executionDetails.value.status_code)
const responseTime = computed(() => props.response?.response_time ?? props.response?.response_data?.response_time)
const httpStatusType = computed(() => {
  if (statusCode.value == null) return 'info'
  if (statusCode.value < 300) return 'success'
  return statusCode.value < 400 ? 'warning' : 'danger'
})
// 断言和提取失败已有明细，诊断容器只保留未被这些明细覆盖的错误。
const responseDiagnostics = computed(() => {
  const details = executionDetails.value
  let error = details.error || (props.response?.error_message ? { message: props.response.error_message } : null)
  const failedAssertions = assertionResults.value.filter(item => !item.passed)
  const hasExtractionFailure = props.response?.extraction_results?.some(item => !item.success)
  if (error?.code === 'ASSERTION_OR_EXTRACTION_FAILED' && (failedAssertions.length || hasExtractionFailure)) {
    // 两类结果分别在断言列表和提取页签展示，避免报告详情再生成一份失败提示。
    error = null
  } else if (failedAssertions.length) {
    if (error?.code === 'SCRIPT_ASSERTION_FAILED' && failedAssertions.some(item => item.source === 'script')) {
      error = null
    } else if (!error?.code && /^断言未通过[:：]/.test(error?.message || '')) {
      // 兼容只有 error_message 的历史执行记录。
      error = null
    }
  }
  if (!error && !details.deadline_exceeded && !details.body_truncated) return null
  return { ...details, error, stages: [] }
})
const responseEditorHost = ref(null)
const showJsonPathExtractor = ref(false)
const jsonPathExpression = ref('')
const jsonPathResult = ref(null)
const formattedBody = ref(null)
let responseEditor = null
let unmounted = false

function unwrapRequestBody(body) {
  if (!body || typeof body !== 'object' || Array.isArray(body)) return body
  // 历史调试接口使用 mode/raw，场景执行接口使用 type/data；详情面板统一展示实际内容。
  const requestTypes = new Set(['none', 'json', 'raw', 'x-www-form-urlencoded', 'form-data', 'binary'])
  if (body.type === 'none') return null
  if (requestTypes.has(body.type) && Object.hasOwn(body, 'data')) return body.data
  if (body.mode === 'raw') return body.raw ?? body.data
  if (body.mode === 'json') return body.json ?? body.raw ?? body.data
  if (body.mode === 'formdata') return body.formdata ?? body.data
  if (body.mode === 'urlencoded') return body.urlencoded ?? body.data
  return body
}

const formatValue = value => typeof value === 'string' ? value : JSON.stringify(value, null, 2)

function formatRequestBody(body) {
  if (typeof body !== 'string') return formatValue(body) ?? ''
  const text = body.trim()
  if (!text) return body
  try { return JSON.stringify(JSON.parse(text), null, 2) } catch { return body }
}

function formatResponseBody(body) {
  if (body == null) return ''
  if (typeof body !== 'string') return formatValue(body) ?? ''
  const text = body.trim()
  if (!text) return body
  try { return JSON.stringify(JSON.parse(text), null, 2) } catch { return body }
}

const responseBody = computed(() => {
  const data = props.response?.response_data
  if (!data) return ''
  if (formattedBody.value !== null) return formattedBody.value
  if (Object.hasOwn(data, 'json') && data.json != null) return formatResponseBody(data.json)
  return formatResponseBody(data.body)
})
const hasRequestBodyData = computed(() => {
  const body = unwrapRequestBody(props.response?.request_data?.body)
  return body != null && body !== '' && (typeof body !== 'object' || Object.keys(body).length > 0)
})
const formattedRequestBody = computed(() => formatRequestBody(
  unwrapRequestBody(props.response?.request_data?.body)
))

const appendJsonPathKey = (parent, key) => /^[A-Za-z_$][\w$]*$/.test(key) ? `${parent}.${key}` : `${parent}[${JSON.stringify(key)}]`
// Monaco line actions use the pretty-printed JSON tree, including quoted property names.
function buildJsonPathByLine(content) {
  const linePaths = new Map()
  try { JSON.parse(content) } catch { return linePaths }
  const stack = []
  content.split('\n').forEach((line, index) => {
    const text = line.trim()
    if (!text) return
    if (/^[}\]]/.test(text)) { linePaths.set(index + 1, stack.at(-1)?.path || '$'); stack.pop(); return }
    const match = text.match(/^"((?:\\.|[^"\\])*)"\s*:\s?(.*)$/)
    const parent = stack.at(-1)
    let path = '$'
    let value = text
    if (match) { path = appendJsonPathKey(parent?.path || '$', JSON.parse(`"${match[1]}"`)); value = match[2] }
    else if (parent?.type === 'array') { path = `${parent.path}[${parent.index++}]` }
    linePaths.set(index + 1, path)
    if (/^[{\[]/.test(value)) stack.push({ type: value.startsWith('[') ? 'array' : 'object', path, index: 0 })
  })
  return linePaths
}
function jsonPathValue(json, expression) {
  if (!expression.startsWith('$')) throw new Error('JSONPath')
  let value = json
  let remaining = expression.slice(1)
  while (remaining) {
    const match = remaining.match(/^(?:\.([A-Za-z_$][\w$]*)|\[(\d+)\]|\[("(?:\\.|[^"\\])*")\])/)
    if (!match) throw new Error('JSONPath')
    const key = match[1] ?? (match[2] === undefined ? JSON.parse(match[3]) : Number(match[2]))
    if (value == null || !Object.hasOwn(Object(value), key)) throw new Error('JSONPath')
    value = value[key]
    remaining = remaining.slice(match[0].length)
  }
  return value
}
const responseJsonPathForLine = line => buildJsonPathByLine(responseEditor?.getValue() ?? responseBody.value).get(line) || ''
function responseValueForLine(line) {
  try { return formatValue(jsonPathValue(JSON.parse(responseBody.value), responseJsonPathForLine(line))) ?? null } catch { return null }
}
async function copyTextToClipboard(text, successMessage = t('apiTesting.interface.clipboardCopied')) {
  try {
    if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(text)
    else {
      const textarea = document.createElement('textarea')
      textarea.value = text
      textarea.style.position = 'fixed'
      textarea.style.opacity = '0'
      document.body.appendChild(textarea)
      try { textarea.select(); if (!document.execCommand('copy')) throw new Error('copy') } finally { textarea.remove() }
    }
    ElMessage.success(successMessage)
  } catch { ElMessage.error(t('apiTesting.interface.copyFailed')) }
}
function createResponseEditor() {
  if (!responseEditorHost.value || responseEditor || unmounted) return
  responseEditor = monaco.editor.create(responseEditorHost.value, {
    value: responseBody.value, language: 'json', theme: 'vs', readOnly: true, automaticLayout: true,
    minimap: { enabled: false }, folding: true, showFoldingControls: 'mouseover', lineNumbers: 'on', scrollBeyondLastLine: false,
    wordWrap: 'on', wrappingStrategy: 'advanced', scrollbar: { horizontal: 'hidden', horizontalScrollbarSize: 0 },
    // 关闭括号对颜色化，使 JSON 的括号保持原始灰黑色显示。
    bracketPairColorization: { enabled: false },
    contextmenu: true, fontSize: 13, lineHeight: 20, padding: { top: 12, bottom: 12 }
  })
  responseEditor.addAction({ id: 'copy-response-value', label: t('apiTesting.interface.copyValue'), contextMenuGroupId: 'navigation', contextMenuOrder: -2,
    run: async editor => {
      const selection = editor.getSelection()
      const value = selection && !selection.isEmpty() ? editor.getModel()?.getValueInRange(selection) : responseValueForLine(editor.getPosition()?.lineNumber || 1)
      if (value == null) { ElMessage.warning(t('apiTesting.interface.valueUnavailable')); return }
      await copyTextToClipboard(value, t('apiTesting.interface.valueCopied'))
    } })
  responseEditor.addAction({ id: 'copy-response-json-path', label: t('apiTesting.interface.copyJsonPath'), contextMenuGroupId: 'navigation', contextMenuOrder: -1,
    run: async editor => {
      const path = responseJsonPathForLine(editor.getPosition()?.lineNumber || 1)
      if (!path) { ElMessage.warning(t('apiTesting.interface.jsonPathUnavailable')); return }
      await copyTextToClipboard(path, t('apiTesting.interface.jsonPathCopied'))
    } })
}
function disposeResponseEditor() { responseEditor?.getModel()?.dispose(); responseEditor?.dispose(); responseEditor = null }
watch(() => props.response, () => {
  formattedBody.value = null
  jsonPathResult.value = null
  jsonPathExpression.value = ''
  showJsonPathExtractor.value = false
}, { flush: 'sync' })
watch([responseBody, responseEditorHost], async () => {
  await nextTick()
  if (unmounted) return
  if (!props.response || !responseEditorHost.value) { disposeResponseEditor(); return }
  createResponseEditor()
  if (responseEditor.getValue() !== responseBody.value) responseEditor.setValue(responseBody.value)
}, { immediate: true })
function formatResponse() {
  try { formattedBody.value = JSON.stringify(JSON.parse(responseBody.value), null, 2); ElMessage.success(t('apiTesting.interface.formatSucceeded')) }
  catch { ElMessage.error(t('apiTesting.interface.formatFailed')) }
}
const copyResponse = () => copyTextToClipboard(responseEditor?.getValue() ?? responseBody.value)
function evaluateJsonPath() {
  if (!jsonPathExpression.value) { jsonPathResult.value = null; return }
  try { jsonPathResult.value = JSON.stringify(jsonPathValue(JSON.parse(responseBody.value), jsonPathExpression.value), null, 2) }
  catch { jsonPathResult.value = t('apiTesting.interface.jsonPathError') }
}
const copyJsonPathResult = () => { if (jsonPathResult.value !== null) return copyTextToClipboard(jsonPathResult.value) }
onBeforeUnmount(() => { unmounted = true; disposeResponseEditor() })
</script>

<style scoped>
.response-section { display: flex; flex-direction: column; min-width: 0; gap: 12px; }
.response-main { position: relative; flex: 1 1 auto; min-width: 0; }
.response-result-summary { flex: 0 0 auto; box-sizing: border-box; }
/* 右侧结果栏独立于页签，无断言和诊断时由正文自动占满宽度。 */
.response-section.is-result-right { flex-direction: row; align-items: flex-start; gap: 20px; }
.is-result-right > .response-result-summary { order: 1; flex-basis: clamp(220px, 28%, 360px); max-width: 40%; max-height: 540px; overflow: auto; }
.response-meta { position: absolute; top: 0; right: 0; z-index: 1; height: 32px; display: flex; align-items: center; gap: 10px; color: var(--el-text-color-secondary); font-size: 12px; white-space: nowrap; }
.response-section.is-fill-height { flex: 1 1 auto; min-height: 0; }
.response-section.is-fill-height > .response-main { display: flex; flex-direction: column; min-height: 0; }
/* 长断言和诊断在容器内滚动，为固定高度抽屉中的响应编辑器保留空间。 */
.response-section.is-fill-height > .response-result-summary { max-height: 40%; overflow: auto; }
/* 右侧结果栏与响应正文等高，各自在分配到的区域内滚动。 */
.response-section.is-fill-height.is-result-right { align-items: stretch; }
.response-section.is-fill-height.is-result-right > .response-result-summary { max-height: 100%; }
/* 收至最小时保留“响应信息 / 请求信息”栏，重新展开后恢复内容与顶部摘要。 */
.response-section.is-header-only:not(.is-result-right) > .response-result-summary { display: none; }
.response-section.is-header-only :deep(.result-tabs > .el-tabs__header) { margin-bottom: 0; }
.response-section.is-header-only :deep(.result-tabs > .el-tabs__content) { display: none; }
/* 两层 tab 与标题之间保持紧凑，避免大块空白 */
.result-tabs :deep(.el-tabs__header) { margin: 0 0 6px; }
.result-tabs :deep(.el-tabs__item) { height: 32px; line-height: 32px; }
.nested-tabs :deep(.el-tabs__header) { margin: 0 0 8px; }
.nested-tabs :deep(.el-tabs__item) { height: 30px; line-height: 30px; }
/* 响应和请求信息的页签使用同一紧凑间距，数量标记随标题自然排列。 */
.result-tabs > :deep(.el-tabs__header .el-tabs__item),
.nested-tabs > :deep(.el-tabs__header .el-tabs__item) { padding: 0 10px; }
.response-content { height: 400px; min-height: 240px; border: 1px solid #ebeef5; }
.response-section.is-fill-height .result-tabs,
.response-section.is-fill-height .nested-tabs,
.response-section.is-fill-height .response-body { display: flex; flex: 1 1 auto; flex-direction: column; min-height: 0; }
.response-section.is-fill-height :deep(.result-tabs > .el-tabs__content),
.response-section.is-fill-height :deep(.nested-tabs > .el-tabs__content) { display: flex; flex: 1 1 auto; min-height: 0; overflow: hidden; }
.response-section.is-fill-height :deep(.result-tabs > .el-tabs__content > .el-tab-pane),
.response-section.is-fill-height :deep(.nested-tabs > .el-tabs__content > .el-tab-pane) { display: flex; flex: 1 1 auto; flex-direction: column; width: 100%; height: 100%; min-height: 0; overflow: auto; }
.response-section.is-fill-height :deep(.el-tabs__header),
.response-section.is-fill-height .response-actions,
.response-section.is-fill-height .jsonpath-extractor,
.response-section.is-fill-height .header-row { flex-shrink: 0; }
.response-section.is-fill-height .jsonpath-extractor { max-height: 40%; overflow: auto; }
.response-section.is-fill-height .response-content { flex: 1 1 auto; width: 100%; height: auto; min-height: 0; }
/* 场景详情抽屉的高度固定，长脚本日志在页签内滚动。 */
.response-section.is-fill-height :deep(.script-result-pane) { overflow: auto; }
.response-actions { margin-bottom: 12px; }
.jsonpath-extractor { margin-bottom: 12px; }
.jsonpath-result, .request-content { white-space: pre-wrap; overflow-wrap: anywhere; }
.header-row { padding: 8px 0; overflow-wrap: anywhere; }
/* 请求方法与接口树保持同一套标签样式 */
.request-line { display: flex; align-items: center; gap: 8px; }
.method-tag {
  font-size: 10px; padding: 2px 8px; border-radius: 10px; color: white;
  font-weight: bold; text-transform: uppercase; letter-spacing: 0.5px;
  display: inline-block; min-width: 40px; text-align: center; flex-shrink: 0;
}
.method-tag.get { background-color: #61affe; }
.method-tag.post { background-color: #49cc90; }
.method-tag.put { background-color: #fca130; }
.method-tag.delete { background-color: #f93e3e; }
.method-tag.patch { background-color: #50e3c2; }
.method-tag.head { background-color: #9013fe; }
.method-tag.options { background-color: #0ebeff; }
.method-tag.connect { background-color: #7f8c8d; }
.empty-tip { color: #909399; padding: 12px 0; }
</style>
