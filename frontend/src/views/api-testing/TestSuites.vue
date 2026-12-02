<template>
  <div class="page-container">
    <div class="page-header">
      <h1 class="page-title">{{ $t('apiTesting.testSuiteManagement.title') }}</h1>
      <div class="test-suites-header-actions">
        <el-select
          v-model="selectedProject"
          class="project-select"
          filterable
          :placeholder="$t('apiTesting.testSuiteManagement.projectPlaceholder')"
          @change="handleProjectChange"
        >
          <el-option v-for="project in projects" :key="project.id" :label="project.name" :value="project.id" />
        </el-select>
        <el-button type="primary" :icon="Plus" @click="openCreateSuite">{{ $t('apiTesting.testSuiteManagement.create') }}</el-button>
      </div>
    </div>

    <div class="card-container">
      <div class="filter-bar">
        <el-input
          v-model="searchText"
          class="search-input"
          clearable
          :placeholder="$t('apiTesting.testSuiteManagement.searchPlaceholder')"
          :prefix-icon="Search"
        />
      </div>

      <el-table v-loading="loading" :data="pagedSuites" style="width: 100%" :empty-text="$t('apiTesting.testSuiteManagement.empty')">
        <el-table-column prop="id" :label="$t('apiTesting.testSuiteManagement.id')" width="40" align="center" />
        <el-table-column prop="name" :label="$t('apiTesting.testSuiteManagement.suiteName')" min-width="100">
          <template #default="{ row }"><el-link type="primary" @click="editSuite(row)">{{ row.name }}</el-link></template>
        </el-table-column>
        <el-table-column :label="$t('apiTesting.testSuiteManagement.includedCases')" width="130" align="center">
          <template #default="{ row }">{{ row.scenario_cases?.length || 0 }}</template>
        </el-table-column>
        <el-table-column :label="$t('apiTesting.testSuiteManagement.executionEnvironment')" min-width="140">
          <template #default="{ row }">{{ row.environment_name || $t('apiTesting.common.noEnvironment') }}</template>
        </el-table-column>
        <el-table-column prop="created_at" :label="$t('apiTesting.testSuiteManagement.createdAt')" width="160">
          <template #default="{ row }">{{ formatDate(row.created_at) }}</template>
        </el-table-column>
        <el-table-column prop="updated_at" :label="$t('apiTesting.testSuiteManagement.updatedAt')" width="160">
          <template #default="{ row }">{{ formatDate(row.updated_at) }}</template>
        </el-table-column>
        <el-table-column :label="$t('apiTesting.testSuiteManagement.operation')" width="140" fixed="right">
          <template #default="{ row }">
            <div class="row-actions">
              <el-button size="small" text type="primary" @click="editSuite(row)">
                <el-icon><Edit /></el-icon>
                {{ $t('apiTesting.common.edit') }}
              </el-button>
              <el-button size="small" text type="success" :loading="runningSuiteId === row.id" @click="runSuite(row)">
                <el-icon><VideoPlay /></el-icon>
                {{ $t('apiTesting.testSuiteManagement.run') }}
              </el-button>
              <el-tooltip :content="$t('apiTesting.common.delete')">
                <el-button
                  size="small"
                  text
                  type="danger"
                  :aria-label="$t('apiTesting.common.delete')"
                  @click="deleteSuite(row)"
                >
                  <el-icon><Delete /></el-icon>
                </el-button>
              </el-tooltip>
            </div>
          </template>
        </el-table-column>
      </el-table>

      <div class="pagination">
        <el-pagination
          v-model:current-page="currentPage"
          v-model:page-size="pageSize"
          :page-sizes="[10, 20, 50, 100]"
          :total="filteredSuites.length"
          layout="total, sizes, prev, pager, next, jumper"
        />
      </div>
    </div>

    <el-dialog
      v-model="dialogVisible"
      :title="editingSuite ? $t('apiTesting.testSuiteManagement.edit') : $t('apiTesting.testSuiteManagement.createTitle')"
      width="min(1300px, 96vw)"
      class="api-suite-editor-dialog"
      modal-class="api-suite-editor-overlay"
      align-center
      append-to-body
      :close-on-click-modal="false"
      @closed="resetDialog"
    >
      <el-form :model="form" class="api-suite-editor-form" label-width="100px">
        <el-form-item :label="$t('apiTesting.testSuiteManagement.nameLabel')" required>
          <el-input v-model="form.name" maxlength="200" :placeholder="$t('apiTesting.testSuiteManagement.namePlaceholder')" />
        </el-form-item>
        <el-form-item :label="$t('apiTesting.testSuiteManagement.descriptionLabel')">
          <el-input v-model="form.description" type="textarea" :rows="2" :placeholder="$t('apiTesting.testSuiteManagement.descriptionPlaceholder')" />
        </el-form-item>
        <el-form-item :label="$t('apiTesting.testSuiteManagement.executionEnvironment')" required>
          <el-select
            v-model="form.environment"
            class="environment-select"
            filterable
            :loading="environmentsLoading"
            :placeholder="$t('apiTesting.testSuiteManagement.selectEnvironment')"
          >
            <el-option
              v-for="environment in environments"
              :key="environment.id"
              :label="environment.scope === 'GLOBAL' ? `${environment.name} (${$t('apiTesting.testSuiteManagement.globalEnvironment')})` : environment.name"
              :value="environment.id"
            />
          </el-select>
        </el-form-item>
      </el-form>

      <div class="scenario-picker">
        <section class="selector-panel">
          <div class="panel-header">
            <h4>{{ $t('apiTesting.testSuiteManagement.availableScenarios') }}</h4>
            <el-input
              v-model="scenarioSearch"
              size="small"
              clearable
              :placeholder="$t('apiTesting.testSuiteManagement.scenarioSearchPlaceholder')"
              :prefix-icon="Search"
            />
          </div>
          <div class="panel-content" v-loading="scenariosLoading">
            <el-scrollbar height="100%">
              <el-tree
                ref="scenarioTreeRef"
                :data="scenarioTree"
                :props="{ label: 'name', children: 'children' }"
                :filter-node-method="filterScenarioNode"
                node-key="id"
                show-checkbox
                default-expand-all
                check-on-click-node
                :empty-text="$t('apiTesting.testSuiteManagement.noScenarios')"
                @check="syncSelectedScenarios"
              >
                <template #default="{ data }">
                  <span class="tree-node-label">
                    <el-icon><Folder v-if="data.type === 'folder'" /><Document v-else /></el-icon>
                    <span class="tree-node-name">{{ data.name }}</span>
                  </span>
                </template>
              </el-tree>
            </el-scrollbar>
          </div>
        </section>

        <section class="selector-panel">
          <div class="panel-header selected-panel-header">
            <h4>{{ $t('apiTesting.testSuiteManagement.selectedScenarios', { count: selectedScenarios.length }) }}</h4>
            <div class="selected-scenario-actions">
              <el-button
                text
                type="warning"
                :icon="Minus"
                :disabled="saving || draggingScenarios || !checkedSelectedScenarios.length"
                @click="removeCheckedScenarios"
              >
                {{ $t('apiTesting.testSuiteManagement.removeChecked') }}
              </el-button>
              <el-button
                text
                type="danger"
                :icon="Delete"
                :disabled="saving || draggingScenarios || !selectedScenarios.length"
                @click="clearSelectedScenarios"
              >
                {{ $t('apiTesting.testSuiteManagement.clearSelected') }}
              </el-button>
            </div>
          </div>
          <div class="panel-content selected-scenarios-content">
            <el-scrollbar height="100%">
              <table class="selected-scenarios-table" :aria-label="$t('apiTesting.testSuiteManagement.selectedScenarios', { count: selectedScenarios.length })">
                <colgroup>
                  <col class="scenario-check-column" />
                  <col />
                  <col class="scenario-drag-column" />
                </colgroup>
                <thead>
                  <tr>
                    <th class="scenario-check-column">
                      <el-checkbox
                        size="small"
                        :model-value="allSelectedScenariosChecked"
                        :indeterminate="someSelectedScenariosChecked"
                        :disabled="saving || draggingScenarios || !selectedScenarios.length"
                        :aria-label="$t('apiTesting.testSuiteManagement.selectAllScenarios')"
                        @change="toggleAllSelectedScenarios"
                      />
                    </th>
                    <th>{{ $t('apiTesting.testSuiteManagement.scenarioName') }}</th>
                    <th class="scenario-drag-column" :aria-label="$t('apiTesting.testSuiteManagement.dragToSort')" />
                  </tr>
                </thead>
                <draggable
                  v-model="selectedScenarios"
                  tag="tbody"
                  item-key="id"
                  handle=".scenario-drag-handle"
                  :animation="160"
                  :disabled="saving || scenariosLoading"
                  ghost-class="scenario-drag-ghost"
                  @start="draggingScenarios = true"
                  @end="draggingScenarios = false"
                >
                  <template #item="{ element: scenario }">
                    <tr @click="toggleSelectedScenarioCheck(scenario)">
                      <td class="scenario-check-column" @click.stop>
                        <el-checkbox
                          size="small"
                          :model-value="checkedSelectedScenarioIds.has(String(scenario.id))"
                          :disabled="saving || draggingScenarios"
                          :aria-label="scenario.name"
                          @change="toggleSelectedScenarioCheck(scenario)"
                        />
                      </td>
                      <td>
                        <el-tooltip :content="scenario.name" placement="top" :show-after="300" :disabled="draggingScenarios">
                          <span class="selected-scenario-name">{{ scenario.name }}</span>
                        </el-tooltip>
                      </td>
                      <td class="scenario-drag-column" @click.stop>
                        <button
                          type="button"
                          class="scenario-drag-handle"
                          :disabled="saving || scenariosLoading"
                          :title="$t('apiTesting.testSuiteManagement.dragToSort')"
                          :aria-label="$t('apiTesting.testSuiteManagement.dragToSort')"
                          @click.stop
                        ><el-icon><Rank /></el-icon></button>
                      </td>
                    </tr>
                  </template>
                </draggable>
              </table>
              <el-empty v-if="!selectedScenarios.length" :description="$t('apiTesting.testSuiteManagement.noSelectedScenarios')" :image-size="60" />
            </el-scrollbar>
          </div>
        </section>
      </div>

      <template #footer>
        <el-button @click="dialogVisible = false">{{ $t('apiTesting.common.cancel') }}</el-button>
        <el-button type="primary" :loading="saving" :disabled="draggingScenarios" @click="saveSuite">{{ $t('apiTesting.common.save') }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessage, ElMessageBox } from 'element-plus'
import draggable from 'vuedraggable'
import { Delete, Document, Edit, Folder, Minus, Plus, Rank, Search, VideoPlay } from '@element-plus/icons-vue'
import api from '@/utils/api'
import { getEnvironments, getScenarioCaseTree } from '@/api/api-testing'
import { getPreferredProjectId, useRememberedProject } from '@/utils/projectSelection'

const testSuites = ref([])
const scenarios = ref([])
const scenarioFolders = ref([])
const projects = ref([])
const selectedProject = ref(null)
useRememberedProject(selectedProject, projects)
const loading = ref(false)
const scenariosLoading = ref(false)
const environmentsLoading = ref(false)
const environments = ref([])
const saving = ref(false)
const runningSuiteId = ref(null)
const dialogVisible = ref(false)
const editingSuite = ref(null)
const searchText = ref('')
const scenarioSearch = ref('')
const currentPage = ref(1)
const pageSize = ref(20)
const scenarioTreeRef = ref(null)
const selectedScenarios = ref([])
const checkedSelectedScenarios = ref([])
const draggingScenarios = ref(false)
const form = ref(emptyForm())
const { t } = useI18n()

const checkedSelectedScenarioIds = computed(() => new Set(checkedSelectedScenarios.value.map((scenario) => String(scenario.id))))
const allSelectedScenariosChecked = computed(() => selectedScenarios.value.length > 0 &&
  selectedScenarios.value.every((scenario) => checkedSelectedScenarioIds.value.has(String(scenario.id))))
const someSelectedScenariosChecked = computed(() => !allSelectedScenariosChecked.value &&
  selectedScenarios.value.some((scenario) => checkedSelectedScenarioIds.value.has(String(scenario.id))))

function emptyForm() {
  return { name: '', description: '', project: null, environment: null, scenario_case_ids: [] }
}

const filteredSuites = computed(() => {
  const query = searchText.value.trim().toLowerCase()
  return testSuites.value.filter((item) => !query ||
    item.name.toLowerCase().includes(query) || (item.description || '').toLowerCase().includes(query))
})

const pagedSuites = computed(() => {
  const start = (currentPage.value - 1) * pageSize.value
  return filteredSuites.value.slice(start, start + pageSize.value)
})

const scenarioTree = computed(() => {
  const root = []
  const folders = new Map(scenarioFolders.value.map((item) => [
    item.id,
    { id: `folder:${item.id}`, name: item.name, type: 'folder', children: [] }
  ]))
  scenarioFolders.value.forEach((item) => {
    const folder = folders.get(item.id)
    const parent = item.parent ? folders.get(item.parent) : null
    ;(parent ? parent.children : root).push(folder)
  })
  for (const scenario of scenarios.value) {
    const parent = scenario.folder ? folders.get(scenario.folder) : null
    ;(parent ? parent.children : root).push({ id: scenario.id, name: scenario.name, type: 'scenario', scenario })
  }
  return root
})

watch(scenarioSearch, (value) => scenarioTreeRef.value?.filter(value))
watch(searchText, () => { currentPage.value = 1 })

function filterScenarioNode(query, data) {
  if (!query) return true
  if (data.type === 'folder') return true
  return data.name.toLowerCase().includes(query.toLowerCase())
}

function formatDate(value) {
  return value ? new Date(value).toLocaleString() : '-'
}

async function fetchAllPages(url, params = {}) {
  const results = []
  let page = 1
  while (true) {
    const { data } = await api.get(url, { params: { ...params, page, page_size: 1500 } })
    if (Array.isArray(data)) return data
    results.push(...(data.results || []))
    if (!data.next) return results
    page += 1
  }
}

async function loadProjects() {
  try {
    projects.value = (await fetchAllPages('/api-testing/projects/'))
      .filter((project) => project.project_type !== 'WEBSOCKET')
    if (projects.value.length) {
      selectedProject.value = getPreferredProjectId(projects.value, projects.value[0].id)
      await loadEnvironments()
      await loadTestSuites()
    }
  } catch {
    ElMessage.error(t('apiTesting.testSuiteManagement.loadProjectsFailed'))
  }
}

async function handleProjectChange() {
  await loadEnvironments()
  await loadTestSuites()
}

async function loadEnvironments(projectId = selectedProject.value) {
  if (!projectId) {
    environments.value = []
    return
  }
  environmentsLoading.value = true
  try {
    const response = await getEnvironments()
    const allEnvironments = response.data.results || response.data
    // 套件可以使用全局环境或当前项目的局部环境，不能选择其他项目的局部环境。
    environments.value = allEnvironments.filter((environment) =>
      environment.scope === 'GLOBAL' ||
      (environment.scope === 'LOCAL' && String(environment.project) === String(projectId))
    )
  } catch {
    environments.value = []
    ElMessage.error(t('apiTesting.testSuiteManagement.loadEnvironmentsFailed'))
  } finally {
    environmentsLoading.value = false
  }
}

async function loadTestSuites() {
  if (!selectedProject.value) {
    testSuites.value = []
    return
  }
  loading.value = true
  try {
    testSuites.value = await fetchAllPages('/api-testing/test-suites/', { project: selectedProject.value })
    currentPage.value = 1
  } catch {
    ElMessage.error(t('apiTesting.testSuiteManagement.loadSuitesFailed'))
  } finally {
    loading.value = false
  }
}

async function loadScenarios(projectId = selectedProject.value) {
  if (!projectId) {
    scenarios.value = []
    scenarioFolders.value = []
    return
  }
  scenariosLoading.value = true
  try {
    const response = await getScenarioCaseTree({ project: projectId })
    scenarios.value = response.data.scenario_cases || []
    scenarioFolders.value = response.data.folders || []
  } catch {
    ElMessage.error(t('apiTesting.testSuiteManagement.loadScenariosFailed'))
  } finally {
    scenariosLoading.value = false
  }
}

async function openCreateSuite() {
  editingSuite.value = null
  form.value = { ...emptyForm(), project: selectedProject.value }
  scenarioSearch.value = ''
  selectedScenarios.value = []
  checkedSelectedScenarios.value = []
  draggingScenarios.value = false
  await loadEnvironments()
  await loadScenarios()
  dialogVisible.value = true
  await nextTick()
  scenarioTreeRef.value?.setCheckedKeys([])
}

async function editSuite(item) {
  editingSuite.value = item
  const projectId = typeof item.project === 'object' ? item.project.id : item.project
  form.value = {
    name: item.name,
    description: item.description || '',
    project: projectId,
    environment: typeof item.environment === 'object' ? item.environment.id : item.environment,
    scenario_case_ids: (item.scenario_cases || []).map((scenario) => scenario.id)
  }
  scenarioSearch.value = ''
  selectedScenarios.value = [...(item.scenario_cases || [])]
  checkedSelectedScenarios.value = []
  draggingScenarios.value = false
  await loadEnvironments(projectId)
  await loadScenarios(projectId)
  dialogVisible.value = true
  await nextTick()
  scenarioTreeRef.value?.setCheckedKeys(form.value.scenario_case_ids)
}

async function saveSuite() {
  if (!form.value.name.trim()) return ElMessage.warning(t('apiTesting.testSuiteManagement.enterName'))
  const projectId = editingSuite.value
    ? (typeof editingSuite.value.project === 'object' ? editingSuite.value.project.id : editingSuite.value.project)
    : selectedProject.value
  if (!projectId) return ElMessage.warning(t('apiTesting.testSuiteManagement.selectProject'))
  if (!form.value.environment) return ElMessage.warning(t('apiTesting.testSuiteManagement.selectEnvironment'))
  if (draggingScenarios.value) return
  const scenarioCaseIds = selectedScenarios.value.map((scenario) => scenario.id)
  saving.value = true
  const body = {
    name: form.value.name.trim(),
    description: form.value.description,
    project: projectId,
    environment: form.value.environment,
    scenario_case_ids: scenarioCaseIds
  }
  try {
    if (editingSuite.value) await api.put(`/api-testing/test-suites/${editingSuite.value.id}/`, body)
    else await api.post('/api-testing/test-suites/', body)
    ElMessage.success(t('apiTesting.testSuiteManagement.saved'))
    dialogVisible.value = false
    await loadTestSuites()
  } catch {
    ElMessage.error(t('apiTesting.testSuiteManagement.saveFailed'))
  } finally {
    saving.value = false
  }
}

function resetDialog() {
  form.value = emptyForm()
  editingSuite.value = null
  scenarioSearch.value = ''
  selectedScenarios.value = []
  checkedSelectedScenarios.value = []
  draggingScenarios.value = false
  scenarioTreeRef.value?.setCheckedKeys([])
}

function syncSelectedScenarios() {
  if (saving.value || draggingScenarios.value) return
  const checked = (scenarioTreeRef.value?.getCheckedNodes(true, false) || [])
    .filter((node) => node.type === 'scenario')
  const checkedById = new Map(checked.map((scenario) => [String(scenario.id), scenario]))
  const next = selectedScenarios.value.filter((scenario) => checkedById.has(String(scenario.id)))
  const selectedIds = new Set(next.map((scenario) => String(scenario.id)))
  checked.forEach((scenario) => {
    if (!selectedIds.has(String(scenario.id))) {
      next.push(scenario)
      selectedIds.add(String(scenario.id))
    }
  })
  selectedScenarios.value = next
  checkedSelectedScenarios.value = checkedSelectedScenarios.value
    .filter((scenario) => selectedIds.has(String(scenario.id)))
}

function toggleSelectedScenarioCheck(scenario) {
  if (saving.value || draggingScenarios.value) return
  checkedSelectedScenarios.value = checkedSelectedScenarioIds.value.has(String(scenario.id))
    ? checkedSelectedScenarios.value.filter((item) => String(item.id) !== String(scenario.id))
    : [...checkedSelectedScenarios.value, scenario]
}

function toggleAllSelectedScenarios(checked) {
  if (saving.value || draggingScenarios.value) return
  checkedSelectedScenarios.value = checked ? [...selectedScenarios.value] : []
}

function removeCheckedScenarios() {
  const checkedIds = checkedSelectedScenarioIds.value
  selectedScenarios.value = selectedScenarios.value.filter((scenario) => !checkedIds.has(String(scenario.id)))
  checkedSelectedScenarios.value = []
  scenarioTreeRef.value?.setCheckedKeys(selectedScenarios.value.map((item) => item.id))
}

function clearSelectedScenarios() {
  selectedScenarios.value = []
  checkedSelectedScenarios.value = []
  scenarioTreeRef.value?.setCheckedKeys([])
}

async function deleteSuite(item) {
  try {
    await ElMessageBox.confirm(t('apiTesting.testSuiteManagement.confirmDelete', { name: item.name }), t('apiTesting.common.confirm'), { type: 'warning' })
    await api.delete(`/api-testing/test-suites/${item.id}/`)
    ElMessage.success(t('apiTesting.testSuiteManagement.deleted'))
    await loadTestSuites()
  } catch (error) {
    if (error !== 'cancel' && error !== 'close') ElMessage.error(t('apiTesting.testSuiteManagement.deleteFailed'))
  }
}

async function runSuite(item) {
  runningSuiteId.value = item.id
  try {
    const { data } = await api.post(`/api-testing/test-suites/${item.id}/execute/`)
    const results = data.results || []
    const failed = results.filter((result) => result.status !== 'COMPLETED').length
    if (!results.length) ElMessage.warning(t('apiTesting.testSuiteManagement.emptyScenarios'))
    else if (failed) ElMessage.error(t('apiTesting.testSuiteManagement.executionComplete', { passed: results.length - failed, total: results.length, failed }))
    else ElMessage.success(t('apiTesting.testSuiteManagement.executionSuccess', { passed: results.length, total: results.length }))
  } catch {
    ElMessage.error(t('apiTesting.testSuiteManagement.runFailed'))
  } finally {
    runningSuiteId.value = null
  }
}

onMounted(loadProjects)
</script>

<style scoped>
.page-container { height: 100%; overflow-y: auto; }
.test-suites-header-actions { display: flex; width: max-content; align-items: center; justify-self: end; gap: 16px; }
.project-select { flex: 0 0 200px; width: 200px; }
.environment-select { width: 100%; }
.row-actions { display: flex; flex-wrap: nowrap; align-items: center; gap: 0; white-space: nowrap; }
.row-actions :deep(.el-button) { flex-shrink: 0; margin-left: 0 !important; padding: 5px 3px; }
.search-input { width: 380px; }
.scenario-picker { display: flex; flex: 1; gap: 16px; width: 100%; min-height: 0; }
.selector-panel { display: flex; flex: 1; flex-direction: column; min-width: 0; min-height: 0; overflow: hidden; border: 1px solid var(--el-border-color); border-radius: 4px; }
.panel-header { box-sizing: border-box; display: flex; flex: 0 0 44px; align-items: center; justify-content: space-between; gap: 8px; min-height: 44px; padding: 8px 12px; border-bottom: 1px solid var(--el-border-color); background: var(--el-fill-color-light); }
.panel-header h4 { margin: 0; font-size: 14px; font-weight: 600; }
.panel-header :deep(.el-input) { width: min(240px, 58%); }
.selected-panel-header { flex-wrap: nowrap; }
.selected-panel-header h4 { flex: 0 0 auto; white-space: nowrap; }
.selected-scenario-actions { display: flex; flex: 1; justify-content: flex-end; gap: 4px; min-width: 0; }
.selected-scenario-actions :deep(.el-button) { flex: 0 0 auto; height: 24px; margin-left: 0; padding: 0 4px; }
.panel-content { flex: 1; min-height: 0; overflow: hidden; padding: 8px; }
.panel-content :deep(.el-scrollbar) { height: 100%; }
.api-suite-editor-form { flex: 0 0 auto; }
.api-suite-editor-form > :deep(.el-form-item) { flex: 0 0 auto; }
.api-suite-editor-form > :deep(.el-form-item:last-child) { margin-bottom: 18px; }
:global(.api-suite-editor-dialog) { display: flex; flex-direction: column; height: min(80vh, 760px); max-height: calc(100dvh - 32px); overflow: hidden; }
:global(.api-suite-editor-overlay .el-overlay-dialog) { overflow: hidden; }
:global(.api-suite-editor-dialog .el-dialog__header),
:global(.api-suite-editor-dialog .el-dialog__footer) { flex: 0 0 auto; }
:global(.api-suite-editor-dialog .el-dialog__body) { display: flex; flex: 1; flex-direction: column; min-height: 0; overflow: hidden; }
.tree-node-label { display: flex; align-items: center; gap: 8px; width: 100%; min-width: 0; }
.tree-node-name, .selected-scenario-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tree-node-name { flex: 1; }
.selected-scenarios-content :deep(.el-scrollbar__view) { box-sizing: border-box; padding-right: 14px; }
.selected-scenarios-table { width: 100%; table-layout: fixed; border-collapse: separate; border-spacing: 0; font-size: 12px; line-height: 23px; color: var(--el-text-color-regular); }
.selected-scenarios-table th, .selected-scenarios-table td { padding: 2px 5px; border-bottom: 1px solid var(--el-border-color-lighter); text-align: left; vertical-align: middle; }
.selected-scenarios-table th { position: sticky; top: 0; z-index: 1; background: var(--el-bg-color); color: var(--el-text-color-secondary); }
.selected-scenarios-table tbody tr { height: 36px; cursor: pointer; }
.selected-scenarios-table tbody tr:hover { background: var(--el-fill-color-light); }
.selected-scenario-name { display: block; }
.scenario-check-column { width: 30px; text-align: center !important; }
.scenario-drag-column { width: 28px; padding-right: 4px !important; padding-left: 4px !important; text-align: center !important; white-space: nowrap; }
.selected-scenarios-table :deep(.el-checkbox) { height: 22px; vertical-align: middle; }
.scenario-drag-handle { display: inline-flex; align-items: center; justify-content: center; width: 28px; height: 26px; padding: 0; border: 0; border-radius: 4px; background: transparent; color: var(--el-text-color-secondary); cursor: grab; vertical-align: middle; }
.scenario-drag-handle:hover { background: var(--el-fill-color); color: var(--el-color-primary); }
.scenario-drag-handle:disabled { cursor: not-allowed; opacity: .5; }
.scenario-drag-ghost { opacity: .35; }
/* 选择区占用弹窗剩余空间，滚动只发生在左右列表内部。 */
:global(.api-suite-editor-dialog .scenario-picker) { min-height: 0; }
@media (max-width: 760px) {
  .test-suites-header-actions { width: 100%; justify-self: stretch; }
  .project-select { flex: 1 1 auto; }
  .search-input { width: 100%; }
  .scenario-picker { flex-direction: column; }
  .selector-panel { min-height: 220px; }
}
</style>
