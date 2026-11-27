<template>
  <div class="database-step-editor">
    <EditableStepTitle
      :reference-id="node.reference_id"
      :name="node.name"
      :placeholder="$t('apiTesting.scenarioEditor.databaseNamePlaceholder')"
      :saving="saving"
      @update:name="patch({ name: $event })"
      @save="emit('save')"
    />

    <el-form label-position="top" class="database-form">
      <el-form-item :label="$t('apiTesting.database.connection')" required>
        <div class="connection-row">
          <el-select
            :model-value="node.source_id || ''"
            class="connection-select"
            filterable
            clearable
            :placeholder="$t('apiTesting.database.selectConnection')"
            @update:model-value="chooseConnection"
          >
            <el-option-group
              v-for="group in connectionGroups"
              :key="group.label"
              :label="group.label"
            >
              <el-option
                v-for="item in group.options"
                :key="item.id"
                :label="`${item.name}（${dbTypeLabel(item.db_type)}）`"
                :value="String(item.id)"
              />
            </el-option-group>
          </el-select>
          <el-button :icon="Connection" @click="manageVisible = true">
            {{ $t('apiTesting.database.manageConnections') }}
          </el-button>
        </div>
        <div v-if="!node.source_id" class="field-hint">
          {{ $t('apiTesting.database.draftConnectionHint') }}
        </div>
      </el-form-item>

      <el-form-item :label="$t('apiTesting.database.sql')" required>
        <div class="sql-editor">
          <div class="sql-toolbar">
            <el-button size="small" :icon="MagicStick" @click="functionPickerVisible = true">
              {{ $t('apiTesting.interface.variableHelper') }}
            </el-button>
            <el-button
              v-if="canDebug"
              size="small"
              type="primary"
              plain
              :icon="VideoPlay"
              :loading="debugging"
              @click="runDebug"
            >
              {{ $t('apiTesting.database.debugRun') }}
            </el-button>
          </div>
          <div ref="editorHost" class="sql-editor-host" />
        </div>
        <div class="field-hint">{{ $t('apiTesting.database.sqlPlaceholder') }}</div>
        <!-- 调试结果紧跟 SQL 输入区，便于查看结果后配置变量提取。 -->
        <DatabaseStepDebugResult
          v-if="debugResult || debugError"
          class="sql-debug-result"
          :result="debugResult"
          :error="debugError"
        />
      </el-form-item>

      <el-form-item :label="$t('apiTesting.database.extractToVariables')">
        <!-- 使用公共组件的默认样式，仅隐藏数据库结果不需要的响应来源。 -->
        <VariableExtractorEditor
          :model-value="extractors"
          :show-source="false"
          :results="debugResult?.extraction_results || []"
          @update:model-value="patch({ config: { ...node.config, extractors: $event } })"
        />
      </el-form-item>
    </el-form>

    <!-- 步骤只关心本项目的连接，管理弹窗默认打开项目级 -->
    <DatabaseConnectionManager
      v-model="manageVisible"
      :projects="projects"
      :default-project="projectId"
      :default-scope="projectId ? 'LOCAL' : 'GLOBAL'"
      @changed="emit('connections-changed')"
    />

    <VariableFunctionPicker
      v-model="functionPickerVisible"
      :title="$t('apiTesting.database.dynamicValue')"
      @insert="insertAtCursor"
    />
  </div>
</template>

<script setup>
/**
 * Editor for one ``database`` step: connection, SQL, extraction and a dry run.
 *
 * The step is saved through the normal single-step save; nothing here writes to
 * the scenario by itself.
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessage } from 'element-plus'
import { Connection, MagicStick, VideoPlay } from '@element-plus/icons-vue'
import * as monaco from 'monaco-editor/esm/vs/editor/editor.api'
import 'monaco-editor/esm/vs/editor/browser/widget/codeEditor/editor.css'
import 'monaco-editor/esm/vs/base/browser/ui/codicons/codiconStyles'
import 'monaco-editor/esm/vs/editor/contrib/contextmenu/browser/contextmenu'
import 'monaco-editor/esm/vs/editor/contrib/clipboard/browser/clipboard'
import 'monaco-editor/esm/vs/editor/contrib/find/browser/findController'
import 'monaco-editor/esm/vs/basic-languages/sql/sql.contribution'
import EditableStepTitle from './EditableStepTitle.vue'
import VariableExtractorEditor from '@/components/api-testing/VariableExtractorEditor.vue'
import VariableFunctionPicker from '@/components/api-testing/VariableFunctionPicker.vue'
import DatabaseConnectionManager from '@/components/api-testing/DatabaseConnectionManager.vue'
import DatabaseStepDebugResult from '@/components/api-testing/DatabaseStepDebugResult.vue'
import { debugScenarioStep } from '@/api/api-testing'
import { useUserStore } from '@/stores/user'

const props = defineProps({
  node: { type: Object, required: true },
  scenarioId: { type: [Number, String], default: null },
  environmentId: { type: [Number, String], default: null },
  connections: { type: Array, default: () => [] },
  projects: { type: Array, default: () => [] },
  projectId: { type: [Number, String], default: null },
  saving: { type: Boolean, default: false },
  runtimeState: { type: Object, default: null }
})
const emit = defineEmits(['patch', 'save', 'runtime-update', 'connections-changed'])
const { t, te } = useI18n()
const userStore = useUserStore()

const editorHost = ref(null)
const functionPickerVisible = ref(false)
const manageVisible = ref(false)
const debugging = ref(false)
const debugResult = ref(null)
const debugError = ref('')
let editor = null
let applyingValue = false

const extractors = computed(() => props.node.config?.extractors || [])
const canDebug = computed(() => {
  const selected = props.connections.find(item => String(item.id) === String(props.node.source_id))
  return Boolean(selected && (selected.scope !== 'GLOBAL' || userStore.user?.is_superuser))
})

const connectionGroups = computed(() => {
  const globalItems = props.connections.filter(item => item.scope === 'GLOBAL')
  const localItems = props.connections.filter(item => item.scope === 'LOCAL')
  return [
    { label: t('apiTesting.database.scopeGlobal'), options: globalItems },
    { label: t('apiTesting.database.scopeProject'), options: localItems }
  ].filter(group => group.options.length)
})

function dbTypeLabel(type) {
  return type === 'postgresql' ? 'PostgreSQL' : 'MySQL'
}

function patch(fields) {
  emit('patch', fields)
}

function chooseConnection(value) {
  const selected = props.connections.find(item => String(item.id) === String(value)) || null
  emit('patch', {
    source_type: selected ? 'database_connection' : null,
    source_id: selected ? String(selected.id) : null,
    config: {
      ...props.node.config,
      source_meta: selected ? { name: selected.name } : undefined
    }
  })
}

function createEditor() {
  if (!editorHost.value || editor) return
  editor = monaco.editor.create(editorHost.value, {
    value: props.node.config?.sql || '',
    language: 'sql',
    automaticLayout: true,
    minimap: { enabled: false },
    scrollBeyondLastLine: false,
    fontSize: 13,
    wordWrap: 'on',
    placeholder: t('apiTesting.database.sqlPlaceholder'),
    lineNumbersMinChars: 3,
    scrollbar: { alwaysConsumeMouseWheel: false }
  })
  editor.onDidChangeModelContent(() => {
    if (applyingValue) return
    patch({ config: { ...props.node.config, sql: editor.getValue() } })
  })
}

function insertAtCursor(text) {
  if (!editor) {
    patch({ config: { ...props.node.config, sql: `${props.node.config?.sql || ''}${text}` } })
    return
  }
  const selection = editor.getSelection()
  editor.executeEdits('', [{ range: selection, text, forceMoveMarkers: true }])
  editor.focus()
}

async function runDebug() {
  if (debugging.value || !props.scenarioId || !canDebug.value) return
  debugging.value = true
  debugResult.value = null
  debugError.value = ''
  try {
    const { data } = await debugScenarioStep(props.scenarioId, {
      type: 'database',
      source_id: props.node.source_id || null,
      config: { sql: props.node.config?.sql || '', extractors: extractors.value },
      environment_id: props.environmentId || null
    })
    debugResult.value = data
    emit('runtime-update', { databaseDebug: data, sentAt: new Date().toISOString() })
  } catch (error) {
    debugError.value = errorMessage(error)
  } finally {
    debugging.value = false
  }
}

function errorMessage(error) {
  const data = error?.response?.data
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

watch(() => props.node.config?.sql, value => {
  if (!editor || editor.getValue() === (value || '')) return
  applyingValue = true
  editor.setValue(value || '')
  applyingValue = false
})

onMounted(() => {
  nextTick(createEditor)
})

onBeforeUnmount(() => {
  editor?.dispose()
  editor = null
})
</script>

<style scoped>
.database-form :deep(.el-form-item) { margin-bottom: 14px; }
.connection-row { display: flex; gap: 8px; width: 100%; }
.connection-select { flex: 1; min-width: 0; }
.field-hint { margin-top: 4px; color: #909399; font-size: 12px; line-height: 1.5; }
.sql-editor { width: 100%; border: 1px solid #e4e7ed; border-radius: 6px; overflow: hidden; }
.sql-toolbar { display: flex; gap: 8px; padding: 6px 8px; border-bottom: 1px solid #ebeef5; background: #fafbfc; }
.sql-editor-host { height: 200px; }
.sql-debug-result { width: 100%; min-width: 0; }
</style>
