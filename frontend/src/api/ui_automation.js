import request, { fetchAllPages } from '@/utils/api'
import { useUserStore } from '@/stores/user'

// 仪表盘相关API
export function getDashboardStats() {
  return request({
    url: '/ui-automation/dashboard/stats/',
    method: 'get'
  })
}

// UI项目相关API

// 获取UI项目列表
export function getUiProjects(params) {
  return request({
    url: '/ui-automation/projects/',
    method: 'get',
    params
  })
}

const PROJECT_OPTIONS_MAX_AGE = 60_000
let projectOptions = null

export function invalidateUiProjectOptions() {
  projectOptions = null
}

export function invalidateUiProjectOptionsOnSuccess(response) {
  invalidateUiProjectOptions()
  return response
}

// 项目选择器共用同一登录用户的完整列表和进行中的请求。
export function getUiProjectOptions() {
  const userStore = useUserStore()
  const userId = userStore.user?.id
  if (userId == null) return fetchAllPages(getUiProjects)
  if (projectOptions?.userId === userId && projectOptions.expiresAt > Date.now()) {
    return projectOptions.promise
  }

  const entry = { userId, expiresAt: Infinity }
  entry.promise = fetchAllPages(getUiProjects).then(projects => {
    if (userStore.user?.id !== userId) return []
    // 写入完成后作废旧响应；等待中的选择器改用同一份新列表。
    if (projectOptions !== entry) return getUiProjectOptions()
    entry.expiresAt = Date.now() + PROJECT_OPTIONS_MAX_AGE
    return projects
  }, error => {
    if (projectOptions === entry) invalidateUiProjectOptions()
    throw error
  })
  projectOptions = entry
  return entry.promise
}

// 创建UI项目
export function createUiProject(data) {
  return request({
    url: '/ui-automation/projects/',
    method: 'post',
    data
  }).then(invalidateUiProjectOptionsOnSuccess)
}

// 获取UI项目详情
export function getUiProjectDetail(id) {
  return request({
    url: `/ui-automation/projects/${id}/`,
    method: 'get'
  })
}

// 更新UI项目
export function updateUiProject(id, data) {
  return request({
    url: `/ui-automation/projects/${id}/`,
    method: 'patch',
    data
  }).then(invalidateUiProjectOptionsOnSuccess)
}

// 删除UI项目
export function deleteUiProject(id) {
  return request({
    url: `/ui-automation/projects/${id}/`,
    method: 'delete'
  }).then(invalidateUiProjectOptionsOnSuccess)
}

// 定位策略相关API

// 获取定位策略列表
export function getLocatorStrategies(params) {
  return request({
    url: '/ui-automation/locator-strategies/',
    method: 'get',
    params
  })
}

// 创建定位策略
export function createLocatorStrategy(data) {
  return request({
    url: '/ui-automation/locator-strategies/',
    method: 'post',
    data
  })
}

// UI元素相关API

// 获取UI元素列表
export function getElements(params) {
  return request({
    url: '/ui-automation/elements/',
    method: 'get',
    params
  })
}

// 创建UI元素
export function createElement(data) {
  return request({
    url: '/ui-automation/elements/',
    method: 'post',
    data
  })
}

// 获取UI元素详情
export function getElementDetail(id, params) {
  return request({
    url: `/ui-automation/elements/${id}/`,
    method: 'get',
    params
  })
}

// 更新UI元素
export function updateElement(id, data) {
  return request({
    url: `/ui-automation/elements/${id}/`,
    method: 'patch',
    data
  })
}

// 删除UI元素
export function deleteElement(id) {
  return request({
    url: `/ui-automation/elements/${id}/`,
    method: 'delete'
  })
}

// ============ 登录态相关API：列表、上传、编辑、下载和删除均按项目范围调用。 ============

// 登录态创建使用 FormData 上传 JSON 文件，需覆盖全局 JSON 请求头。
export const createStorageState = data => request({
  url: '/ui-automation/storage-states/',
  method: 'post',
  data,
  headers: { 'Content-Type': 'multipart/form-data' }
})

// 手工编辑直接发送 JSON 内容，避免将浏览器 File 对象序列化成空对象。
export const createStorageStateFromContent = data => request({
  url: '/ui-automation/storage-states/',
  method: 'post',
  data
})
export const getStorageStates = params => request({ url: '/ui-automation/storage-states/', method: 'get', params })
export const updateStorageState = (id, data) => request({ url: `/ui-automation/storage-states/${id}/`, method: 'patch', data })
export const deleteStorageState = id => request({ url: `/ui-automation/storage-states/${id}/`, method: 'delete' })
export const downloadStorageState = id => request({ url: `/ui-automation/storage-states/${id}/download/`, method: 'get', responseType: 'blob' })
export const updateStorageStateContent = (id, content) => request({ url: `/ui-automation/storage-states/${id}/content/`, method: 'put', data: { content } })




// 测试脚本相关API

// 获取测试脚本列表
export function getTestScripts(params) {
  return request({
    url: '/ui-automation/test-scripts/',
    method: 'get',
    params
  })
}

// 创建测试脚本
export function createTestScript(data) {
  return request({
    url: '/ui-automation/test-scripts/',
    method: 'post',
    data
  })
}

// 获取测试脚本详情
export function getTestScriptDetail(id) {
  return request({
    url: `/ui-automation/test-scripts/${id}/`,
    method: 'get'
  })
}

// 更新测试脚本
export function updateTestScript(id, data) {
  return request({
    url: `/ui-automation/test-scripts/${id}/`,
    method: 'patch',
    data
  })
}

// 只反解析代码并匹配已有元素；实际保存由编辑器接口统一完成。
export function parseScriptSteps(id, content) {
  return request({ url: `/ui-automation/test-scripts/${id}/parse-steps/`, method: 'post', data: { content } })
}

// 一次保存脚本、结构化步骤及对应的元素关联。
export function saveScriptEditor(id, data) {
  return request({ url: `/ui-automation/test-scripts/${id}/editor/`, method: 'put', data })
}

// 根据当前步骤生成 Playwright Python 代码，不修改已保存脚本。
export function generateScriptCode(id, data) {
  return request({ url: `/ui-automation/test-scripts/${id}/generate-code/`, method: 'post', data })
}

// 将已保存的同步步骤转换为 UI 测试用例。
export function convertScriptToTestCase(id, data = {}) {
  return request({ url: `/ui-automation/test-scripts/${id}/to-test-case/`, method: 'post', data })
}

// 删除测试脚本
export function deleteTestScript(id) {
  return request({
    url: `/ui-automation/test-scripts/${id}/`,
    method: 'delete'
  })
}

// Playwright 录制与脚本回放
export function getRecordingCommand(data) {
  return request({
    url: '/ui-automation/test-scripts/recording-command/',
    method: 'post',
    data
  })
}

export function importRecordedScript(data) {
  return request({
    url: '/ui-automation/test-scripts/import/',
    method: 'post',
    data
  })
}

export function runRecordedScript(id, data) {
  return request({
    url: `/ui-automation/test-scripts/${id}/run/`,
    method: 'post',
    data,
    timeout: 15000
  })
}

export function runUnsavedRecordedScript(data) {
  return request({
    url: '/ui-automation/test-scripts/run-unsaved/',
    method: 'post',
    data,
    timeout: 15000
  })
}

export function getScriptExecutions(id, params) {
  return request({
    url: `/ui-automation/test-scripts/${id}/executions/`,
    method: 'get',
    params
  })
}

export function getTestExecutionLogs(id) {
  return request({
    url: `/ui-automation/test-executions/${id}/logs/`,
    method: 'get'
  })
}

export function abortTestScriptExecution(id) {
  return request({
    url: `/ui-automation/test-executions/${id}/abort/`,
    method: 'post'
  })
}

// 测试套件相关API

// 获取测试套件列表
export function getTestSuites(params) {
  return request({
    url: '/ui-automation/test-suites/',
    method: 'get',
    params
  })
}

// 创建测试套件
export function createTestSuite(data) {
  return request({
    url: '/ui-automation/test-suites/',
    method: 'post',
    data
  })
}

// 获取测试套件详情
export function getTestSuiteDetail(id) {
  return request({
    url: `/ui-automation/test-suites/${id}/`,
    method: 'get'
  })
}

// 更新测试套件
export function updateTestSuite(id, data) {
  return request({
    url: `/ui-automation/test-suites/${id}/`,
    method: 'patch',
    data
  })
}

// 删除测试套件
export function deleteTestSuite(id) {
  return request({
    url: `/ui-automation/test-suites/${id}/`,
    method: 'delete'
  })
}

// 获取测试套件中的测试用例
export function getTestSuiteTestCases(id) {
  return request({
    url: `/ui-automation/test-suites/${id}/test_cases/`,
    method: 'get'
  })
}

// 向测试套件添加测试用例
export function addTestCaseToTestSuite(id, data) {
  return request({
    url: `/ui-automation/test-suites/${id}/add_test_case/`,
    method: 'post',
    data
  })
}

// 按界面中的有序用例列表一次性同步套件关联，避免逐条删除和新增产生大量请求。
export function syncTestCasesToTestSuite(id, testCaseIds) {
  return request({
    url: `/ui-automation/test-suites/${id}/sync_test_cases/`,
    method: 'post',
    data: { test_case_ids: testCaseIds }
  })
}

// 从测试套件移除测试用例
export function removeTestCaseFromTestSuite(suiteId, testCaseId) {
  return request({
    url: `/ui-automation/test-suites/${suiteId}/remove_test_case/`,
    method: 'delete',
    data: { test_case_id: testCaseId }
  })
}

// 更新测试套件中测试用例的顺序
export function updateTestCaseOrder(suiteId, testCaseOrders) {
  return request({
    url: `/ui-automation/test-suites/${suiteId}/update_test_case_order/`,
    method: 'post',
    data: { test_case_orders: testCaseOrders }
  })
}

// 运行测试套件
export function runTestSuite(suiteId, data) {
  return request({
    url: `/ui-automation/test-suites/${suiteId}/run_suite/`,
    method: 'post',
    data,
    timeout: 600000  // 10分钟超时，因为套件可能包含多个测试用例
  })
}

// 测试执行相关API

// 获取测试执行列表
export function getTestExecutions(params) {
  return request({
    url: '/ui-automation/test-executions/',
    method: 'get',
    params
  })
}

// 创建测试执行
export function createTestExecution(data) {
  return request({
    url: '/ui-automation/test-executions/',
    method: 'post',
    data
  })
}

// 获取测试执行详情
export function getTestExecutionDetail(id) {
  return request({
    url: `/ui-automation/test-executions/${id}/`,
    method: 'get'
  })
}

// 删除测试执行记录
export function deleteTestExecution(id) {
  return request({
    url: `/ui-automation/test-executions/${id}/`,
    method: 'delete'
  })
}

// 运行测试执行
export function runTestExecution(id) {
  return request({
    url: `/ui-automation/test-executions/${id}/run/`,
    method: 'post'
  })
}

// 中止测试执行
export function abortTestExecution(id) {
  return request({
    url: `/ui-automation/test-executions/${id}/abort/`,
    method: 'post'
  })
}

// 测试环境相关API

// 获取测试环境列表
export function getTestEnvironments(params) {
  return request({
    url: '/ui-automation/test-environments/',
    method: 'get',
    params
  })
}

// 创建测试环境
export function createTestEnvironment(data) {
  return request({
    url: '/ui-automation/test-environments/',
    method: 'post',
    data
  })
}

// 获取测试环境详情
export function getTestEnvironmentDetail(id) {
  return request({
    url: `/ui-automation/test-environments/${id}/`,
    method: 'get'
  })
}

// 更新测试环境
export function updateTestEnvironment(id, data) {
  return request({
    url: `/ui-automation/test-environments/${id}/`,
    method: 'patch',
    data
  })
}

// 删除测试环境
export function deleteTestEnvironment(id) {
  return request({
    url: `/ui-automation/test-environments/${id}/`,
    method: 'delete'
  })
}

// 截图相关API

// 获取截图列表
export function getScreenshots(params) {
  return request({
    url: '/ui-automation/screenshots/',
    method: 'get',
    params
  })
}

// 创建截图
export function createScreenshot(data) {
  return request({
    url: '/ui-automation/screenshots/',
    method: 'post',
    data
  })
}

// 获取截图详情
export function getScreenshotDetail(id) {
  return request({
    url: `/ui-automation/screenshots/${id}/`,
    method: 'get'
  })
}

// 删除截图
export function deleteScreenshot(id) {
  return request({
    url: `/ui-automation/screenshots/${id}/`,
    method: 'delete'
  })
}

// ============ 新增功能API ============

// 元素分组相关API
export function getElementGroups(params) {
  return request({
    url: '/ui-automation/element-groups/',
    method: 'get',
    params
  })
}

export function createElementGroup(data) {
  return request({
    url: '/ui-automation/element-groups/',
    method: 'post',
    data
  })
}

export function getElementGroupDetail(id) {
  return request({
    url: `/ui-automation/element-groups/${id}/`,
    method: 'get'
  })
}

export function updateElementGroup(id, data) {
  return request({
    url: `/ui-automation/element-groups/${id}/`,
    method: 'patch',
    data
  })
}

export function deleteElementGroup(id) {
  return request({
    url: `/ui-automation/element-groups/${id}/`,
    method: 'delete'
  })
}

export function getElementGroupTree(params) {
  return request({
    url: '/ui-automation/element-groups/tree/',
    method: 'get',
    params
  })
}

// 元素增强功能API
export function validateElementLocator(id) {
  return request({
    url: `/ui-automation/elements/${id}/validate_locator/`,
    method: 'post'
  })
}

export function getElementUsages(id) {
  return request({
    url: `/ui-automation/elements/${id}/usages/`,
    method: 'get'
  })
}

// 获取元素树
export function getElementTree(params) {
  return request({
    url: '/ui-automation/elements/tree/',
    method: 'get',
    params
  })
}

// 进入页面后按项目一次加载主定位器，调用方负责当前页面的数据生命周期。
export function getProjectElementLocators(project) {
  return request({
    url: '/ui-automation/elements/locators/',
    method: 'get',
    params: { project }
  })
}

// 以节点 key 和相对位置移动页面或元素，由服务端同步归属和顺序。
export function moveElementTreeNode(data) {
  return request({
    url: '/ui-automation/elements/tree/move/',
    method: 'post',
    data
  })
}

export function addBackupLocator(id, data) {
  return request({
    url: `/ui-automation/elements/${id}/add_backup_locator/`,
    method: 'post',
    data
  })
}

export function generateElementSuggestions(id) {
  return request({
    url: `/ui-automation/elements/${id}/generate_suggestions/`,
    method: 'post'
  })
}

// 页面对象相关API
export function getPageObjects(params) {
  return request({
    url: '/ui-automation/page-objects/',
    method: 'get',
    params
  })
}

export function createPageObject(data) {
  return request({
    url: '/ui-automation/page-objects/',
    method: 'post',
    data
  })
}

export function getPageObjectDetail(id) {
  return request({
    url: `/ui-automation/page-objects/${id}/`,
    method: 'get'
  })
}

export function updatePageObject(id, data) {
  return request({
    url: `/ui-automation/page-objects/${id}/`,
    method: 'patch',
    data
  })
}

export function deletePageObject(id) {
  return request({
    url: `/ui-automation/page-objects/${id}/`,
    method: 'delete'
  })
}

export function generatePageObjectCode(id, data) {
  return request({
    url: `/ui-automation/page-objects/${id}/generate_code/`,
    method: 'post',
    data
  })
}

export function addElementToPageObject(id, data) {
  return request({
    url: `/ui-automation/page-objects/${id}/add_element/`,
    method: 'post',
    data
  })
}

export function getPageObjectElements(id) {
  return request({
    url: `/ui-automation/page-objects/${id}/elements/`,
    method: 'get'
  })
}

// 页面对象元素关联API
export function getPageObjectElementDetails(params) {
  return request({
    url: '/ui-automation/page-object-elements/',
    method: 'get',
    params
  })
}

export function createPageObjectElement(data) {
  return request({
    url: '/ui-automation/page-object-elements/',
    method: 'post',
    data
  })
}

export function updatePageObjectElement(id, data) {
  return request({
    url: `/ui-automation/page-object-elements/${id}/`,
    method: 'patch',
    data
  })
}

export function deletePageObjectElement(id) {
  return request({
    url: `/ui-automation/page-object-elements/${id}/`,
    method: 'delete'
  })
}

// 脚本步骤相关API，与后端路由注册的 steps 路径保持一致。
export function getScriptSteps(params) {
  return request({
    url: '/ui-automation/steps/',
    method: 'get',
    params
  })
}

export function createScriptStep(data) {
  return request({
    url: '/ui-automation/steps/',
    method: 'post',
    data
  })
}

export function batchCreateScriptSteps(data) {
  return request({
    url: '/ui-automation/steps/batch_create/',
    method: 'post',
    data
  })
}

export function updateScriptStep(id, data) {
  return request({
    url: `/ui-automation/steps/${id}/`,
    method: 'patch',
    data
  })
}

export function deleteScriptStep(id) {
  return request({
    url: `/ui-automation/steps/${id}/`,
    method: 'delete'
  })
}

// 脚本元素使用情况API
export function getScriptElementUsages(params) {
  return request({
    url: '/ui-automation/script-element-usages/',
    method: 'get',
    params
  })
}

export function analyzeScriptElements(data) {
  return request({
    url: '/ui-automation/script-element-usages/analyze_script/',
    method: 'post',
    data
  })
}

export function createScriptElementUsage(data) {
  return request({
    url: '/ui-automation/script-element-usages/',
    method: 'post',
    data
  })
}

export function updateScriptElementUsage(id, data) {
  return request({
    url: `/ui-automation/script-element-usages/${id}/`,
    method: 'patch',
    data
  })
}

export function deleteScriptElementUsage(id) {
  return request({
    url: `/ui-automation/script-element-usages/${id}/`,
    method: 'delete'
  })
}

// 测试用例相关API

// 获取测试用例列表
export function getTestCases(params) {
  return request({
    url: '/ui-automation/test-cases/',
    method: 'get',
    params
  })
}

// 获取用例树
export function getTestCaseTree(params, { signal } = {}) {
  return request({
    url: '/ui-automation/test-cases/tree/',
    method: 'get',
    params,
    signal
  })
}

// 一次请求同时保存树节点的归属目录和插入位置。
export function moveTestCaseTreeNode(data) {
  return request({
    url: '/ui-automation/test-cases/tree/move/',
    method: 'post',
    data
  })
}

// 获取 UI 测试用例文件夹列表
export function getTestCaseFolders(params) {
  return request({
    url: '/ui-automation/test-case-folders/',
    method: 'get',
    params
  })
}

// 创建 UI 测试用例文件夹
export function createTestCaseFolder(data) {
  return request({
    url: '/ui-automation/test-case-folders/',
    method: 'post',
    data
  })
}

// 更新 UI 测试用例文件夹名称或父目录。
export function updateTestCaseFolder(id, data) {
  return request({
    url: `/ui-automation/test-case-folders/${id}/`,
    method: 'patch',
    data
  })
}

// 删除 UI 测试用例文件夹
export function deleteTestCaseFolder(id) {
  return request({
    url: `/ui-automation/test-case-folders/${id}/`,
    method: 'delete'
  })
}

// 创建测试用例
export function createTestCase(data) {
  return request({
    url: '/ui-automation/test-cases/',
    method: 'post',
    data
  })
}

// 获取测试用例详情
export function getTestCaseDetail(id) {
  return request({
    url: `/ui-automation/test-cases/${id}/`,
    method: 'get'
  })
}

// 获取当前 UI 用例所属统一项目下可关联的功能用例。
export function getFunctionalTestCases(id, params) {
  return request({
    url: `/ui-automation/test-cases/${id}/functional-test-cases/`,
    method: 'get',
    params
  })
}

// 从 UI 用例详情页直接创建功能用例关联。
export function linkFunctionalTestCase(id, data) {
  return request({
    url: `/ui-automation/test-cases/${id}/link-functional-test-case/`,
    method: 'post',
    data
  })
}

// 更新测试用例
export function updateTestCase(id, data) {
  return request({
    url: `/ui-automation/test-cases/${id}/`,
    method: 'patch',
    data
  })
}

// 删除测试用例
export function deleteTestCase(id) {
  return request({
    url: `/ui-automation/test-cases/${id}/`,
    method: 'delete'
  })
}

// 运行测试用例
export function runTestCase(testCaseId, data) {
  return request({
    url: `/ui-automation/test-cases/${testCaseId}/run/`,
    method: 'post',
    data,
    timeout: 300000  // 5分钟超时，因为测试执行需要启动浏览器和执行多个步骤
  })
}

// 复制测试用例
export function copyTestCase(id) {
  return request({
    url: `/ui-automation/test-cases/${id}/copy_case/`,
    method: 'post'
  })
}

// 获取测试用例执行历史
export function getTestCaseExecutions(params) {
  return request({
    url: '/ui-automation/test-case-executions/',
    method: 'get',
    params
  })
}

// 获取测试用例执行详情（日志、截图及错误信息不随列表返回）
export function getTestCaseExecutionDetail(id) {
  return request({
    url: `/ui-automation/test-case-executions/${id}/`,
    method: 'get'
  })
}

// 删除测试用例执行记录
export function deleteTestCaseExecution(id) {
  return request({
    url: `/ui-automation/test-case-executions/${id}/`,
    method: 'delete'
  })
}

// 批量删除测试用例执行记录
export function batchDeleteTestCaseExecutions(ids) {
  return request({
    url: '/ui-automation/test-case-executions/batch-delete/',
    method: 'post',
    data: { ids }
  })
}

// 批量运行测试用例
export function batchRunTestCases(data) {
  return request({
    url: '/ui-automation/test-cases/batch_run/',
    method: 'post',
    data
  })
}

// 操作记录相关API

// 获取操作记录列表
export function getOperationRecords(params) {
  return request({
    url: '/ui-automation/operation-records/',
    method: 'get',
    params
  })
}

// 创建操作记录
export function createOperationRecord(data) {
  return request({
    url: '/ui-automation/operation-records/',
    method: 'post',
    data
  })
}

// ==================== 定时任务相关API ====================

// 获取定时任务列表
export function getScheduledTasks(params) {
  return request({
    url: '/ui-automation/scheduled-tasks/',
    method: 'get',
    params
  })
}

// 创建定时任务
export function createScheduledTask(data) {
  return request({
    url: '/ui-automation/scheduled-tasks/',
    method: 'post',
    data
  })
}

// 获取定时任务详情
export function getScheduledTaskDetail(id) {
  return request({
    url: `/ui-automation/scheduled-tasks/${id}/`,
    method: 'get'
  })
}

// 更新定时任务
export function updateScheduledTask(id, data) {
  return request({
    url: `/ui-automation/scheduled-tasks/${id}/`,
    method: 'patch',
    data
  })
}

// 删除定时任务
export function deleteScheduledTask(id) {
  return request({
    url: `/ui-automation/scheduled-tasks/${id}/`,
    method: 'delete'
  })
}

// 暂停定时任务
export function pauseScheduledTask(id) {
  return request({
    url: `/ui-automation/scheduled-tasks/${id}/pause/`,
    method: 'post'
  })
}

// 恢复定时任务
export function resumeScheduledTask(id) {
  return request({
    url: `/ui-automation/scheduled-tasks/${id}/resume/`,
    method: 'post'
  })
}

// 立即运行任务
export function runScheduledTask(id) {
  return request({
    url: `/ui-automation/scheduled-tasks/${id}/run_now/`,
    method: 'post'
  })
}

// ==================== 通知配置相关API ====================

// 获取通知配置列表
export function getNotificationConfigs(params) {
  return request({
    url: '/ui-automation/notification-configs/',
    method: 'get',
    params
  })
}

// 创建通知配置
export function createNotificationConfig(data) {
  return request({
    url: '/ui-automation/notification-configs/',
    method: 'post',
    data
  })
}

// 获取通知配置详情
export function getNotificationConfigDetail(id) {
  return request({
    url: `/ui-automation/notification-configs/${id}/`,
    method: 'get'
  })
}

// 更新通知配置
export function updateNotificationConfig(id, data) {
  return request({
    url: `/ui-automation/notification-configs/${id}/`,
    method: 'patch',
    data
  })
}

// 删除通知配置
export function deleteNotificationConfig(id) {
  return request({
    url: `/ui-automation/notification-configs/${id}/`,
    method: 'delete'
  })
}

// 设置为默认配置
export function setDefaultNotificationConfig(id) {
  return request({
    url: `/ui-automation/notification-configs/${id}/set_default/`,
    method: 'post'
  })
}

// ==================== 通知日志相关API ====================

// 获取通知日志列表
export function getNotificationLogs(params) {
  return request({
    url: '/ui-automation/notification-logs/',
    method: 'get',
    params
  })
}

// 重试发送通知
export function retryNotification(id) {
  return request({
    url: `/ui-automation/notification-logs/${id}/retry/`,
    method: 'post'
  })
}

// ==================== 任务通知设置相关API ====================

// 获取任务通知设置
export function getTaskNotificationSettings(params) {
  return request({
    url: '/ui-automation/task-notification-settings/',
    method: 'get',
    params
  })
}

// 创建任务通知设置
export function createTaskNotificationSetting(data) {
  return request({
    url: '/ui-automation/task-notification-settings/',
    method: 'post',
    data
  })
}

// 更新任务通知设置
export function updateTaskNotificationSetting(id, data) {
  return request({
    url: `/ui-automation/task-notification-settings/${id}/`,
    method: 'patch',
    data
  })
}

// 获取用户列表（复用接口测试的用户接口）
export function getUiUsers(params) {
  return request({
    url: '/api-testing/users/',
    method: 'get',
    params
  })
}

// ==================== AI 智能模式相关API ====================

// 获取 AI 用例列表
export function getAICases(params) {
  return request({
    url: '/ui-automation/ai-cases/',
    method: 'get',
    params
  })
}

// 创建 AI 用例
export function createAICase(data) {
  return request({
    url: '/ui-automation/ai-cases/',
    method: 'post',
    data
  })
}

// 获取 AI 用例详情
export function getAICaseDetail(id) {
  return request({
    url: `/ui-automation/ai-cases/${id}/`,
    method: 'get'
  })
}

// 更新 AI 用例
export function updateAICase(id, data) {
  return request({
    url: `/ui-automation/ai-cases/${id}/`,
    method: 'patch',
    data
  })
}

// 删除 AI 用例
export function deleteAICase(id) {
  return request({
    url: `/ui-automation/ai-cases/${id}/`,
    method: 'delete'
  })
}

// 运行 AI 用例
export function runAICase(id) {
  return request({
    url: `/ui-automation/ai-cases/${id}/run/`,
    method: 'post'
  })
}

// 获取 AI 执行记录列表
export function getAIExecutionRecords(params) {
  return request({
    url: '/ui-automation/ai-execution-records/',
    method: 'get',
    params
  })
}

// 获取 AI 执行记录详情
export function getAIExecutionRecordDetail(id) {
  return request({
    url: `/ui-automation/ai-execution-records/${id}/`,
    method: 'get'
  })
}

// 执行临时 AI 任务
export function runAdhocAITask(data) {
  return request({
    url: '/ui-automation/ai-execution-records/run_adhoc/',
    method: 'post',
    data
  })
}

// 停止 AI 任务
export function stopAITask(id) {
  return request({
    url: `/ui-automation/ai-execution-records/${id}/stop/`,
    method: 'post'
  })
}

// 批量删除 AI 执行记录
export function batchDeleteAIExecutionRecords(ids) {
  return request({
    url: '/ui-automation/ai-execution-records/batch_delete/',
    method: 'post',
    data: { ids }
  })
}

// 获取 AI 执行报告
export function getAIExecutionReport(id, params = {}) {
  return request({
    url: `/ui-automation/ai-execution-records/${id}/report/`,
    method: 'get',
    params
  })
}

// 导出 AI 执行报告为 PDF
export function exportAIExecutionReportPDF(id, params = {}) {
  return request({
    url: `/ui-automation/ai-execution-records/${id}/export-pdf/`,
    method: 'get',
    params,
    responseType: 'blob'
  })
}

// 远程有头会话的访问凭据由后端按当前用户签发，不暴露 VNC 内部地址。
export function getUiRemoteCapabilities() {
  return request({ url: '/ui-automation/remote-sessions/capabilities/', method: 'get' })
}

export function getUiRemoteSession(id) {
  return request({ url: `/ui-automation/remote-sessions/${id}/`, method: 'get' })
}

export function connectUiRemoteSession(id) {
  return request({ url: `/ui-automation/remote-sessions/${id}/connect/`, method: 'post' })
}

export function stopUiRemoteSession(id) {
  return request({ url: `/ui-automation/remote-sessions/${id}/stop/`, method: 'post' })
}
