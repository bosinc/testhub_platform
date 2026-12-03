<template>
  <div class="script-editor-panel" :class="{ 'is-fill-height': fillHeight }">
    <div v-if="$slots.toolbar" class="script-toolbar"><slot name="toolbar" /></div>
    <div class="script-editor-body">
      <div ref="host" class="script-editor" />
      <aside v-if="language === 'python' && !readonly" class="script-snippets" :class="{ 'is-collapsed': !snippetsVisible }">
        <el-button
          class="snippets-toggle"
          text
          :aria-expanded="snippetsVisible"
          @click="snippetsVisible = !snippetsVisible"
        >
          <span v-if="snippetsVisible">{{ t('apiTesting.script.snippets.title') }}</span>
          <el-icon><ArrowRight v-if="snippetsVisible" /><ArrowLeft v-else /></el-icon>
          <span v-if="!snippetsVisible" class="snippets-help">{{ t('apiTesting.script.snippets.help') }}</span>
        </el-button>
        <div v-if="snippetsVisible" class="snippet-list">
          <el-button v-for="snippet in snippets" :key="snippet.key" class="snippet-button" link type="primary" @click="insertText(snippet.code)">
            {{ t(`apiTesting.script.snippets.${snippet.key}`) }}
          </el-button>
        </div>
      </aside>
    </div>
  </div>
</template>

<script setup>
import { onMounted, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ArrowLeft, ArrowRight } from '@element-plus/icons-vue'
import * as monaco from 'monaco-editor/esm/vs/editor/editor.api'
import 'monaco-editor/esm/vs/editor/browser/widget/codeEditor/editor.css'
import 'monaco-editor/esm/vs/basic-languages/python/python.contribution'
import 'monaco-editor/esm/vs/basic-languages/javascript/javascript.contribution'
import 'monaco-editor/esm/vs/editor/contrib/suggest/browser/suggestController'
import 'monaco-editor/esm/vs/editor/contrib/placeholderText/browser/placeholderText.contribution'
import { DEFAULT_SCRIPT_LANGUAGE } from '@/utils/scriptLanguages'

const props = defineProps({
  modelValue: { type: String, default: '' },
  language: { type: String, default: DEFAULT_SCRIPT_LANGUAGE },
  // 请求分区随拖拽伸缩，独立脚本步骤继续使用原有默认高度。
  fillHeight: { type: Boolean, default: false },
  readonly: Boolean
})
const emit = defineEmits(['update:modelValue'])
const { t } = useI18n()
const host = ref(null)
const snippetsVisible = ref(true)
// 片段使用运行器已有的 ctx API，沿用编辑器的光标插入与撤销行为。
const snippets = [
  { key: 'getEnvironment', code: 'value = ctx.environment.get("variable_name")\n' },
  { key: 'setEnvironment', code: 'ctx.environment.set("variable_name", "value")\n' },
  { key: 'unsetEnvironment', code: 'ctx.environment.unset("variable_name")\n' },
  { key: 'hasEnvironment', code: 'exists = ctx.environment.has("variable_name")\n' },
  { key: 'getVariable', code: 'value = ctx.variables.get("variable_name")\n' },
  { key: 'setVariable', code: 'ctx.variables.set("variable_name", "value")\n' },
  { key: 'unsetVariable', code: 'ctx.variables.unset("variable_name")\n' },
  { key: 'hasVariable', code: 'exists = ctx.variables.has("variable_name")\n' }
]
let editor, completion
// Highlight registered Monaco languages and display unknown source as plain text.
const editorLanguage = language => monaco.languages.getLanguages().some(item => item.id === language) ? language : 'plaintext'
onMounted(() => {
  editor = monaco.editor.create(host.value, { value: props.modelValue, language: editorLanguage(props.language),
    readOnly: props.readonly, automaticLayout: true, minimap: { enabled: false }, fontSize: 13,
    scrollBeyondLastLine: false, tabSize: 4, placeholder: t('apiTesting.script.placeholder') })
  editor.onDidChangeModelContent(() => emit('update:modelValue', editor.getValue()))
  // Local API suggestions require no language server or browser execution.
  completion = monaco.languages.registerCompletionItemProvider('python', {
    provideCompletionItems(model, position) {
      const word = model.getWordUntilPosition(position)
      const range = { startLineNumber: position.lineNumber, endLineNumber: position.lineNumber,
        startColumn: word.startColumn, endColumn: word.endColumn }
      return { suggestions: ['ctx.variables.get', 'ctx.variables.set', 'ctx.variables.unset',
        'ctx.variables.replace_in', 'ctx.environment.get', 'ctx.environment.set', 'ctx.inputs', 'ctx.request.body_bytes',
        'ctx.request.headers.upsert', 'ctx.response.json', 'ctx.response.status_code'].map(label => ({
        label, insertText: label, kind: monaco.languages.CompletionItemKind.Function, range })) }
    }
  })
})
watch(() => props.modelValue, value => { if (editor && value !== editor.getValue()) editor.setValue(value || '') })
watch(() => props.language, value => {
  if (editor) monaco.editor.setModelLanguage(editor.getModel(), editorLanguage(value))
})
watch(() => props.readonly, value => editor?.updateOptions({ readOnly: value }))
// Monaco displays the hint only while empty, without adding it to the source.
watch(() => t('apiTesting.script.placeholder'), value => editor?.updateOptions({ placeholder: value }))
function insertText(text) {
  if (props.readonly) return
  if (!editor) {
    emit('update:modelValue', `${props.modelValue}${text}`)
    return
  }
  // 弹窗关闭后仍按原光标或选区插入，作为一次独立的可撤销编辑。
  editor.pushUndoStop()
  editor.executeEdits('script-helper', [{ range: editor.getSelection(), text, forceMoveMarkers: true }])
  editor.pushUndoStop()
  editor.focus()
}
defineExpose({ insertText })
onBeforeUnmount(() => { completion?.dispose(); editor?.dispose() })
</script>

<style scoped>
/* 接口与独立脚本步骤共用工具栏外框，按钮由各入口提供。 */
.script-editor-panel { width: 100%; min-width: 0; border: 1px solid #e4e7ed; border-radius: 6px; overflow: hidden; }
.script-toolbar { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; padding: 6px 8px; border-bottom: 1px solid #ebeef5; background: #fafbfc; }
.script-editor-body { display: flex; height: 280px; min-width: 0; }
.script-editor-panel.is-fill-height { display: flex; flex-direction: column; height: 100%; min-height: 120px; box-sizing: border-box; }
.is-fill-height > .script-toolbar { flex-shrink: 0; }
.is-fill-height > .script-editor-body { flex: 1; height: auto; min-height: 0; }
.script-editor { min-width: 0; flex: 1; }
.script-snippets { display: flex; flex-direction: column; align-items: stretch; gap: 6px; flex: 0 0 170px; padding: 8px; border-left: 1px solid #ebeef5; box-sizing: border-box; }
.script-snippets.is-collapsed { flex-basis: 36px; padding: 8px 2px; }
.snippets-toggle { flex-shrink: 0; width: 100%; padding: 4px 6px; color: var(--el-text-color-primary); }
.snippets-toggle :deep(> span) { display: flex; justify-content: space-between; gap: 8px; width: 100%; }
.is-collapsed .snippets-toggle { height: auto; }
.is-collapsed .snippets-toggle :deep(> span) { align-items: center; flex-direction: column; }
.snippets-help { writing-mode: vertical-rl; }
/* 片段较多时仅滚动侧栏，编辑区高度保持一致。 */
.snippet-list { display: flex; flex-direction: column; min-height: 0; overflow: auto; }
.snippet-list .snippet-button { flex-shrink: 0; justify-content: flex-start; margin: 0; padding: 3px 6px; font-size: 13px; line-height: 1.4; text-align: left; white-space: normal; }
</style>
