import { createRouter, createWebHistory } from 'vue-router'
import { useUserStore, getTokenExpiresAt } from '@/stores/user'
import { resolveLoginRedirect } from '@/utils/authNavigation'
import { trackPageView } from '@/utils/tracker'

// 复用多条路由共用的异步组件加载器。
const Layout = () => import('@/layout/index.vue')
const UiScriptEditorEnhanced = () => import('@/views/ui-automation/scripts/ScriptEditorEnhanced.vue')

/** @type {import('vue-router').RouteRecordRaw[]} */
const routes = [
    {
        path: '/',
        redirect: to => ({ path: '/home', query: to.query })
    },
    {
        path: '/home',
        name: 'Home',
        component: () => import('@/views/Home.vue'),
        meta: { requiresAuth: true }
    },
    {
        path: '/login',
        name: 'Login',
        component: () => import('@/views/auth/Login.vue'),
        meta: { requiresGuest: true }
    },
    // 自助注册已关闭：/register 路由下线，恢复时取消下面注释
    // {
    //     path: '/register',
    //     name: 'Register',
    //     component: () => import('@/views/auth/Register.vue'),
    //     meta: { requiresGuest: true }
    // },
    {
        path: '/ai-generation/assistant',
        name: 'Assistant',
        component: () => import('@/views/assistant/AssistantView.vue'),
        meta: { requiresAuth: true }
    },
    {
        path: '/ai-generation',
        component: Layout,
        meta: { requiresAuth: true },
        children: [
            {
                path: '',
                redirect: '/ai-generation/requirement-analysis'
            },
            {
                path: 'requirement-analysis',
                name: 'RequirementAnalysis',
                component: () => import('@/views/requirement-analysis/RequirementAnalysisView.vue')
            },
            {
                path: 'projects',
                name: 'Projects',
                component: () => import('@/views/projects/ProjectList.vue')
            },
            {
                path: 'projects/:id',
                name: 'ProjectDetail',
                component: () => import('@/views/projects/ProjectDetail.vue')
            },
            {
                path: 'testcases',
                name: 'TestCases',
                component: () => import('@/views/testcases/TestCaseList.vue')
            },
            {
                path: 'testcases/import-records',
                name: 'TestCaseImportRecords',
                component: () => import('@/views/testcases/TestCaseImportRecordList.vue')
            },
            {
                path: 'testcases/:id',
                name: 'TestCaseDetail',
                component: () => import('@/views/testcases/TestCaseDetail.vue')
            },
            {
                path: 'versions',
                name: 'Versions',
                component: () => import('@/views/versions/VersionList.vue')
            },
            {
                path: 'reviews',
                name: 'Reviews',
                component: () => import('@/views/reviews/ReviewList.vue')
            },
            {
                path: 'reviews/create',
                name: 'CreateReview',
                component: () => import('@/views/reviews/ReviewForm.vue')
            },
            {
                path: 'reviews/:id',
                name: 'ReviewDetail',
                component: () => import('@/views/reviews/ReviewDetail.vue')
            },
            {
                path: 'reviews/:id/edit',
                name: 'EditReview',
                component: () => import('@/views/reviews/ReviewForm.vue')
            },
            {
                path: 'review-templates',
                name: 'ReviewTemplates',
                component: () => import('@/views/reviews/ReviewTemplateList.vue')
            },
            {
                path: 'testsuites',
                name: 'TestSuites',
                component: () => import('@/views/testsuites/TestSuiteList.vue')
            },
            {
                path: 'executions',
                name: 'Executions',
                component: () => import('@/views/executions/ExecutionListView.vue')
            },
            {
                path: 'executions/:id',
                name: 'ExecutionDetail',
                component: () => import('@/views/executions/ExecutionDetailView.vue')
            },
            {
                path: 'reports',
                name: 'AiTestReport',
                component: () => import('@/views/reports/AiTestReport.vue')
            },
            {
                path: 'generated-testcases',
                name: 'GeneratedTestCases',
                component: () => import('@/views/requirement-analysis/GeneratedTestCaseList.vue')
            },
            {
                path: 'task-detail/:taskId',
                name: 'TaskDetail',
                component: () => import('@/views/requirement-analysis/TaskDetail.vue')
            },
            {
                path: 'profile',
                name: 'Profile',
                component: () => import('@/views/profile/UserProfile.vue')
            }
        ]
    },
    {
        path: '/api-testing',
        component: Layout,
        meta: { requiresAuth: true },
        children: [
            {
                path: '',
                redirect: '/api-testing/dashboard'
            },
            {
                path: 'dashboard',
                name: 'ApiDashboard',
                component: () => import('@/views/api-testing/Dashboard.vue')
            },
            {
                path: 'projects',
                name: 'ApiProjects',
                component: () => import('@/views/api-testing/ProjectManagement.vue')
            },
            {
                path: 'interfaces',
                name: 'ApiInterfaces',
                component: () => import('@/views/api-testing/InterfaceManagement.vue')
            },
            {
                path: 'automation',
                name: 'ApiAutomation',
                component: () => import('@/views/api-testing/AutomationTesting.vue')
            },
            {
                path: 'test-suites',
                name: 'ApiTestSuites',
                component: () => import('@/views/api-testing/TestSuites.vue')
            },
            {
                path: 'history',
                name: 'ApiHistory',
                component: () => import('@/views/api-testing/RequestHistory.vue')
            },
            {
                path: 'environments',
                name: 'ApiEnvironments',
                component: () => import('@/views/api-testing/EnvironmentManagement.vue')
            },
            {
                path: 'reports',
                name: 'ApiReports',
                component: () => import('@/views/api-testing/ReportView.vue')
            },
            {
                path: 'reports/:id',
                name: 'ApiReportDetail',
                component: () => import('@/views/api-testing/ReportDetail.vue')
            },
            {
                path: 'scheduled-tasks',
                name: 'ApiScheduledTasks',
                component: () => import('@/views/api-testing/ScheduledTasks.vue')
            },
            {
                path: 'scenario-executions',
                name: 'ApiScenarioExecutions',
                component: () => import('@/views/api-testing/ScenarioExecutionList.vue')
            },
            {
                path: 'ai-service-config',
                name: 'ApiAIServiceConfig',
                component: () => import('@/views/api-testing/AIServiceConfig.vue')
            },
            {
                path: 'notification-logs',
                name: 'ApiNotificationLogs',
                component: () => import('@/views/notification/NotificationLogs.vue')
            }
        ]
    },
    {
        path: '/ui-automation/remote/:sessionId',
        name: 'UiRemoteDesktop',
        component: () => import('@/views/ui-automation/RemoteDesktop.vue'),
        meta: { requiresAuth: true }
    },
    {
        path: '/ui-automation',
        component: Layout,
        meta: { requiresAuth: true },
        children: [
            {
                path: '',
                redirect: '/ui-automation/dashboard'
            },
            {
                path: 'dashboard',
                name: 'UiDashboard',
                component: () => import('@/views/ui-automation/dashboard/Dashboard.vue')
            },
            {
                path: 'projects',
                name: 'UiProjects',
                component: () => import('@/views/ui-automation/projects/ProjectList.vue')
            },
            {
                path: 'elements-enhanced',
                name: 'UiElementsEnhanced',
                component: () => import('@/views/ui-automation/elements/ElementManagerEnhanced.vue')
            },
            {
                path: 'test-cases',
                name: 'UiTestCases',
                component: () => import('@/views/ui-automation/test-cases/TestCaseManager.vue')
            },
            {
                path: 'scripts-enhanced',
                name: 'UiScriptsEnhanced',
                component: UiScriptEditorEnhanced
            },
            {
                path: 'scripts/editor',
                name: 'UiScriptEditor',
                component: UiScriptEditorEnhanced
            },
            {
                path: 'scripts',
                name: 'UiScripts',
                component: () => import('@/views/ui-automation/scripts/ScriptList.vue')
            },
            {
                path: 'suites',
                name: 'UiSuites',
                component: () => import('@/views/ui-automation/suites/SuiteList.vue')
            },
            {
                path: 'executions',
                name: 'UiExecutions',
                component: () => import('@/views/ui-automation/executions/ExecutionList.vue')
            },
            {
                path: 'reports',
                name: 'UiReports',
                component: () => import('@/views/ui-automation/reports/ReportList.vue')
            },
            {
                // 测试报告详情独立页面：可直接通过 URL 访问 / 刷新 / 分享
                path: 'reports/:id',
                name: 'UiReportDetail',
                component: () => import('@/views/ui-automation/reports/ReportDetail.vue'),
                meta: { activeMenu: '/ui-automation/reports' }
            },
            {
                path: 'scheduled-tasks',
                name: 'UiScheduledTasks',
                component: () => import('@/views/ui-automation/scheduled-tasks/ScheduledTasks.vue')
            },
            {
                path: 'notification-logs',
                name: 'UiNotificationLogs',
                component: () => import('@/views/ui-automation/notification/NotificationLogs.vue')
            }
        ]
    },
    {
        path: '/ai-intelligent-mode',
        component: Layout,
        meta: { requiresAuth: true },
        children: [
            {
                path: '',
                redirect: '/ai-intelligent-mode/testing'
            },
            {
                path: 'testing',
                name: 'AITesting',
                component: () => import('@/views/ui-automation/ai/AITesting.vue')
            },
            {
                path: 'cases',
                name: 'AICaseList',
                component: () => import('@/views/ui-automation/ai/AICaseList.vue')
            },
            {
                path: 'execution-records',
                name: 'AIExecutionRecords',
                component: () => import('@/views/ui-automation/ai/AIExecutionRecords.vue')
            }
        ]
    },
    {
        path: '/defects',
        component: Layout,
        meta: { requiresAuth: true },
        children: [
            {
                path: '',
                redirect: '/defects/dashboard'
            },
            {
                path: 'dashboard',
                name: 'DefectDashboard',
                component: () => import('@/views/defects/DefectDashboard.vue')
            },
            {
                path: 'list',
                name: 'DefectList',
                component: () => import('@/views/defects/DefectList.vue')
            },
            {
                path: 'create',
                name: 'DefectCreate',
                component: () => import('@/views/defects/DefectForm.vue')
            },
            {
                path: 'reports',
                name: 'DefectReport',
                component: () => import('@/views/defects/DefectReport.vue')
            },
            {
                path: ':id',
                name: 'DefectDetail',
                component: () => import('@/views/defects/DefectDetail.vue')
            },
            {
                path: ':id/edit',
                name: 'DefectEdit',
                component: () => import('@/views/defects/DefectForm.vue')
            }
        ]
    },
    {
        path: '/data-factory',
        name: 'DataFactory',
        component: () => import('@/views/data-factory/DataFactory.vue'),
        meta: { requiresAuth: true }
    },
    {
        path: '/configuration',
        component: Layout,
        meta: { requiresAuth: true },
        children: [
            {
                path: '',
                component: () => import('@/views/configuration/ConfigurationCenter.vue'),
                children: [
                    {
                        path: '',
                        redirect: '/configuration/projects'
                    },
                    {
                        path: 'ai-model',
                        name: 'ConfigAIModel',
                        component: () => import('@/views/requirement-analysis/AIModelConfig.vue')
                    },
                    {
                        path: 'prompt-config',
                        name: 'ConfigPromptConfig',
                        component: () => import('@/views/requirement-analysis/PromptConfig.vue')
                    },
                    {
                        path: 'generation-config',
                        name: 'ConfigGenerationConfig',
                        component: () => import('@/views/requirement-analysis/GenerationConfigView.vue')
                    },
                    {
                        path: 'ui-env',
                        name: 'ConfigUIEnv',
                        component: () => import('@/views/configuration/UIEnvironmentConfig.vue')
                    },
                    {
                        path: 'app-env',
                        name: 'ConfigAppEnv',
                        component: () => import('@/views/app-automation/settings/AppSettings.vue')
                    },
                    {
                        path: 'ai-mode',
                        name: 'ConfigAIMode',
                        component: () => import('@/views/configuration/AIIntelligentModeConfig.vue')
                    },
                    {
                        path: 'scheduled-task',
                        name: 'ConfigScheduledTask',
                        component: () => import('@/views/ui-automation/notification/NotificationConfigs.vue')
                    },
                    {
                        path: 'dify',
                        name: 'DifyConfig',
                        component: () => import('@/views/configuration/DifyConfig.vue')
                    },
                    {
                        path: 'projects',
                        name: 'ConfigProjects',
                        component: () => import('@/views/configuration/ProjectManagement.vue')
                    }
                ]
            }
        ]
    },
    // 智能评分器路由
    {
        path: '/llm-judge',
        component: Layout,
        meta: { requiresAuth: true },
        children: [
            {
                path: '',
                redirect: '/llm-judge/dashboard'
            },
            {
                path: 'dashboard',
                name: 'JudgeDashboard',
                component: () => import('@/views/llm-judge/Dashboard.vue')
            },
            {
                path: 'single',
                name: 'JudgeSingle',
                component: () => import('@/views/llm-judge/SingleJudge.vue')
            },
            {
                path: 'batch',
                name: 'JudgeBatch',
                component: () => import('@/views/llm-judge/BatchJudge.vue')
            },
            {
                path: 'history',
                name: 'JudgeHistory',
                component: () => import('@/views/llm-judge/HistoryList.vue')
            },
            {
                path: 'rubrics',
                name: 'JudgeRubrics',
                component: () => import('@/views/llm-judge/RubricList.vue')
            },
            {
                path: 'knowledge',
                name: 'JudgeKnowledgeBase',
                component: () => import('@/views/llm-judge/KnowledgeBase.vue')

            }
        ]
    },
    // APP自动化测试路由
    {
        path: '/app-automation',
        component: Layout,
        meta: { requiresAuth: true },
        children: [
            {
                path: '',
                redirect: '/app-automation/dashboard'
            },
            {
                path: 'dashboard',
                name: 'AppAutomationDashboard',
                component: () => import('@/views/app-automation/dashboard/Dashboard.vue')
            },
            {
                path: 'projects',
                name: 'AppProjectList',
                component: () => import('@/views/app-automation/projects/ProjectList.vue')
            },
            {
                path: 'devices',
                name: 'AppDeviceList',
                component: () => import('@/views/app-automation/devices/DeviceList.vue')
            },
            {
                path: 'packages',
                name: 'AppPackageList',
                component: () => import('@/views/app-automation/packages/PackageList.vue')
            },
            {
                path: 'elements',
                name: 'AppElementList',
                component: () => import('@/views/app-automation/elements/ElementList.vue')
            },
            {
                path: 'scene-builder',
                name: 'AppSceneBuilder',
                component: () => import('@/views/app-automation/test-cases/SceneBuilder.vue'),
                meta: { title: '用例编排' }
            },
            {
                path: 'test-cases',
                name: 'AppTestCaseList',
                component: () => import('@/views/app-automation/test-cases/TestCaseList.vue')
            },
            {
                path: 'test-suites',
                name: 'AppTestSuiteList',
                component: () => import('@/views/app-automation/suites/SuiteList.vue')
            },
            {
                path: 'scheduled-tasks',
                name: 'AppScheduledTasks',
                component: () => import('@/views/app-automation/scheduled-tasks/ScheduledTasks.vue')
            },
            {
                path: 'notification-logs',
                name: 'AppNotificationLogs',
                component: () => import('@/views/app-automation/notification/NotificationLogs.vue')
            },
            {
                path: 'executions',
                name: 'AppExecutionList',
                component: () => import('@/views/app-automation/executions/ExecutionList.vue')
            },
            {
                path: 'reports',
                name: 'AppReportList',
                component: () => import('@/views/app-automation/reports/ReportList.vue')
            }
        ]
    },
    {
        path: '/monitor',
        component: Layout,
        meta: { requiresAuth: true },
        children: [
            {
                path: '',
                redirect: '/monitor/dashboard'
            },
            {
                path: 'dashboard',
                name: 'MonitorDashboard',
                component: () => import('@/views/monitor/Dashboard.vue')
            },
            {
                path: 'checks',
                name: 'MonitorCheckLogs',
                component: () => import('@/views/monitor/CheckLogs.vue')
            },
            {
                path: 'alerts',
                name: 'MonitorAlerts',
                component: () => import('@/views/monitor/Alerts.vue')
            },
            {
                path: 'targets',
                name: 'MonitorTargets',
                component: () => import('@/views/monitor/MonitorTargets.vue')
            },
            {
                path: 'channels',
                name: 'NotificationChannels',
                component: () => import('@/views/monitor/NotificationChannels.vue')
            }
        ]
    },
    {
        path: '/performance-testing',
        component: Layout,
        meta: { requiresAuth: true },
        children: [
            {
                path: '',
                redirect: '/performance-testing/dashboard'
            },
            {
                path: 'dashboard',
                name: 'PerfDashboard',
                component: () => import('@/views/performance-testing/Dashboard.vue')
            },
            {
                path: 'projects',
                name: 'PerfProjects',
                component: () => import('@/views/performance-testing/ProjectManagement.vue')
            },
            {
                path: 'scenarios',
                name: 'PerfScenarios',
                component: () => import('@/views/performance-testing/ScenarioList.vue')
            },
            {
                path: 'scenarios/:id',
                name: 'PerfScenarioEditor',
                component: () => import('@/views/performance-testing/ScenarioEditor.vue')
            },
            {
                path: 'executions',
                name: 'PerfExecutions',
                component: () => import('@/views/performance-testing/ExecutionList.vue')
            },
            {
                path: 'executions/:id',
                name: 'PerfExecutionReport',
                component: () => import('@/views/performance-testing/ExecutionReport.vue')
            },
            {
                path: 'executions/:id/monitor',
                name: 'PerfExecutionMonitor',
                component: () => import('@/views/performance-testing/ExecutionMonitor.vue')
            },
            {
                path: 'comparison',
                name: 'PerfComparison',
                component: () => import('@/views/performance-testing/Comparison.vue')
            },
            {
                path: 'comparison-reports',
                name: 'PerfComparisonReports',
                component: () => import('@/views/performance-testing/ComparisonReports.vue')
            },
            {
                path: 'scheduled',
                name: 'PerfScheduled',
                component: () => import('@/views/performance-testing/ScheduledTasks.vue')
            }
        ]
    },
    {
        path: '/mcp',
        component: Layout,
        meta: { requiresAuth: true },
        children: [
            {
                path: '',
                redirect: '/mcp/console'
            },
            {
                path: 'console',
                name: 'McpConsole',
                component: () => import('@/views/mcp/McpConsole.vue')
            }
        ]
    },
    {
        path: '/docs-center',
        component: Layout,
        meta: { requiresAuth: true },
        children: [
            {
                path: '',
                name: 'DocsCenter',
                component: () => import('@/views/docs-center/DocsCenter.vue')
            }
        ]
    }
]

const router = createRouter({
    history: createWebHistory(),
    routes
})

router.beforeEach(async (to, _from, next) => {
    const userStore = useUserStore()

    // SSO 授权码交换：在登录态检查之前，先把 URL 中的 code 换成 JWT
    const code = to.query.code
    if (code && !userStore.accessToken) {
        try {
            const api = (await import('@/utils/api')).default
            const response = await api.post('/auth/exchange-token/', {
                action: 'redeem',
                code: code,
            })
            const expiresAt = getTokenExpiresAt(response.data.access)
            localStorage.setItem('access_token', response.data.access)
            localStorage.setItem('refresh_token', response.data.refresh)
            localStorage.setItem('token_expires_at', expiresAt.toString())
            localStorage.setItem('user', JSON.stringify(response.data.user))
            userStore.accessToken = response.data.access
            userStore.refreshToken = response.data.refresh
            userStore.tokenExpiresAt = expiresAt
            userStore.user = response.data.user

            // 清除 URL 中的 code，使用 replace 避免产生多余历史记录
            const query = { ...to.query }
            delete query.code
            next({ path: to.path, query, replace: true })
            return
        } catch {
            // code 无效或已过期，继续正常流程
        }
    }

    // 有 token 但没有用户信息时，初始化认证
    if (!userStore.user && userStore.accessToken) {
        try {
            await userStore.initAuth()
        } catch (error) {
            console.error('认证初始化失败:', error)
        }
    }

    // 默认所有页面都要求登录：只有显式声明 meta.public 或 meta.requiresGuest 的页面例外。
    // 这样新增路由即使漏写 meta.requiresAuth，也不会出现未登录可访问的「裸奔」页面。
    const isPublicPage = to.meta.public === true || to.meta.requiresGuest === true

    if (!isPublicPage && !userStore.isAuthenticated) {
        // 带上目标地址，登录后回到原本要访问的页面（首页是默认落地页，不需要带）
        next({ path: '/login', query: to.path === '/home' ? {} : { redirect: to.fullPath } })
    } else if (to.meta.requiresGuest && userStore.isAuthenticated) {
        next(resolveLoginRedirect(to.query.redirect))
    } else {
        next()
    }
})

router.afterEach((to, from) => {
    trackPageView(to, from)
})

export default router
