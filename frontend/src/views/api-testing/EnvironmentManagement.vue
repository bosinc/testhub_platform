<template>
  <div class="page-container">
    <div class="page-header">
      <h1 class="page-title">{{ $t('apiTesting.environment.title') }}</h1>
      <el-button
        v-if="activeTab !== 'DATABASE'"
        type="primary"
        @click="openCreateDialog"
      >
        <el-icon><Plus /></el-icon>
        {{ $t('apiTesting.environment.createEnvironment') }}
      </el-button>
    </div>

    <div class="card-container">
      <el-tabs v-model="activeTab" @tab-change="onTabChange">
        <el-tab-pane :label="$t('apiTesting.environment.scopeTypes.global')" name="GLOBAL">
          <EnvironmentTable
            :data="globalEnvironments"
            :loading="loading"
            scope="GLOBAL"
            @edit="editEnvironment"
            @delete="deleteEnvironment"
            @activate="activateEnvironment"
            @duplicate="duplicateEnvironment"
          />
        </el-tab-pane>
        <el-tab-pane :label="$t('apiTesting.environment.scopeTypes.local')" name="LOCAL">
          <div class="local-env-header local-env-actions">
            <el-select
              v-model="selectedProject"
              :placeholder="$t('apiTesting.common.selectProject')"
              @change="loadLocalEnvironments"
              style="width: 200px;"
            >
              <el-option
                v-for="project in projects"
                :key="project.id"
                :label="project.name"
                :value="project.id"
              />
            </el-select>
          </div>
          <EnvironmentTable
            :data="localEnvironments"
            :loading="loading"
            scope="LOCAL"
            @edit="editEnvironment"
            @delete="deleteEnvironment"
            @activate="activateEnvironment"
            @duplicate="duplicateEnvironment"
          />
        </el-tab-pane>
        <el-tab-pane :label="$t('apiTesting.database.title')" name="DATABASE">
          <div class="local-env-header local-env-actions">
            <el-radio-group v-model="databaseScope" @change="loadDatabaseConnections">
              <el-radio-button value="GLOBAL">{{ $t('apiTesting.database.scopeGlobal') }}</el-radio-button>
              <el-radio-button value="LOCAL">{{ $t('apiTesting.database.scopeProject') }}</el-radio-button>
            </el-radio-group>
            <el-select
              v-if="databaseScope === 'LOCAL'"
              v-model="selectedProject"
              :placeholder="$t('apiTesting.common.selectProject')"
              style="width: 200px;"
              @change="loadDatabaseConnections"
            >
              <el-option
                v-for="project in projects"
                :key="project.id"
                :label="project.name"
                :value="project.id"
              />
            </el-select>
            <!-- 页签已标明数据库连接，新建入口使用简短文案和普通按钮样式。 -->
            <el-button v-if="canManageDatabaseConnections" @click="openDatabaseDialog">
              <el-icon><Plus /></el-icon>
              {{ $t('apiTesting.database.createConnectionShort') }}
            </el-button>
          </div>
          <DatabaseConnectionTable
            :data="databaseConnections"
            :loading="databaseLoading"
            :can-manage="canManageDatabaseConnections"
            @edit="editDatabaseConnection"
            @delete="deleteDatabaseConnectionRow"
          />
          <DatabaseConnectionDialog
            v-model="databaseDialogVisible"
            :connection="editingDatabaseConnection"
            :projects="projects"
            :default-project="selectedProject"
            :default-scope="databaseScope"
            lock-context
            @saved="loadDatabaseConnections"
          />
        </el-tab-pane>
      </el-tabs>
    </div>

    <!-- 创建/编辑环境对话框 -->
    <el-dialog
      v-model="showCreateDialog"
      :title="editingEnvironment ? $t('apiTesting.environment.editEnvironment') : $t('apiTesting.environment.createEnvironment')"
      width="60vw"
      :close-on-click-modal="false"
      @close="resetForm"
    >
      <el-form
        ref="formRef"
        :model="form"
        :rules="rules"
        label-width="90px"
      >
        <el-form-item :label="$t('apiTesting.environment.environmentName')" prop="name">
          <el-input v-model="form.name" :placeholder="$t('apiTesting.environment.inputEnvironmentName')" />
        </el-form-item>

        <el-form-item :label="$t('apiTesting.environment.scope')" prop="scope">
          <el-radio-group v-model="form.scope" @change="onScopeChange">
            <el-radio value="GLOBAL">{{ $t('apiTesting.environment.scopeTypes.global') }}</el-radio>
            <el-radio value="LOCAL">{{ $t('apiTesting.environment.scopeTypes.local') }}</el-radio>
          </el-radio-group>
          <div class="scope-help">
            <el-text size="small" type="info">
              {{ $t('apiTesting.environment.scopeHelp') }}
            </el-text>
          </div>
        </el-form-item>

        <el-form-item
          v-if="form.scope === 'LOCAL'"
          :label="$t('apiTesting.environment.relatedProject')"
          prop="project"
        >
          <el-select v-model="form.project" :placeholder="$t('apiTesting.environment.selectRelatedProject')">
            <el-option
              v-for="project in projects"
              :key="project.id"
              :label="project.name"
              :value="project.id"
            />
          </el-select>
        </el-form-item>

        <el-form-item :label="$t('apiTesting.environment.baseUrls')" prop="base_url">
          <div class="variables-editor base-urls-editor">
            <div class="variables-header">
              <div class="column">{{ $t('apiTesting.environment.variableName') }}</div>
              <div class="column">{{ $t('apiTesting.environment.baseUrlValue') }}</div>
              <div class="column">{{ $t('apiTesting.common.operation') }}</div>
            </div>

            <div class="variables-body">
              <div class="variable-row">
                <div class="column">
                  <el-input :model-value="'base_url'" disabled />
                </div>
                <div class="column">
                  <el-input v-model="form.base_url" :placeholder="$t('apiTesting.requestEditor.baseUrlPlaceholder')" />
                </div>
                <div class="column">
                  <el-text size="small" type="info">{{ $t('apiTesting.environment.defaultBaseUrlHint') }}</el-text>
                </div>
              </div>
              <div
                v-for="(entry, index) in form.extra_base_urls"
                :key="`extra-${index}`"
                class="variable-row"
              >
                <div class="column">
                  <el-input v-model="entry.name" :placeholder="$t('apiTesting.environment.variableName')" />
                </div>
                <div class="column">
                  <el-input v-model="entry.url" :placeholder="$t('apiTesting.requestEditor.baseUrlPlaceholder')" />
                </div>
                <div class="column">
                  <el-button
                    size="small"
                    type="danger"
                    :icon="Delete"
                    @click="removeBaseUrl(index)"
                  />
                </div>
              </div>
            </div>

            <div class="variables-footer">
              <el-button size="small" @click="addBaseUrl">
                <el-icon><Plus /></el-icon>
                {{ $t('apiTesting.environment.addBaseUrl') }}
              </el-button>
            </div>
          </div>
          <el-text size="small" type="info">{{ $t('apiTesting.requestEditor.baseUrlHint') }}</el-text>
        </el-form-item>

        <el-form-item :label="$t('apiTesting.environment.environmentVariables')" prop="variables">
          <div class="variables-editor">
            <div class="variables-header">
              <div class="column">{{ $t('apiTesting.environment.variableName') }}</div>
              <div class="column">{{ $t('apiTesting.environment.initialValue') }}</div>
              <div class="column">{{ $t('apiTesting.environment.currentValue') }}</div>
              <div class="column">{{ $t('apiTesting.common.operation') }}</div>
            </div>

            <div class="variables-body">
              <div
                v-for="(variable, index) in form.variables"
                :key="index"
                class="variable-row"
              >
                <div class="column">
                  <el-input
                    v-model="variable.key"
                    :placeholder="$t('apiTesting.environment.variableName')"
                  />
                </div>
                <div class="column">
                  <el-input
                    v-model="variable.initialValue"
                    :placeholder="$t('apiTesting.environment.initialValue')"
                  />
                </div>
                <div class="column">
                  <el-input
                    v-model="variable.currentValue"
                    :placeholder="$t('apiTesting.environment.currentValue')"
                  />
                </div>
                <div class="column">
                  <el-button
                    size="small"
                    type="danger"
                    :icon="Delete"
                    @click="removeVariable(index)"
                    :disabled="form.variables.length <= 1"
                  />
                </div>
              </div>
            </div>

            <div class="variables-footer">
              <el-button size="small" @click="addVariable">
                <el-icon><Plus /></el-icon>
                {{ $t('apiTesting.environment.addVariable') }}
              </el-button>
            </div>
          </div>
        </el-form-item>
      </el-form>

      <template #footer>
        <el-button @click="showCreateDialog = false">{{ $t('apiTesting.common.cancel') }}</el-button>
        <el-button type="primary" @click="submitForm" :loading="submitting">
          {{ editingEnvironment ? $t('apiTesting.common.update') : $t('apiTesting.common.create') }}
        </el-button>
      </template>
    </el-dialog>

    <!-- 查看变量对话框 -->
    <el-dialog
      v-model="showViewDialog"
      :title="$t('apiTesting.environment.environmentVariableDetail')"
      width="600px"
    >
      <div v-if="viewingEnvironment" class="view-variables">
        <p>{{ $t('apiTesting.requestEditor.baseUrl') }} {{ viewingEnvironment.base_url }}</p>
        <el-table v-if="viewingEnvironment.extra_base_urls?.length" :data="viewingEnvironment.extra_base_urls" style="width: 100%; margin-bottom: 12px">
          <el-table-column prop="name" :label="$t('apiTesting.environment.variableName')" width="150" />
          <el-table-column prop="url" :label="$t('apiTesting.environment.baseUrlValue')" />
        </el-table>
        <el-table :data="viewVariables" style="width: 100%">
          <el-table-column prop="key" :label="$t('apiTesting.environment.variableName')" width="150" />
          <el-table-column prop="initialValue" :label="$t('apiTesting.environment.initialValue')" />
          <el-table-column prop="currentValue" :label="$t('apiTesting.environment.currentValue')" />
        </el-table>
      </div>

      <template #footer>
        <el-button @click="showViewDialog = false">{{ $t('apiTesting.common.close') }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, reactive, onMounted, computed } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useI18n } from 'vue-i18n'
import { Plus, Delete } from '@element-plus/icons-vue'
import api from '@/utils/api'
import { useUserStore } from '@/stores/user'
import EnvironmentTable from './components/EnvironmentTable.vue'
import DatabaseConnectionTable from '@/components/api-testing/DatabaseConnectionTable.vue'
import DatabaseConnectionDialog from '@/components/api-testing/DatabaseConnectionDialog.vue'
import {
  deleteDatabaseConnection as deleteDatabaseConnectionRequest,
  getDatabaseConnections
} from '@/api/api-testing'
import { getPreferredProjectId, useRememberedProject } from '@/utils/projectSelection'
import { validateBaseUrl } from '@/utils/requestDraft'

const { t } = useI18n()
// Mirrors the backend name rule; the namespace words are reserved because a
// bare ``{{name}}`` cannot read them.
const BASE_URL_NAME_RE = /^[A-Za-z_][A-Za-z0-9_-]{0,49}$/
const RESERVED_BASE_URL_NAMES = new Set(['base_url', 'env', 'vars', 'steps', 'loop'])
const validateBaseUrlName = name => BASE_URL_NAME_RE.test(name) && !RESERVED_BASE_URL_NAMES.has(name)
const activeTab = ref('GLOBAL')
const globalEnvironments = ref([])
const localEnvironments = ref([])
const projects = ref([])
const selectedProject = ref(null)
useRememberedProject(selectedProject, projects)
const loading = ref(false)
const userStore = useUserStore()
const ownsSelectedProject = computed(() => {
  const project = projects.value.find(item => item.id === selectedProject.value)
  return Boolean(userStore.user && project?.owner?.id === userStore.user.id)
})
const databaseScope = ref(userStore.user?.is_superuser ? 'GLOBAL' : 'LOCAL')
const canManageDatabaseConnections = computed(() => databaseScope.value === 'GLOBAL'
  ? Boolean(userStore.user?.is_superuser) : ownsSelectedProject.value)
const databaseConnections = ref([])
const databaseLoading = ref(false)
const databaseDialogVisible = ref(false)
const editingDatabaseConnection = ref(null)
const showCreateDialog = ref(false)
const showViewDialog = ref(false)
const editingEnvironment = ref(null)
const viewingEnvironment = ref(null)
const submitting = ref(false)
const formRef = ref()

const form = reactive({
  name: '',
  base_url: '',
  scope: 'GLOBAL',
  project: null,
  extra_base_urls: [],
  variables: [
    {
      key: '',
      initialValue: '',
      currentValue: ''
    }
  ]
})

const rules = computed(() => ({
  name: [
    { required: true, message: t('apiTesting.environment.inputEnvironmentName'), trigger: 'blur' }
  ],
  scope: [
    { required: true, message: t('apiTesting.common.pleaseSelect'), trigger: 'change' }
  ],
  base_url: [{
    validator: (rule, value, callback) => callback(validateBaseUrl(value, true) ? undefined : new Error(t('apiTesting.requestEditor.invalidBaseUrl'))),
    trigger: 'blur'
  }],
  project: [
    {
      validator: (rule, value, callback) => {
        if (form.scope === 'LOCAL' && !value) {
          callback(new Error(t('apiTesting.environment.selectRelatedProject')))
        } else {
          callback()
        }
      },
      trigger: 'change'
    }
  ]
}))

const viewVariables = computed(() => {
  if (!viewingEnvironment.value?.variables) return []
  
  const vars = viewingEnvironment.value.variables
  return Object.keys(vars).map(key => ({
    key,
    initialValue: vars[key]?.initialValue || vars[key] || '',
    currentValue: vars[key]?.currentValue || vars[key] || ''
  }))
})

const loadProjects = async () => {
  try {
    const response = await api.get('/api-testing/projects/')
    projects.value = response.data.results || response.data
    if (projects.value.length > 0 && !selectedProject.value) {
      selectedProject.value = getPreferredProjectId(projects.value, projects.value[0].id)
    }
  } catch (error) {
    ElMessage.error(t('apiTesting.messages.error.projectListLoadFailed'))
  }
}

const loadGlobalEnvironments = async () => {
  loading.value = true
  try {
    const response = await api.get('/api-testing/environments/', {
      params: { scope: 'GLOBAL' }
    })
    globalEnvironments.value = response.data.results || response.data
  } catch (error) {
    ElMessage.error(t('apiTesting.messages.error.globalEnvLoadFailed'))
  } finally {
    loading.value = false
  }
}

const loadLocalEnvironments = async () => {
  if (!selectedProject.value) return

  loading.value = true
  try {
    const response = await api.get('/api-testing/environments/', {
      params: {
        scope: 'LOCAL',
        project: selectedProject.value
      }
    })
    localEnvironments.value = response.data.results || response.data
  } catch (error) {
    ElMessage.error(t('apiTesting.messages.error.localEnvLoadFailed'))
  } finally {
    loading.value = false
  }
}

const onTabChange = (tab) => {
  if (tab === 'GLOBAL') {
    loadGlobalEnvironments()
  } else if (tab === 'LOCAL') {
    loadLocalEnvironments()
  } else if (tab === 'DATABASE') {
    loadDatabaseConnections()
  }
}

const loadDatabaseConnections = async () => {
  const scope = databaseScope.value
  const project = selectedProject.value
  const isCurrent = () => scope === databaseScope.value && project === selectedProject.value
  databaseConnections.value = []
  if (scope === 'LOCAL' && !project) {
    databaseLoading.value = false
    return
  }
  databaseLoading.value = true
  try {
    const connections = await getDatabaseConnections({
      scope,
      ...(scope === 'LOCAL' ? { project } : {})
    })
    if (isCurrent()) databaseConnections.value = connections
  } catch (error) {
    if (isCurrent()) ElMessage.error(t('apiTesting.common.failed'))
  } finally {
    if (isCurrent()) databaseLoading.value = false
  }
}

const openDatabaseDialog = () => {
  editingDatabaseConnection.value = null
  databaseDialogVisible.value = true
}

const editDatabaseConnection = (row) => {
  editingDatabaseConnection.value = row
  databaseDialogVisible.value = true
}

const deleteDatabaseConnectionRow = async (row) => {
  try {
    await ElMessageBox.confirm(
      t('apiTesting.messages.confirm.deleteTitle'),
      t('apiTesting.common.tip'),
      { type: 'warning' }
    )
  } catch {
    return
  }
  try {
    await deleteDatabaseConnectionRequest(row.id)
    ElMessage.success(t('apiTesting.messages.success.delete'))
    await loadDatabaseConnections()
  } catch (error) {
    const reasons = errorMessages(error)
    ElMessage.error(reasons.length
      ? { message: reasons.join('；'), duration: 5000 }
      : t('apiTesting.messages.error.deleteFailed'))
  }
}

const onScopeChange = () => {
  if (form.scope === 'GLOBAL') {
    form.project = null
  }
}

const openCreateDialog = () => {
  editingEnvironment.value = null
  Object.assign(form, {
    name: '',
    base_url: '',
    scope: 'GLOBAL',
    project: null,
    extra_base_urls: [],
    variables: [{ key: '', initialValue: '', currentValue: '' }]
  })
  showCreateDialog.value = true
}

const addBaseUrl = () => {
  form.extra_base_urls.push({ name: '', url: '' })
}

const removeBaseUrl = (index) => {
  form.extra_base_urls.splice(index, 1)
}

// Row-level check for the base-URL list; returns the first problem, or ''.
function validateBaseUrlRows() {
  const names = new Set()
  const variableNames = new Set(form.variables.filter(row => row.key).map(row => row.key))
  for (const [index, entry] of (form.extra_base_urls || []).entries()) {
    const name = String(entry?.name ?? '').trim()
    if (!validateBaseUrlName(name)) {
      return t('apiTesting.environment.invalidBaseUrlName', { index: index + 1 })
    }
    if (names.has(name) || variableNames.has(name)) {
      return t('apiTesting.environment.duplicateBaseUrlName', { name })
    }
    names.add(name)
    if (!validateBaseUrl(entry?.url || '')) {
      return t('apiTesting.environment.invalidBaseUrlValue', { index: index + 1 })
    }
  }
  return ''
}

const addVariable = () => {
  form.variables.push({
    key: '',
    initialValue: '',
    currentValue: ''
  })
}

const removeVariable = (index) => {
  if (form.variables.length > 1) {
    form.variables.splice(index, 1)
  }
}

const editEnvironment = (environment) => {
  editingEnvironment.value = environment
  form.name = environment.name
  form.base_url = environment.base_url || ''
  form.scope = environment.scope
  form.project = typeof environment.project === 'object' ? environment.project?.id : environment.project
  form.extra_base_urls = (Array.isArray(environment.extra_base_urls) ? environment.extra_base_urls : [])
    .map(entry => ({ name: entry.name || '', url: entry.url || '' }))
  
  // 转换变量格式
  const variables = environment.variables || {}
  form.variables = Object.keys(variables).map(key => {
    const value = variables[key]
    if (typeof value === 'object') {
      return {
        key,
        initialValue: value.initialValue || '',
        currentValue: value.currentValue || ''
      }
    } else {
      return {
        key,
        initialValue: value || '',
        currentValue: value || ''
      }
    }
  })
  
  if (form.variables.length === 0) {
    form.variables.push({
      key: '',
      initialValue: '',
      currentValue: ''
    })
  }
  
  showCreateDialog.value = true
}

const deleteEnvironment = async (environment) => {
  try {
    await ElMessageBox.confirm(
      t('apiTesting.environment.confirmDeleteEnv', { name: environment.name }),
      t('apiTesting.messages.confirm.deleteTitle'),
      {
        confirmButtonText: t('apiTesting.common.confirm'),
        cancelButtonText: t('apiTesting.common.cancel'),
        type: 'warning'
      }
    )

    await api.delete(`/api-testing/environments/${environment.id}/`)
    ElMessage.success(t('apiTesting.messages.success.delete'))

    if (activeTab.value === 'GLOBAL') {
      await loadGlobalEnvironments()
    } else {
      await loadLocalEnvironments()
    }
  } catch (error) {
    if (error !== 'cancel') {
      ElMessage.error(t('apiTesting.messages.error.deleteFailed'))
    }
  }
}

const activateEnvironment = async (environment) => {
  try {
    await api.post(`/api-testing/environments/${environment.id}/activate/`)
    ElMessage.success(t('apiTesting.messages.success.environmentActivated'))

    if (activeTab.value === 'GLOBAL') {
      await loadGlobalEnvironments()
    } else {
      await loadLocalEnvironments()
    }
  } catch (error) {
    ElMessage.error(t('apiTesting.messages.error.activateFailed'))
  }
}

const duplicateEnvironment = async (environment) => {
  const newEnv = {
    name: `${environment.name} - Copy`,
    scope: environment.scope,
    base_url: environment.base_url || '',
    extra_base_urls: Array.isArray(environment.extra_base_urls)
      ? environment.extra_base_urls.map(entry => ({ name: entry.name, url: entry.url }))
      : [],
    project: environment.scope === 'LOCAL' ?
      (typeof environment.project === 'object' ? environment.project.id : environment.project) :
      null,
    variables: environment.variables || {}
  }

  try {
    await api.post('/api-testing/environments/', newEnv)
    ElMessage.success(t('apiTesting.messages.success.copy'))

    if (activeTab.value === 'GLOBAL') {
      await loadGlobalEnvironments()
    } else {
      await loadLocalEnvironments()
    }
  } catch (error) {
    const reasons = errorMessages(error)
    ElMessage.error(reasons.length ? { message: reasons.join('；'), duration: 5000 } : t('apiTesting.messages.error.copyFailed'))
  }
}

const submitForm = async () => {
  if (!formRef.value) return

  const valid = await formRef.value.validate().catch(() => false)
  if (!valid) return

  // Rows of the base-URL list have no per-field prop, so they are checked here.
  const rowError = validateBaseUrlRows()
  if (rowError) {
    ElMessage.error(rowError)
    return
  }

  submitting.value = true
  try {
    // 转换变量格式
    const variables = {}
    form.variables.forEach(variable => {
      if (variable.key) {
        variables[variable.key] = {
          initialValue: variable.initialValue || '',
          currentValue: variable.currentValue || variable.initialValue || ''
        }
      }
    })
    
    const data = {
      name: form.name,
      base_url: form.base_url,
      extra_base_urls: form.extra_base_urls
        .filter(entry => entry.name || entry.url)
        .map(entry => ({ name: String(entry.name || '').trim(), url: String(entry.url || '').trim() })),
      scope: form.scope,
      project: form.scope === 'LOCAL' ? form.project : null,
      variables
    }

    if (editingEnvironment.value) {
      await api.put(`/api-testing/environments/${editingEnvironment.value.id}/`, data)
      ElMessage.success(t('apiTesting.messages.success.environmentUpdated'))
    } else {
      await api.post('/api-testing/environments/', data)
      ElMessage.success(t('apiTesting.messages.success.environmentCreated'))
    }

    showCreateDialog.value = false

    if (activeTab.value === 'GLOBAL') {
      await loadGlobalEnvironments()
    } else {
      await loadLocalEnvironments()
    }
  } catch (error) {
    // The backend explains which row failed; show it instead of a bare "failed".
    const reasons = errorMessages(error)
    const fallback = editingEnvironment.value
      ? t('apiTesting.messages.error.updateFailed')
      : t('apiTesting.messages.error.createFailed')
    if (reasons.length) {
      ElMessage.error({ message: reasons.join('；'), duration: 5000 })
    } else {
      ElMessage.error(fallback)
    }
  } finally {
    submitting.value = false
  }
}

// Both error shapes reach here: the backend's ``{"errors": {field: [why]}}``
// and DRF's default ``{field: [why]}`` (e.g. a missing name).
function errorMessages(error) {
  const body = error?.response?.data
  if (!body || typeof body !== 'object') return []
  const groups = body.errors && typeof body.errors === 'object' ? body.errors : body
  const messages = []
  const visit = (value) => {
    if (typeof value === 'string') messages.push(value)
    else if (Array.isArray(value)) value.forEach(visit)
    else if (value && typeof value === 'object') Object.values(value).forEach(visit)
  }
  visit(groups)
  return [...new Set(messages)]
}

const resetForm = () => {
  formRef.value?.resetFields()
  editingEnvironment.value = null
  Object.assign(form, {
    name: '',
    base_url: '',
    scope: 'GLOBAL',
    project: null,
    extra_base_urls: [],
    variables: [
      {
        key: '',
        initialValue: '',
        currentValue: ''
      }
    ]
  })
}

onMounted(async () => {
  await loadProjects()
  await loadGlobalEnvironments()
  if (selectedProject.value) {
    await loadLocalEnvironments()
  }
})
</script>

<style scoped>
.page-container {
  height: 100%;
  overflow-y: auto;
}

.local-env-header {
  margin-bottom: 10px;
}

.local-env-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.scope-help {
  margin-top: 5px;
}

.variables-editor {
  width: 100%;
  border: 1px solid #e4e7ed;
  border-radius: 4px;
  background: white;
}

/* Keep the operation column compact so the address column gets the remaining width. */
.base-urls-editor .variables-header .column:first-child,
.base-urls-editor .variable-row .column:first-child {
  flex: 0 0 32%;
}

.base-urls-editor .variables-header .column:nth-child(2),
.base-urls-editor .variable-row .column:nth-child(2) {
  flex: 1;
}

.base-urls-editor .variables-header .column:last-child,
.base-urls-editor .variable-row .column:last-child {
  flex: 0 0 72px;
  justify-content: flex-start;
}

.variables-header {
  display: flex;
  background: #f5f7fa;
  border-bottom: 1px solid #e4e7ed;
  padding: 0 4px;
  font-weight: 500;
  font-size: 12px;
  color: #606266;
}

.variables-body {
  max-height: 300px;
  overflow-y: auto;
}

.variable-row {
  display: flex;
  border-bottom: 1px solid #f5f7fa;
  padding: 8px;
  min-height: 40px;
  align-items: center;
}

.variable-row:hover {
  background: #fafbfc;
}

.column {
  flex: 1;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 0 4px;
  min-width: 0;
}

/* 变量输入框使用标准尺寸，并撑满对应的表格列。 */
.variable-row .column :deep(.el-input) {
  width: 100%;
}

.column:last-child {
  flex: 0 0 60px;
  justify-content: center;
}

.variables-footer {
  padding: 8px;
  border-top: 1px solid #f5f7fa;
  background: #fafbfc;
}

.view-variables {
  max-height: 400px;
  overflow-y: auto;
}
</style>
