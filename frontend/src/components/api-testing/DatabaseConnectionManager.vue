<template>
  <el-dialog
    :model-value="modelValue"
    :title="$t('apiTesting.database.title')"
    width="960px"
    :close-on-click-modal="false"
    destroy-on-close
    @update:model-value="close"
  >
    <div class="manager-toolbar">
      <el-radio-group v-if="!fixedProject" v-model="scope" @change="load">
        <el-radio-button value="GLOBAL">{{ $t('apiTesting.database.scopeGlobal') }}</el-radio-button>
        <el-radio-button value="LOCAL">{{ $t('apiTesting.database.scopeProject') }}</el-radio-button>
      </el-radio-group>
      <el-select
        v-if="scope === 'LOCAL' && projects.length && !fixedProject"
        v-model="projectId"
        class="project-select"
        :placeholder="$t('apiTesting.common.selectProject')"
        @change="load"
      >
        <el-option v-for="item in projects" :key="item.id" :label="item.name" :value="item.id" />
      </el-select>
      <span v-if="fixedProject">{{ selectedProject?.name }}</span>
      <!-- Match the environment tab's default-sized, neutral create button. -->
      <el-button v-if="canManage" :icon="Plus" @click="create">
        {{ $t('apiTesting.database.createConnectionShort') }}
      </el-button>
    </div>
    <DatabaseConnectionTable
      :data="rows"
      :loading="loading"
      :can-manage="canManage"
      @edit="edit"
      @delete="remove"
    />
    <DatabaseConnectionDialog
      v-model="dialogVisible"
      :connection="editing"
      :projects="projects"
      :default-project="projectId"
      :default-scope="scope"
      lock-context
      @saved="onSaved"
    />
  </el-dialog>
</template>

<script setup>
/**
 * Connection list used from the environment page and the step editor.
 *
 * It owns its own list and dialog; the host decides whether it is a page tab or
 * a modal, so the same actions exist in both places.
 */
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus } from '@element-plus/icons-vue'
import { useUserStore } from '@/stores/user'
import DatabaseConnectionTable from '@/components/api-testing/DatabaseConnectionTable.vue'
import DatabaseConnectionDialog from '@/components/api-testing/DatabaseConnectionDialog.vue'
import {
  deleteDatabaseConnection, getDatabaseConnections
} from '@/api/api-testing'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  projects: { type: Array, default: () => [] },
  defaultProject: { type: [Number, String], default: null },
  defaultScope: { type: String, default: 'GLOBAL' },
  fixedProject: { type: Boolean, default: false }
})
const emit = defineEmits(['update:modelValue', 'changed'])
const { t } = useI18n()

const userStore = useUserStore()
const scope = ref('LOCAL')
const projectId = ref(props.defaultProject)
const selectedProject = computed(() => props.projects.find(item => String(item.id) === String(projectId.value)))
// Viewing a connection does not grant permission to create, edit or delete it.
const canManage = computed(() => scope.value === 'GLOBAL'
  ? Boolean(userStore.user?.is_superuser)
  : Boolean(userStore.user && selectedProject.value?.owner?.id === userStore.user.id))
const rows = ref([])
const loading = ref(false)
const dialogVisible = ref(false)
const editing = ref(null)
let changed = false

async function load() {
  // Discard older responses if the user switches projects or scopes.
  const request = { scope: scope.value, project: projectId.value }
  const isCurrent = () => request.scope === scope.value && request.project === projectId.value
  rows.value = []
  if (scope.value === 'LOCAL' && !projectId.value) {
    loading.value = false
    return
  }
  loading.value = true
  try {
    const connections = await getDatabaseConnections({
      scope: request.scope,
      ...(request.scope === 'LOCAL' ? { project: request.project } : {})
    })
    if (isCurrent()) rows.value = connections
  } catch {
    if (isCurrent()) ElMessage.error(t('apiTesting.common.failed'))
  } finally {
    if (isCurrent()) loading.value = false
  }
}

function create() {
  editing.value = null
  dialogVisible.value = true
}

function edit(row) {
  editing.value = row
  dialogVisible.value = true
}

async function remove(row) {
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
    await deleteDatabaseConnection(row.id)
    ElMessage.success(t('apiTesting.messages.success.delete'))
    changed = true
    await load()
  } catch (error) {
    ElMessage.error(errorMessage(error))
  }
}

function onSaved() {
  changed = true
  load()
}

function errorMessage(error) {
  const body = error?.response?.data
  const messages = []
  const visit = value => {
    if (typeof value === 'string') messages.push(value)
    else if (Array.isArray(value)) value.forEach(visit)
    else if (value && typeof value === 'object') Object.values(value).forEach(visit)
  }
  visit(body?.errors && typeof body.errors === 'object' ? body.errors : body)
  return messages.length ? [...new Set(messages)].join('；') : t('apiTesting.common.failed')
}

function close() {
  if (changed) emit('changed')
  emit('update:modelValue', false)
}

watch(() => props.modelValue, visible => {
  if (!visible) return
  scope.value = props.fixedProject ? 'LOCAL' : props.defaultScope
  projectId.value = props.defaultProject
  changed = false
  load()
})
</script>

<style scoped>
.manager-toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin-bottom: 10px; }
.project-select { width: 180px; }
</style>
