<template>
  <div class="page-container">
    <div class="page-header">
      <h1 class="page-title">{{ $t('uiAutomation.suite.title') }}</h1>
      <div class="suite-header-actions">
        <el-select v-model="projectId" :placeholder="$t('uiAutomation.common.selectProject')" class="project-select" @change="onProjectChange">
          <el-option v-for="project in projects" :key="project.id" :label="project.name" :value="project.id" />
        </el-select>
        <el-button type="primary" @click="handleNewSuite">
          <el-icon><Plus /></el-icon>
          {{ $t('uiAutomation.suite.newSuite') }}
        </el-button>
      </div>
    </div>

    <div class="card-container">
      <div class="filter-bar">
        <el-row :gutter="20">
          <el-col :span="6">
            <el-input
              v-model="searchText"
              :placeholder="$t('uiAutomation.suite.searchPlaceholder')"
              clearable
              @input="handleSearch"
            >
              <template #prefix>
                <el-icon><Search /></el-icon>
              </template>
            </el-input>
          </el-col>
        </el-row>
      </div>

      <el-table :data="suites" v-loading="loading" style="width: 100%">
        <el-table-column prop="id" label="ID" width="60" align="center" />
        <el-table-column prop="name" :label="$t('uiAutomation.suite.suiteName')" min-width="400">
          <template #default="{ row }">
            <el-link @click="editSuite(row.id)" type="primary">
              {{ row.name }}
            </el-link>
          </template>
        </el-table-column>
        <el-table-column :label="$t('uiAutomation.suite.testCaseCount')" width="100">
          <template #default="{ row }">
            {{ row.test_case_count || 0 }}
          </template>
        </el-table-column>
        <el-table-column :label="$t('uiAutomation.suite.executionStatus')" width="100">
          <template #default="{ row }">
            <el-tag :type="getExecutionStatusTag(row.execution_status)">
              {{ getExecutionStatusText(row.execution_status) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column :label="$t('uiAutomation.suite.passedCount')" width="80">
          <template #default="{ row }">
            <span style="color: #67c23a; font-weight: bold;">{{ row.passed_count || 0 }}</span>
          </template>
        </el-table-column>
        <el-table-column :label="$t('uiAutomation.suite.failedCount')" width="80">
          <template #default="{ row }">
            <span style="color: #f56c6c; font-weight: bold;">{{ row.failed_count || 0 }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="created_at" :label="$t('uiAutomation.common.createTime')" width="180" :formatter="formatDate" />
        <el-table-column prop="updated_at" :label="$t('uiAutomation.common.updateTime')" width="180" :formatter="formatDate" />
        <el-table-column :label="$t('uiAutomation.common.operation')" width="130" fixed="right">
          <template #default="{ row }">
            <div class="row-actions">
              <el-button size="small" text type="primary" @click="editSuite(row.id)">
                <el-icon><Edit /></el-icon>
                {{ $t('uiAutomation.common.edit') }}
              </el-button>
              <el-button size="small" text type="success" @click="runSuite(row)">
                <el-icon><VideoPlay /></el-icon>
                {{ $t('uiAutomation.common.run') }}
              </el-button>
              <el-tooltip :content="$t('uiAutomation.common.delete')">
                <el-button
                  size="small"
                  text
                  type="danger"
                  :aria-label="$t('uiAutomation.common.delete')"
                  @click="deleteSuite(row.id)"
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
          v-model:current-page="pagination.currentPage"
          v-model:page-size="pagination.pageSize"
          :page-sizes="[10, 20, 50, 100]"
          layout="total, sizes, prev, pager, next, jumper"
          :total="total"
          @size-change="handleSizeChange"
          @current-change="handleCurrentChange"
        />
      </div>
    </div>

    <!-- 创建/编辑套件对话框 -->
    <el-dialog
      v-model="showCreateDialog"
      :title="isEditing ? $t('uiAutomation.suite.editSuite') : $t('uiAutomation.suite.createSuite')"
      width="min(1300px, 96vw)"
      class="suite-editor-dialog"
      modal-class="suite-editor-overlay"
      align-center
      append-to-body
      :close-on-click-modal="false"
    >
      <el-form ref="createFormRef" class="suite-editor-form" :model="createForm" :rules="formRules" label-width="100px">
        <el-form-item :label="$t('uiAutomation.suite.suiteName')" prop="name">
          <el-input v-model="createForm.name" :placeholder="$t('uiAutomation.suite.rules.nameRequired')" />
        </el-form-item>
        <el-form-item :label="$t('uiAutomation.common.description')" prop="description">
          <el-input v-model="createForm.description" type="textarea" resize="none" :placeholder="$t('uiAutomation.common.description')" />
        </el-form-item>
        <el-form-item class="suite-cases-form-item" :label="$t('uiAutomation.suite.testCases')">
          <div class="test-case-selector">
            <div class="selector-panel">
              <div class="panel-header">
                <h4>{{ $t('uiAutomation.suite.availableCases') }}</h4>
                <el-input
                  v-model="testCaseSearchText"
                  :placeholder="$t('uiAutomation.suite.searchCases')"
                  clearable
                  style="width: 200px;"
                >
                  <template #prefix>
                    <el-icon><Search /></el-icon>
                  </template>
                </el-input>
              </div>
              <div class="panel-content">
                <el-scrollbar height="100%">
                  <el-tree
                    ref="testCaseTreeRef"
                    v-loading="testCasesLoading || suiteCasesLoading"
                    :data="testCaseTree"
                    :props="{ label: 'name', children: 'children' }"
                    :filter-node-method="filterTestCaseNode"
                    node-key="key"
                    show-checkbox
                    default-expand-all
                    check-on-click-node
                    :empty-text="$t('uiAutomation.common.noData')"
                    @check="syncSelectedTestCases"
                  >
                    <template #default="{ data }">
                      <span class="tree-node-label">
                        <el-icon><Folder v-if="data.type === 'folder'" /><Document v-else /></el-icon>
                        <el-tooltip :content="data.name" placement="top" :show-after="300">
                          <span class="tree-node-name">{{ data.name }}</span>
                        </el-tooltip>
                        <template v-if="data.type === 'testCase'">
                          <el-tag size="small" :type="getPriorityTag(data.priority)">
                            {{ getPriorityText(data.priority) }}
                          </el-tag>
                          <el-tag size="small" :type="getCaseStatusTag(data.status)">
                            {{ getCaseStatusText(data.status) }}
                          </el-tag>
                        </template>
                      </span>
                    </template>
                  </el-tree>
                </el-scrollbar>
              </div>
            </div>

            <div class="selector-panel">
              <div class="panel-header selected-panel-header">
                <h4>{{ $t('uiAutomation.suite.selectedCases') }} ({{ selectedTestCases.length }})</h4>
                <div class="panel-actions">
                  <el-button text type="danger" :icon="Delete" :disabled="saving || draggingSelectedCases || !selectedTestCases.length" @click="clearSelectedTestCases">
                    {{ $t('uiAutomation.suite.clearSelected') }}
                  </el-button>
                  <el-button text type="warning" :icon="Minus" :disabled="saving || draggingSelectedCases || !checkedSelectedTestCases.length" @click="removeCheckedTestCases">
                    {{ $t('uiAutomation.suite.removeChecked') }}
                  </el-button>
                </div>
              </div>
              <div class="panel-content selected-cases-content" v-loading="suiteCasesLoading">
                <el-scrollbar height="100%">
                  <!-- tbody 交给 draggable 管理，Vue 数组顺序就是套件保存与执行顺序。 -->
                  <table class="selected-cases-table" :aria-label="$t('uiAutomation.suite.selectedCases')">
                    <colgroup>
                      <col style="width: 30px" />
                      <col />
                      <col style="width: 48px" />
                      <col style="width: 28px" />
                    </colgroup>
                    <thead>
                      <tr>
                        <th>
                          <el-checkbox
                            size="small"
                            :model-value="allSelectedCasesChecked"
                            :indeterminate="someSelectedCasesChecked"
                            :disabled="saving || !selectedTestCases.length"
                            :aria-label="$t('uiAutomation.suite.selectAllCases')"
                            @change="toggleAllSelectedCases"
                          />
                        </th>
                        <th>{{ $t('uiAutomation.suite.caseName') }}</th>
                        <th class="selected-case-priority">{{ $t('uiAutomation.suite.priority') }}</th>
                        <th class="selected-case-drag-cell" :aria-label="$t('uiAutomation.suite.dragToSort')" />
                      </tr>
                    </thead>
                    <draggable
                      v-model="selectedTestCases"
                      tag="tbody"
                      item-key="id"
                      handle=".selected-case-drag-handle"
                      :animation="160"
                      :disabled="saving || suiteCasesLoading || testCasesLoading"
                      ghost-class="selected-case-drag-ghost"
                      :scroll-sensitivity="55"
                      :scroll-speed="12"
                      @start="draggingSelectedCases = true"
                      @end="draggingSelectedCases = false"
                    >
                      <template #item="{ element: row }">
                        <tr :data-case-id="row.id" @click="toggleSelectedCaseCheck(row)">
                          <td @click.stop>
                            <el-checkbox
                              size="small"
                              :model-value="checkedSelectedCaseIds.has(row.id)"
                              :disabled="saving"
                              :aria-label="row.name"
                              @change="toggleSelectedCaseCheck(row)"
                            />
                          </td>
                          <td>
                            <el-tooltip :content="row.name" placement="top" :show-after="300" :disabled="draggingSelectedCases">
                              <span class="selected-case-name">{{ row.name }}</span>
                            </el-tooltip>
                          </td>
                          <td class="selected-case-priority">
                            <el-tag size="small" :type="getPriorityTag(row.priority)">{{ getPriorityText(row.priority) }}</el-tag>
                          </td>
                          <!-- 拖拽手柄置于末列，与名称和优先级信息分开。 -->
                          <td class="selected-case-drag-cell">
                            <button
                              type="button"
                              class="selected-case-drag-handle"
                              :disabled="saving || suiteCasesLoading || testCasesLoading"
                              :title="$t('uiAutomation.suite.dragToSort')"
                              :aria-label="$t('uiAutomation.suite.dragToSort')"
                              @click.stop
                            ><el-icon><Rank /></el-icon></button>
                          </td>
                        </tr>
                      </template>
                    </draggable>
                  </table>
                  <el-empty v-if="!selectedTestCases.length" :description="$t('uiAutomation.common.noData')" :image-size="60" />
                </el-scrollbar>
              </div>
            </div>
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <span class="dialog-footer">
          <el-button @click="cancelCreate">{{ $t('uiAutomation.common.cancel') }}</el-button>
          <el-button type="primary" @click="handleCreate" :disabled="testCasesLoading || suiteCasesLoading || draggingSelectedCases" :loading="saving">{{ $t('uiAutomation.common.confirm') }}</el-button>
        </span>
      </template>
    </el-dialog>

    <!-- 运行配置对话框 -->
    <el-button v-if="remoteSessionId" @click="openRemoteDesktop(remoteSessionId)">{{ t('uiAutomation.remote.latestView') }}</el-button>
    <el-dialog v-model="showRunDialog" :title="$t('uiAutomation.suite.runConfig')" width="600px" :close-on-click-modal="false">
      <el-form :model="runConfig" label-width="120px">
        <el-form-item :label="$t('uiAutomation.suite.testEngine')">
          <el-select v-model="runConfig.engine" :placeholder="$t('uiAutomation.suite.testEngine')">
            <el-option label="Playwright" value="playwright" />
            <el-option label="Selenium" value="selenium" />
          </el-select>
        </el-form-item>
        <el-form-item :label="$t('uiAutomation.suite.browser')">
          <el-select v-model="runConfig.browser" :placeholder="$t('uiAutomation.suite.browser')">
            <el-option label="Chrome" value="chrome" />
            <el-option label="Firefox" value="firefox" />
            <el-option label="Safari" value="safari" />
            <el-option label="Edge" value="edge" />
          </el-select>
        </el-form-item>
        <!-- 套件运行使用同一个初始登录态，登录态步骤仍由用例自身控制。 -->
        <el-form-item v-if="runConfig.engine === 'playwright'" :label="$t('uiAutomation.storageState.label')">
          <el-select v-model="runConfig.storage_state_id" :placeholder="$t('uiAutomation.suite.noLoginState')" clearable>
            <el-option v-for="state in storageStates" :key="state.id" :label="state.name" :value="state.id">
              <template #default>
                <span class="storage-state-option-name">{{ state.name }}</span>
                <span class="storage-state-option-note">{{ state.note || '' }}</span>
              </template>
            </el-option>
          </el-select>
        </el-form-item>
        <el-form-item :label="$t('uiAutomation.suite.executionMode')">
          <el-radio-group v-model="runConfig.headless">
            <el-radio :label="false">{{ $t('uiAutomation.suite.headedMode') }}</el-radio>
            <el-radio :label="true">{{ $t('uiAutomation.suite.headlessMode') }}</el-radio>
          </el-radio-group>
        </el-form-item>
      </el-form>
      <template #footer>
        <span class="dialog-footer">
          <el-button @click="showRunDialog = false">{{ $t('uiAutomation.common.cancel') }}</el-button>
          <el-button
            type="primary"
            @click="confirmRunSuite"
            :loading="running"
          >
            {{ $t('uiAutomation.suite.startExecution') }}
          </el-button>
        </span>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, reactive, computed, nextTick, onMounted, onBeforeUnmount, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import draggable from 'vuedraggable'
import {
  Plus, Search, Edit, Delete, VideoPlay, Folder, Document,
  Rank, Minus
} from '@element-plus/icons-vue'
import {
  getUiProjects,
  getTestSuites,
  createTestSuite,
  updateTestSuite,
  deleteTestSuite,
  getTestCaseTree,
  getTestSuiteTestCases,
  addTestCaseToTestSuite,
  removeTestCaseFromTestSuite,
  runTestSuite,
  getStorageStates
} from '@/api/ui_automation'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import { getPreferredProjectId, useRememberedProject } from '@/utils/projectSelection'
import { closeReservedUiRemoteWindow, loadUiRemoteCapabilities, openUiRemoteSession, reserveUiRemoteWindow } from '@/utils/ui-automation'

const { t } = useI18n()
const router = useRouter()

// 响应式数据
const projects = ref([])
const projectId = ref('')
useRememberedProject(projectId, projects)
const suites = ref([])
const loading = ref(true)
const searchText = ref('')
const total = ref(0)
const pagination = reactive({
  currentPage: 1,
  pageSize: 20
})

// 对话框控制
const showCreateDialog = ref(false)
const showRunDialog = ref(false)
const isEditing = ref(false)
const currentSuiteId = ref(null)
const saving = ref(false)
const running = ref(false)
const remoteSessionId = ref(null)
const openRemoteDesktop = (id, target = null) => openUiRemoteSession(router, id, target)
const onRemoteFinished = event => {
  if (event.origin !== window.location.origin || event.data?.type !== 'testhub-ui-remote-finished') return
  if (String(event.data.sessionId) !== String(remoteSessionId.value)) return
  remoteSessionId.value = null
  loadSuites()
  if (event.data.session?.execution_status === 'SUCCESS') ElMessage.success(t('uiAutomation.suite.messages.executeSuccess'))
  else if (event.data.session?.error) ElMessage.error(event.data.session.error)
}
window.addEventListener('message', onRemoteFinished)
onBeforeUnmount(() => window.removeEventListener('message', onRemoteFinished))

// 表单数据
const createForm = reactive({
  name: '',
  description: ''
})

// 表单验证规则 - 使用 computed 实现动态国际化
const formRules = computed(() => ({
  name: [{ required: true, message: t('uiAutomation.suite.rules.nameRequired'), trigger: 'blur' }]
}))

// 测试用例相关
// 服务端已返回目录和用例混合树，节点 key 与业务 id 分开使用。
const testCaseTree = ref([])
let testCaseTreeRequestId = 0
const testCasesLoading = ref(false)
const suiteCasesLoading = ref(false)
let suiteEditorRequestId = 0
const selectedTestCases = ref([])
const testCaseSearchText = ref('')
const testCaseTreeRef = ref(null)
const checkedSelectedTestCases = ref([])
const draggingSelectedCases = ref(false)
// 用业务 ID 维护勾选状态，拖动换位不会改变所选行。
const checkedSelectedCaseIds = computed(() => new Set(checkedSelectedTestCases.value.map(row => row.id)))
const allSelectedCasesChecked = computed(() => selectedTestCases.value.length > 0 &&
  selectedTestCases.value.every(row => checkedSelectedCaseIds.value.has(row.id)))
const someSelectedCasesChecked = computed(() => !allSelectedCasesChecked.value &&
  selectedTestCases.value.some(row => checkedSelectedCaseIds.value.has(row.id)))

// 运行配置
const runConfig = reactive({
  engine: 'playwright',
  browser: 'chrome',
  headless: true,
  storage_state_id: null
})
const storageStates = ref([])
const currentRunningSuite = ref(null)

const filterTestCaseNode = (query, data) => {
  if (!query || data.type === 'folder') return true
  return data.name.toLowerCase().includes(query.toLowerCase())
}

watch(testCaseSearchText, value => testCaseTreeRef.value?.filter(value))

// 加载项目列表
const loadProjects = async () => {
  try {
    const response = await getUiProjects({ page_size: 100 })
    projects.value = response.data.results || response.data
  } catch (error) {
    console.error('获取项目列表失败:', error)
    ElMessage.error(t('uiAutomation.project.messages.loadFailed'))
  }
}

// 加载测试套件列表
const loadSuites = async () => {
  if (!projectId.value) {
    suites.value = []
    total.value = 0
    loading.value = false
    return
  }

  loading.value = true
  try {
    const response = await getTestSuites({
      project: projectId.value,
      page: pagination.currentPage,
      page_size: pagination.pageSize,
      search: searchText.value
    })

    if (response.data.results) {
      suites.value = response.data.results
      total.value = response.data.count || 0
    } else {
      suites.value = response.data
      total.value = response.data.length
    }
  } catch (error) {
    console.error('获取测试套件列表失败:', error)
    ElMessage.error(t('uiAutomation.suite.messages.loadFailed'))
  } finally {
    loading.value = false
  }
}

// 加载可用测试用例
const loadAvailableTestCases = async () => {
  const requestId = ++testCaseTreeRequestId
  const project = projectId.value
  testCaseTree.value = []
  if (!project) return

  testCasesLoading.value = true
  try {
    const { data } = await getTestCaseTree({ project })
    if (requestId !== testCaseTreeRequestId || project !== projectId.value) return
    testCaseTree.value = data
    await nextTick()
    testCaseTreeRef.value?.filter(testCaseSearchText.value)
  } catch (error) {
    if (requestId !== testCaseTreeRequestId || project !== projectId.value) return
    console.error('获取测试用例列表失败:', error)
    ElMessage.error(t('uiAutomation.suite.messages.loadCasesFailed'))
  } finally {
    if (requestId === testCaseTreeRequestId) testCasesLoading.value = false
  }
}

// 项目切换
const onProjectChange = async () => {
  pagination.currentPage = 1
  await loadSuites()
}

// 搜索处理
const handleSearch = async () => {
  pagination.currentPage = 1
  await loadSuites()
}

// 分页处理
const handleSizeChange = async () => {
  pagination.currentPage = 1
  await loadSuites()
}

const handleCurrentChange = async () => {
  await loadSuites()
}

// 新增套件
const handleCreate = async () => {
  if (saving.value || draggingSelectedCases.value) return
  if (!createForm.name) {
    ElMessage.warning(t('uiAutomation.suite.messages.inputName'))
    return
  }

  if (!projectId.value) {
    ElMessage.warning(t('uiAutomation.suite.messages.selectProject'))
    return
  }

  // 固定本次提交的顺序，保存过程中的异步请求不能读到另一份正在变化的列表。
  const selectedCaseIds = selectedTestCases.value.map(testCase => testCase.id)
  saving.value = true
  try {
    const suiteData = {
      project: projectId.value,
      name: createForm.name,
      description: createForm.description
    }

    let suiteId
    if (isEditing.value) {
      // 更新套件
      await updateTestSuite(currentSuiteId.value, suiteData)
      suiteId = currentSuiteId.value
    } else {
      // 创建套件
      const response = await createTestSuite(suiteData)
      suiteId = response.data.id
    }

    // 保存测试用例关联
    // 编辑时即使已选用例为空，也需要清除旧关联。
    if (isEditing.value) {
      const existingTestCases = await getTestSuiteTestCases(suiteId)
      for (const tc of existingTestCases.data) {
        await removeTestCaseFromTestSuite(suiteId, tc.test_case.id)
      }
    }

    // 添加新的关联
    for (let i = 0; i < selectedCaseIds.length; i++) {
      await addTestCaseToTestSuite(suiteId, {
        test_case_id: selectedCaseIds[i],
        order: i
      })
    }

    ElMessage.success(t(isEditing.value ? 'uiAutomation.suite.messages.updateSuccess' : 'uiAutomation.suite.messages.createSuccess'))
    showCreateDialog.value = false
    await loadSuites()
    resetForm()
  } catch (error) {
    console.error('保存测试套件失败:', error)
    ElMessage.error(t('uiAutomation.suite.messages.saveFailed'))
  } finally {
    saving.value = false
  }
}

// 编辑套件
const editSuite = async (id) => {
  let requestId
  try {
    // 加载套件详情
    const suites_data = suites.value.find(s => s.id === id)
    if (!suites_data) return

    resetForm()
    requestId = suiteEditorRequestId
    currentSuiteId.value = id
    isEditing.value = true
    createForm.name = suites_data.name
    createForm.description = suites_data.description
    showCreateDialog.value = true
    suiteCasesLoading.value = true

    // 两侧数据独立请求，先打开弹窗显示各自的加载状态。
    await Promise.all([
      getTestSuiteTestCases(id).then(response => {
        if (requestId === suiteEditorRequestId) {
          selectedTestCases.value = [...response.data].sort((a, b) => a.order - b.order).map(item => item.test_case)
        }
      }).finally(() => {
        if (requestId === suiteEditorRequestId) suiteCasesLoading.value = false
      }),
      loadAvailableTestCases()
    ])
    if (requestId !== suiteEditorRequestId || !showCreateDialog.value) return
    await nextTick()
    testCaseTreeRef.value?.setCheckedKeys(selectedTestCases.value.map(testCase => `case:${testCase.id}`))
  } catch (error) {
    if (requestId !== suiteEditorRequestId) return
    showCreateDialog.value = false
    console.error('加载套件详情失败:', error)
    ElMessage.error(t('uiAutomation.suite.messages.loadDetailFailed'))
  }
}

// 删除套件
const deleteSuite = async (id) => {
  try {
    await ElMessageBox.confirm(t('uiAutomation.suite.messages.deleteConfirm'), t('uiAutomation.messages.confirm.tip'), {
      confirmButtonText: t('uiAutomation.common.confirm'),
      cancelButtonText: t('uiAutomation.common.cancel'),
      type: 'warning'
    })

    await deleteTestSuite(id)
    ElMessage.success(t('uiAutomation.suite.messages.deleteSuccess'))
    await loadSuites()
  } catch (error) {
    if (error !== 'cancel') {
      console.error('删除测试套件失败:', error)
      ElMessage.error(t('uiAutomation.suite.messages.deleteFailed'))
    }
  }
}

// 运行套件
const runSuite = async (suite) => {
  // 检查是否包含测试用例
  if (!suite.test_case_count || suite.test_case_count === 0) {
    ElMessage.warning(t('uiAutomation.suite.messages.noCases'))
    return
  }

  currentRunningSuite.value = suite
  // 每次打开运行对话框都重新按套件项目加载登录态。
  runConfig.storage_state_id = null
  runConfig.headless = true
  try {
    const response = await getStorageStates({ project: suite.project, page_size: 200 })
    storageStates.value = response.data.results || response.data
  } catch { storageStates.value = [] }
  showRunDialog.value = true
}

// 确认运行套件
const confirmRunSuite = async () => {
  running.value = true
  const needsRemoteView = !runConfig.headless && !(runConfig.engine === 'selenium' && runConfig.browser === 'safari')
  const reservedRemoteWindow = needsRemoteView ? reserveUiRemoteWindow(t('uiAutomation.remote.preparing')) : null
  try {
    const requestData = {
      use_ai: false,
      engine: runConfig.engine,
      browser: runConfig.browser,
      headless: runConfig.headless,
      storage_state_id: runConfig.engine === 'playwright' ? runConfig.storage_state_id : null
    }

    const response = await runTestSuite(currentRunningSuite.value.id, requestData)
    if (response.data.remote_session_id) {
      remoteSessionId.value = response.data.remote_session_id
      openRemoteDesktop(remoteSessionId.value, reservedRemoteWindow)
    } else {
      closeReservedUiRemoteWindow(reservedRemoteWindow)
    }

    ElMessage.success(t('uiAutomation.suite.messages.startSuccess'))
    showRunDialog.value = false

    // 立即刷新一次以显示"运行中"状态
    await loadSuites()

    // 开始轮询检查执行状态
    if (!response.data.remote_session_id) pollSuiteStatus(currentRunningSuite.value.id)
  } catch (error) {
    closeReservedUiRemoteWindow(reservedRemoteWindow)
    console.error('执行测试套件失败:', error)
    // 如果后端返回了错误消息，显示具体错误
    const errorMsg = error.response?.data?.error || t('uiAutomation.suite.messages.executeFailed')
    ElMessage.error(errorMsg)
  } finally {
    running.value = false
  }
}

// 轮询检查套件执行状态
const pollSuiteStatus = (suiteId) => {
  let pollCount = 0
  const maxPolls = 120 // 最多轮询2分钟（每秒一次）

  const pollInterval = setInterval(async () => {
    pollCount++

    try {
      // 重新加载套件列表
      await loadSuites()

      // 查找当前套件的状态
      const currentSuite = suites.value.find(s => s.id === suiteId)

      if (currentSuite && currentSuite.execution_status !== 'running') {
        // 执行完成，停止轮询
        clearInterval(pollInterval)

        // 根据状态显示消息
        if (currentSuite.execution_status === 'passed') {
          ElMessage.success(`${t('uiAutomation.suite.messages.executionComplete')}: ${t('uiAutomation.suite.messages.allPassed')} (${currentSuite.passed_count}/${currentSuite.passed_count + currentSuite.failed_count})`)
        } else if (currentSuite.execution_status === 'failed') {
          ElMessage.warning(`${t('uiAutomation.suite.messages.executionComplete')}: ${t('uiAutomation.suite.messages.partialFailed')} (${t('uiAutomation.suite.messages.passed')}: ${currentSuite.passed_count}, ${t('uiAutomation.status.failed')}: ${currentSuite.failed_count})`)
        }
      }

      // 超过最大轮询次数，停止轮询
      if (pollCount >= maxPolls) {
        clearInterval(pollInterval)
        ElMessage.info(t('uiAutomation.suite.messages.longExecution'))
      }
    } catch (error) {
      console.error('轮询套件状态失败:', error)
      // 发生错误时停止轮询
      clearInterval(pollInterval)
    }
  }, 3000) // 每3秒轮询一次
}

// 树形勾选直接更新已选用例，同时保留原有执行顺序。
const syncSelectedTestCases = () => {
  if (saving.value || draggingSelectedCases.value) return
  const checkedCases = (testCaseTreeRef.value?.getCheckedNodes(true, false) || [])
    .filter(node => node.type === 'testCase')
  const checkedIds = new Set(checkedCases.map(testCase => String(testCase.id)))
  const updatedCases = selectedTestCases.value.filter(testCase => checkedIds.has(String(testCase.id)))
  const updatedIds = new Set(updatedCases.map(testCase => String(testCase.id)))

  checkedCases.forEach(testCase => {
    if (!updatedIds.has(String(testCase.id))) {
      updatedCases.push(testCase)
      updatedIds.add(String(testCase.id))
    }
  })
  selectedTestCases.value = updatedCases
  checkedSelectedTestCases.value = checkedSelectedTestCases.value.filter(row => checkedIds.has(String(row.id)))
}

const clearSelectedChecks = () => {
  checkedSelectedTestCases.value = []
}

const clearSelectedTestCases = () => {
  selectedTestCases.value = []
  clearSelectedChecks()
  testCaseTreeRef.value?.setCheckedKeys([])
}

const removeCheckedTestCases = () => {
  const checkedIds = new Set(checkedSelectedTestCases.value.map(tc => tc.id))
  selectedTestCases.value = selectedTestCases.value.filter(tc => !checkedIds.has(tc.id))
  clearSelectedChecks()
  testCaseTreeRef.value?.setCheckedKeys(selectedTestCases.value.map(testCase => `case:${testCase.id}`))
}

const toggleSelectedCaseCheck = row => {
  if (saving.value || draggingSelectedCases.value) return
  checkedSelectedTestCases.value = checkedSelectedCaseIds.value.has(row.id)
    ? checkedSelectedTestCases.value.filter(item => item.id !== row.id)
    : [...checkedSelectedTestCases.value, row]
}

const toggleAllSelectedCases = checked => {
  if (saving.value || draggingSelectedCases.value) return
  checkedSelectedTestCases.value = checked ? [...selectedTestCases.value] : []
}

// 重置表单
const resetForm = () => {
  suiteEditorRequestId += 1
  draggingSelectedCases.value = false
  suiteCasesLoading.value = false
  clearSelectedChecks()
  createForm.name = ''
  createForm.description = ''
  selectedTestCases.value = []
  testCaseSearchText.value = ''
  testCaseTreeRef.value?.setCheckedKeys([])
  isEditing.value = false
  currentSuiteId.value = null
}

// 取消创建
const cancelCreate = () => {
  showCreateDialog.value = false
  resetForm()
}

// 新增套件按钮点击
const handleCreateButtonClick = async () => {
  resetForm()
  await loadAvailableTestCases()
  showCreateDialog.value = true
  await nextTick()
  testCaseTreeRef.value?.setCheckedKeys([])
}

// 辅助方法
const formatDate = (row, column, cellValue) => {
  if (!cellValue) return ''
  return new Date(cellValue).toLocaleString()
}

const getExecutionStatusTag = (status) => {
  const statusMap = {
    'not_run': 'info',
    'passed': 'success',
    'failed': 'danger',
    'running': 'warning'
  }
  return statusMap[status] || 'info'
}

const getExecutionStatusText = (status) => {
  const statusKey = {
    'not_run': 'notRun',
    'passed': 'passed',
    'failed': 'failed',
    'running': 'running'
  }[status]
  return statusKey ? t(`uiAutomation.status.${statusKey}`) : t('uiAutomation.status.unknown')
}

const getPriorityTag = (priority) => {
  const priorityMap = {
    'high': 'danger',
    'medium': 'warning',
    'low': 'info'
  }
  return priorityMap[priority] || 'info'
}

const getPriorityText = (priority) => {
  const priorityKey = {
    'high': 'high',
    'medium': 'medium',
    'low': 'low'
  }[priority]
  return priorityKey ? t(`uiAutomation.priority.${priorityKey}`) : t('uiAutomation.status.unknown')
}

const getCaseStatusTag = (status) => {
  const statusMap = {
    'draft': 'info',
    'ready': 'primary',
    'running': 'warning',
    'passed': 'success',
    'failed': 'danger'
  }
  return statusMap[status] || 'info'
}

const getCaseStatusText = (status) => {
  const statusKey = {
    'draft': 'draft',
    'ready': 'ready',
    'running': 'running',
    'passed': 'passed',
    'failed': 'failed'
  }[status]
  return statusKey ? t(`uiAutomation.status.${statusKey}`) : t('uiAutomation.status.unknown')
}

// 监听新增套件按钮
const originalShowCreateDialog = showCreateDialog
onMounted(async () => {
  // 登录后预加载可选远程能力，不阻塞套件列表。
  void loadUiRemoteCapabilities()
  await loadProjects()
  if (projects.value.length > 0) {
    projectId.value = getPreferredProjectId(projects.value, projects.value[0].id)
  }
  await loadSuites()
})

// 监听对话框打开事件
const openCreateDialog = async () => {
  if (!isEditing.value) {
    await loadAvailableTestCases()
  }
}

// 修改新增套件按钮点击事件
const handleNewSuite = async () => {
  resetForm()
  showCreateDialog.value = true
  await loadAvailableTestCases()
  await nextTick()
  testCaseTreeRef.value?.setCheckedKeys([])
}
</script>

<style scoped lang="scss">
.page-container {
  min-height: 100vh;
}

.suite-header-actions {
  display: flex;
  align-items: center;
  gap: 15px;
  margin-left: auto;
}

.project-select {
  width: 200px;
}

// 与脚本列表一致：文字按钮 + 紧凑间距，避免每行三个实心按钮挤占宽度。
.row-actions {
  display: flex;
  align-items: center;
  flex-wrap: nowrap;
  gap: 2px;
  white-space: nowrap;
}

.row-actions :deep(.el-button) {
  margin: 0;
  padding: 0 4px;
}

// 限制整个弹窗的高度（包含表单和底部按钮），滚动仅发生在左右用例列表中。
:global(.suite-editor-dialog) {
  display: flex;
  flex-direction: column;
  height: min(80vh, 760px);
  max-height: calc(100dvh - 32px);
  overflow: hidden;
}

:global(.suite-editor-overlay .el-overlay-dialog) {
  overflow: hidden;
}

:global(.suite-editor-dialog .el-dialog__header),
:global(.suite-editor-dialog .el-dialog__footer) {
  flex: 0 0 auto;
}

:global(.suite-editor-dialog .el-dialog__body) {
  flex: 1;
  min-height: 0;
  overflow: hidden;
}

.suite-editor-form {
  display: flex;
  flex-direction: column;
  height: 100%;
}

.suite-editor-form > :deep(.el-form-item) {
  flex: 0 0 auto;
}

// 选择区占用表单的剩余空间，逐层允许收缩，避免树或表格将弹窗撑出视口。
.suite-editor-form > .suite-cases-form-item {
  flex: 1;
  min-height: 0;
  margin-bottom: 0;
}

.suite-cases-form-item :deep(.el-form-item__content) {
  min-height: 0;
  flex-wrap: nowrap;
  align-items: stretch;
}

// 测试用例选择器样式
.test-case-selector {
  display: flex;
  gap: 16px;
  width: 100%;
  height: 100%;
  min-height: 0;
}

.selector-panel {
  flex: 1;
  min-width: 0;
  border: 1px solid #dcdfe6;
  border-radius: 4px;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.panel-header {
  flex: 0 0 auto;
  background: #f5f7fa;
  padding: 8px 12px;
  border-bottom: 1px solid #dcdfe6;
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;

  h4 {
    margin: 0;
    font-size: 14px;
    color: #303133;
  }
}

.selected-panel-header {
  flex-wrap: nowrap;

  h4 {
    flex: 0 0 auto;
    white-space: nowrap;
  }
}

.panel-actions {
  display: flex;
  flex-wrap: wrap;
  padding: 4px 10px;
  background: #f5f7fa;
  border-bottom: 1px solid #dcdfe6;
}

.selected-panel-header .panel-actions {
  flex: 1;
  justify-content: flex-end;
  flex-wrap: nowrap;
  gap: 4px;
  min-width: 0;
  padding: 0;
  background: transparent;
  border: 0;
}

.selected-panel-header .panel-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

.panel-content {
  flex: 1;
  overflow: hidden;
  padding: 8px;
  min-height: 0;
}

.panel-content :deep(.el-scrollbar),
.panel-content :deep(.el-table) {
  height: 100%;
}

.selected-cases-content :deep(.el-scrollbar__view) {
  // 自定义滚动条覆盖在内容上方，预留内侧空隙以避开末列拖拽手柄。
  box-sizing: border-box;
  padding-right: 14px;
}

.selector-panel :deep(.el-table th.el-table__cell) {
  padding: 6px 0;
}

.tree-node-label {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  min-width: 0;
}

.tree-node-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tree-node-label :deep(.el-tag) {
  flex: 0 0 auto;
}

.selected-cases-table {
  width: 100%;
  table-layout: fixed;
  border-collapse: separate;
  border-spacing: 0;
  font-size: 12px;
  // 避免继承表单的 32px 行高，复选框与手柄不会额外撑高列表。
  line-height: 23px;
  color: var(--el-text-color-regular);

  th, td {
    padding: 4px 5px;
    border-bottom: 1px solid var(--el-border-color-lighter);
    text-align: left;
    vertical-align: middle;
  }

  th {
    position: sticky;
    top: 0;
    z-index: 1;
    color: var(--el-text-color-secondary);
    background: var(--el-bg-color);
  }

  tbody tr {
    height: 40px;
    cursor: pointer;
  }

  tbody tr:hover {
    background: var(--el-fill-color-light);
  }

  .selected-case-priority,
  .selected-case-drag-cell {
    padding-right: 4px;
    padding-left: 4px;
    text-align: center;
    white-space: nowrap;
  }

  :deep(.el-checkbox) {
    height: 24px;
    vertical-align: middle;
  }
}

.selected-case-name {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.selected-case-drag-handle {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  padding: 0;
  border: 0;
  font-size: 12px;
  line-height: 1;
  vertical-align: middle;
  background: transparent;
  color: var(--el-text-color-secondary);
  cursor: grab;
  touch-action: none;

  &:active { cursor: grabbing; }
  &:disabled { cursor: not-allowed; opacity: 0.4; }
}

.selected-case-drag-ghost {
  background: var(--el-color-primary-light-9);
  opacity: 0.5;
}

:deep(.el-table__row) {
  cursor: pointer;

  &:hover {
    background-color: #f5f7fa;
  }
}

.mode-description {
  margin-top: 8px;

  .description-text {
    font-size: 12px;
    color: #909399;
    line-height: 1.5;
  }
}

.storage-state-option-note {
  display: inline-block;
  width: 50%;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  text-align: right;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.storage-state-option-name {
  display: inline-block;
  width: 50%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

</style>
