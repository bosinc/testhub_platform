<template>
  <el-dialog
    :model-value="modelValue"
    :title="editing ? $t('apiTesting.database.editConnection') : $t('apiTesting.database.createConnection')"
    width="620px"
    :close-on-click-modal="false"
    append-to-body
    destroy-on-close
    @update:model-value="emit('update:modelValue', $event)"
    @open="onOpen"
  >
    <el-form ref="formRef" :model="form" :rules="rules" label-width="110px">
      <el-form-item :label="$t('apiTesting.database.name')" prop="name">
        <el-input v-model="form.name" maxlength="200" :placeholder="$t('apiTesting.database.name')" />
      </el-form-item>

      <el-form-item :label="$t('apiTesting.database.scope')" prop="scope">
        <el-radio-group v-model="form.scope" :disabled="editing || lockContext">
          <el-radio v-if="userStore.user?.is_superuser" value="GLOBAL">{{ $t('apiTesting.database.scopeGlobal') }}</el-radio>
          <el-radio value="LOCAL">{{ $t('apiTesting.database.scopeProject') }}</el-radio>
        </el-radio-group>
      </el-form-item>
      <el-form-item
        v-if="form.scope === 'LOCAL'"
        :label="$t('apiTesting.environment.relatedProject')"
        prop="project"
      >
        <el-select v-model="form.project" :disabled="editing || lockContext" style="width: 100%">
          <el-option v-for="item in projects" :key="item.id" :label="item.name" :value="item.id" />
        </el-select>
      </el-form-item>

      <el-form-item :label="$t('apiTesting.database.type')" prop="db_type">
        <el-select v-model="form.db_type" @change="onTypeChange">
          <el-option label="MySQL" value="mysql" />
          <el-option label="PostgreSQL" value="postgresql" />
        </el-select>
      </el-form-item>
      <el-form-item :label="$t('apiTesting.database.host')" prop="host">
        <el-input v-model="form.host" :placeholder="form.scope === 'LOCAL' ? $t('apiTesting.database.hostPlaceholder') : ''" />
      </el-form-item>
      <el-form-item :label="$t('apiTesting.database.port')">
        <el-input-number v-model="form.port" :min="1" :max="65535" controls-position="right" />
      </el-form-item>
      <el-form-item :label="$t('apiTesting.database.username')">
        <el-input v-model="form.username" :placeholder="form.scope === 'LOCAL' ? $t('apiTesting.database.usernamePlaceholder') : ''" />
      </el-form-item>
      <el-form-item :label="$t('apiTesting.database.password')" :error="secretError">
        <el-input
          v-model="passwordInput"
          type="password"
          :show-password="!hasSavedPassword"
          autocomplete="new-password"
          @focus="selectSavedPassword"
          @click="selectSavedPassword"
          @beforeinput="selectSavedPassword"
        />
      </el-form-item>
      <el-form-item :label="$t('apiTesting.database.databaseName')">
        <el-input v-model="form.database" :placeholder="form.scope === 'LOCAL' ? $t('apiTesting.database.databasePlaceholder') : ''" />
      </el-form-item>

      <!-- Keep the probe controls in the form grid, aligned with the database input. -->
      <el-form-item>
        <div class="test-row">
          <el-button :loading="testing" @click="runTest">{{ $t('apiTesting.database.testConnection') }}</el-button>
          <el-select
            v-if="usesVariables"
            v-model="form.environment_id"
            class="environment-select"
            clearable
            remote
            filterable
            :remote-method="searchEnvironments"
            :loading="environmentLoading"
            :placeholder="$t('apiTesting.database.selectEnvironment')"
          >
            <el-option
              v-for="item in environmentOptions"
              :key="item.id"
              :label="item.name"
              :value="item.id"
            />
          </el-select>
          <span v-if="testOutcome" class="test-outcome" :class="testOutcome.success ? 'ok' : 'error'">
            {{ testOutcome.success
              ? $t('apiTesting.database.testSuccess', { version: testOutcome.server_version || '', ms: testOutcome.elapsed_ms })
              : testOutcome.message }}
          </span>
        </div>
      </el-form-item>

      <el-alert
        v-if="needsSecret"
        type="warning"
        :closable="false"
        show-icon
        :title="$t('apiTesting.database.secretRequiredHint')"
      />
    </el-form>

    <template #footer>
      <el-button @click="emit('update:modelValue', false)">{{ $t('apiTesting.common.cancel') }}</el-button>
      <el-button type="primary" :loading="submitting" @click="submit">
        {{ editing ? $t('apiTesting.common.update') : $t('apiTesting.common.create') }}
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { useUserStore } from '@/stores/user'
/**
 * Create/edit dialog for one database connection.
 *
 * A saved password is represented by a display-only mask. Untouched passwords
 * are omitted from requests; editing or clearing the field sends the new value.
 * Changing the connection identity still requires an explicit password update.
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessage } from 'element-plus'
import {
  createDatabaseConnection, getAllEnvironments, testDatabaseConnection, updateDatabaseConnection
} from '@/api/api-testing'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  connection: { type: Object, default: null },
  projects: { type: Array, default: () => [] },
  defaultProject: { type: [Number, String], default: null },
  defaultScope: { type: String, default: 'GLOBAL' },
  lockContext: { type: Boolean, default: false }
})
const emit = defineEmits(['update:modelValue', 'saved'])
const { t, te } = useI18n()

const userStore = useUserStore()
const formRef = ref()
const environmentOptions = ref([])
const environmentLoading = ref(false)
const submitting = ref(false)
const testing = ref(false)
const testOutcome = ref(null)
const secretError = ref('')
const initialIdentity = ref({})
const passwordChanged = ref(false)

const emptyForm = () => ({
  name: '', scope: userStore.user?.is_superuser ? props.defaultScope : 'LOCAL',
  project: props.defaultProject,
  db_type: 'mysql', host: '', port: 3306, username: '', password: '', database: '',
  environment_id: null
})

const form = reactive(emptyForm())
const editing = computed(() => Boolean(props.connection?.id))
const hasSavedPassword = computed(() => editing.value && props.connection.has_password && !passwordChanged.value)
// Keep the display mask separate from the credential so it can never be saved or tested as a password.
const passwordInput = computed({
  get: () => hasSavedPassword.value ? '••••••••' : form.password,
  set: value => {
    passwordChanged.value = true
    form.password = value
    secretError.value = ''
    testOutcome.value = null
  }
})
const passwordFields = computed(() => editing.value && !passwordChanged.value
  ? {} : { password: form.password })

function selectSavedPassword(event) {
  // Re-select before editing, even if arrow keys moved the caret, so mask fragments never enter the new password.
  if (hasSavedPassword.value) event.target?.select?.()
}

// The environment picker is only rendered once a parameter can contain one.
const usesVariables = computed(() => form.scope === 'LOCAL' && ['host', 'username', 'password', 'database']
  .some(key => String(form[key] || '').includes('{{')))

const identityChanged = computed(() => editing.value && ['db_type', 'host', 'port', 'username']
  .some(key => String(form[key] ?? '') !== String(initialIdentity.value[key] ?? '')))

// The server rejects an identity change without a new password; warn first.
// A brand-new row has nothing stored, so it never needs the warning.
const needsSecret = computed(() => identityChanged.value && !passwordChanged.value)

const rules = computed(() => ({
  name: [{ required: true, message: t('apiTesting.database.name'), trigger: 'blur' }],
  project: [{
    validator: (rule, value, callback) => {
      if (form.scope === 'LOCAL' && !value) callback(new Error(t('apiTesting.environment.selectRelatedProject')))
      else callback()
    },
    trigger: 'change'
  }],
  db_type: [{ required: true, message: t('apiTesting.database.type'), trigger: 'change' }],
  host: [{ required: true, message: t('apiTesting.database.host'), trigger: 'blur' }]
}))

// The dialog has no environment list of its own; only used when a parameter
// contains a variable, and only that one request needs the option list.
async function loadEnvironments(keyword = '') {
  environmentLoading.value = true
  try {
    const rows = await getAllEnvironments()
    // The backend accepts global environments and local ones from this project.
    environmentOptions.value = rows.filter(item =>
      (item.scope === 'GLOBAL' || String(item.project) === String(form.project))
      && (!keyword || item.name.includes(keyword)))
  } catch {
    environmentOptions.value = []
  } finally {
    environmentLoading.value = false
  }
}

const searchEnvironments = keyword => loadEnvironments(keyword)

onMounted(() => {
  if (props.modelValue) loadEnvironments()
})

function onOpen() {
  const source = props.connection
  Object.assign(form, emptyForm())
  passwordChanged.value = false
  secretError.value = ''
  testOutcome.value = null
  if (source) {
    Object.assign(form, {
      name: source.name || '',
      scope: source.scope,
      project: source.project ?? null,
      db_type: source.db_type,
      host: source.host || '',
      port: source.port,
      username: source.username || '',
      password: '',
      database: source.database || '',
      environment_id: null
    })
    initialIdentity.value = {
      db_type: source.db_type, host: source.host || '',
      port: source.port, username: source.username || ''
    }
  } else {
    initialIdentity.value = {}
  }
  // The picker only appears for a parameter that contains a variable, but
  // filling it early costs one request and avoids an empty dropdown.
  if (usesVariables.value) loadEnvironments()
  formRef.value?.clearValidate()
}

// Switch the port to the engine default only while the user has not typed one.
function onTypeChange(type) {
  const previousDefault = type === 'postgresql' ? 3306 : 5432
  if (!form.port || form.port === previousDefault) form.port = type === 'postgresql' ? 5432 : 3306
}

function payload() {
  return {
    name: form.name.trim(), scope: form.scope,
    project: form.scope === 'LOCAL' ? form.project : null,
    db_type: form.db_type, host: form.host.trim(), port: form.port,
    username: form.username.trim(), database: form.database.trim(),
    ...passwordFields.value
  }
}

async function runTest() {
  if (needsSecret.value) {
    secretError.value = t('apiTesting.database.secretRequiredHint')
    return
  }
  testing.value = true
  secretError.value = ''
  testOutcome.value = null
  try {
    const { data } = await testDatabaseConnection({
      id: props.connection?.id || undefined,
      project: form.scope === 'LOCAL' ? form.project : undefined,
      db_type: form.db_type, host: form.host, port: form.port,
      username: form.username, database: form.database,
      ...passwordFields.value,
      environment_id: usesVariables.value ? form.environment_id || undefined : undefined
    })
    testOutcome.value = data
  } catch (error) {
    testOutcome.value = { success: false, message: errors(error).join('；') || t('apiTesting.common.failed') }
  } finally {
    testing.value = false
  }
}

async function submit() {
  const valid = await formRef.value?.validate().catch(() => false)
  if (!valid) return
  if (needsSecret.value) {
    secretError.value = t('apiTesting.database.secretRequiredHint')
    return
  }
  submitting.value = true
  try {
    // An untouched mask preserves the secret; an explicitly cleared field sends an empty password.
    if (editing.value) {
      await updateDatabaseConnection(props.connection.id, payload())
      ElMessage.success(t('apiTesting.messages.success.update'))
    } else {
      await createDatabaseConnection(payload())
      ElMessage.success(t('apiTesting.messages.success.create'))
    }
    emit('update:modelValue', false)
    emit('saved')
  } catch (error) {
    const messages = errors(error)
    if (messages.length) ElMessage.error({ message: messages.join('；'), duration: 5000 })
    else ElMessage.error(t('apiTesting.common.failed'))
  } finally {
    submitting.value = false
  }
}

// Both error shapes reach here: ``{"errors": {field: [why]}}`` and DRF's own.
function errors(error) {
  const body = error?.response?.data
  if (!body || typeof body !== 'object') return []
  const messages = []
  const visit = value => {
    if (typeof value === 'string') messages.push(te(value) ? t(value) : value)
    else if (Array.isArray(value)) value.forEach(visit)
    else if (value && typeof value === 'object') Object.values(value).forEach(visit)
  }
  visit(body.errors && typeof body.errors === 'object' ? body.errors : body)
  return [...new Set(messages)]
}

watch(() => props.connection, () => {
  if (props.modelValue) onOpen()
})
</script>

<style scoped>
.test-row { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; width: 100%; }
.environment-select { width: 200px; }
.test-outcome { min-width: 0; font-size: 12px; overflow-wrap: anywhere; }
.test-outcome.ok { color: #67c23a; }
.test-outcome.error { color: var(--el-color-danger); }
</style>
