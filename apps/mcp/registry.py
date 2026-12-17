"""MCP 工具注册表：工具元数据的唯一事实源。

协议 annotations（server.py）、目录 API（views.py）、前端工具目录页
均由本注册表派生，新增/修改工具时只需在此登记一次。
tests/test_registry 会校验 TOOL_REGISTRY 与 tools.ALL_TOOLS 的一致性。
"""
from dataclasses import dataclass

# --------------------------------------------------------------------- #
# 分类常量（前端筛选与汇总共用）
# --------------------------------------------------------------------- #
CATEGORY_READ = 'read'        # 只读工具：即时返回
CATEGORY_PREVIEW = 'preview'  # 危险操作第一步：返回预览 + confirm_token
CATEGORY_CONFIRM = 'confirm'  # 危险操作第二步：校验令牌后执行
CATEGORY_APPROVAL = 'approval'  # 人工审批状态查询

#: 分类显示顺序
CATEGORY_ORDER = [CATEGORY_READ, CATEGORY_PREVIEW, CATEGORY_CONFIRM, CATEGORY_APPROVAL]


@dataclass(frozen=True)
class ToolMeta:
    """单个工具的声明式元数据。"""
    name: str                    # 工具名（与 tools.py 函数名一致）
    title: str                   # 中文显示名
    category: str                # read / preview / confirm / approval
    domain: str                  # 业务域：project / testcases / api-testing 等
    summary: str                 # 一句话用途（列表展示）
    description: str             # 详细说明（详情展示，与 docstring 对齐）
    read_only: bool = True       # MCP annotations: readOnlyHint
    destructive: bool = False    # MCP annotations: destructiveHint
    idempotent: bool = True      # MCP annotations: idempotentHint
    open_world: bool = False     # MCP annotations: openWorldHint
    paired_with: str = ''        # preview <-> confirm 配对工具名
    examples: tuple = ()         # 调用参数示例（dict 元组）

    def to_mcp_annotations(self):
        """转换为 MCP 规范的 ToolAnnotations（供协议 tools/list 返回）。"""
        from mcp.types import ToolAnnotations
        return ToolAnnotations(
            title=self.title,
            readOnlyHint=self.read_only,
            destructiveHint=self.destructive,
            idempotentHint=self.idempotent,
            openWorldHint=self.open_world,
        )

    @property
    def annotations_dict(self):
        """普通 dict 形式（目录 API 序列化用）。"""
        return {
            'title': self.title,
            'readOnlyHint': self.read_only,
            'destructiveHint': self.destructive,
            'idempotentHint': self.idempotent,
            'openWorldHint': self.open_world,
        }


# --------------------------------------------------------------------- #
# 工具登记（与 tools.ALL_TOOLS 一一对应）
# --------------------------------------------------------------------- #

_TOOLS = [
    # ------------------------- 只读：项目与功能用例 ------------------------- #
    ToolMeta(
        name='list_projects', title='项目列表', category=CATEGORY_READ,
        domain='project',
        summary='列出当前用户可访问的测试项目',
        description='列出当前用户拥有或参与的测试项目（测试用例域）。'
                    '返回 id/name/status/created_at/ui_project_id/api_project_id 轻量字段：'
                    'ui_project_id、api_project_id 是该统一项目对应的 UI、API 自动化项目 ID'
                    '（未创建为 null），可直接用于 list_ui_*/list_api_* 与 preview_create_ui_case 等'
                    '需要自动化项目 ID 的工具。支持 limit/offset 分页（上限 100），结果带 60 秒缓存。',
        examples=({'limit': 20, 'offset': 0},),
    ),
    ToolMeta(
        name='list_testcases', title='功能用例列表', category=CATEGORY_READ,
        domain='testcases',
        summary='列出项目/模块下的功能用例及自动化关联状态',
        description='列出指定项目下的功能测试用例，并带回自动化关联状态。'
                    'items 字段：id/title/priority/status/test_type/module_id/created_at/'
                    'automation_links（[{type, object_id, target_name, '
                    'target_exists（目标仍存在且归属同一统一项目）, '
                    'accessible（当前用户可见）}]）。'
                    'module_id 传 0 不限模块，include_children=True 含子模块；'
                    'keyword 模糊匹配标题/描述；linked 过滤关联状态：'
                    'any / none / ui / api（按有效关联）/ '
                    'ui_missing / api_missing / all_missing（无有效关联，含悬空）/ '
                    'ui_stale / api_stale（有记录但目标已失效，需要修复）。'
                    '需对该项目有访问权限，支持 limit/offset 分页（上限 100），结果带 60 秒缓存。',
        examples=({'project_id': 1, 'module_id': 3, 'linked': 'ui_missing', 'limit': 20},),
    ),
    ToolMeta(
        name='list_testcase_modules', title='用例模块目录', category=CATEGORY_READ,
        domain='testcases',
        summary='列出项目下的用例模块目录（含完整路径与用例数）',
        description='列出项目下的用例模块目录，扁平返回便于自行组装树：'
                    'items 为 [{id, name, parent_id, parent_name, path, level, sort_order, '
                    'case_count}]，path 形如「登录/子模块」，case_count 只统计直接挂在该模块的用例；'
                    '另返回 unassigned_case_count（未归模块用例数）。'
                    '拿到的 id 可直接传给 list_testcases 的 module_id。需对该项目有访问权限。',
        examples=({'project_id': 1},),
    ),
    ToolMeta(
        name='get_testcase', title='功能用例详情', category=CATEGORY_READ,
        domain='testcases',
        summary='获取单个功能用例的完整内容与自动化关联',
        description='获取单个功能测试用例的完整内容：标题、描述、备注、前置条件、'
                    '操作步骤（steps: [{id, sort_order, action, expected}]，步骤与预期结果一一对应）、'
                    '优先级、状态、'
                    '测试类型、标签、模块路径、作者/指派人、关联版本，'
                    '以及 automation_links（含 target_name/target_exists（结构有效性）'
                    '/accessible（权限可见性））与 has_ui_automation / has_api_automation'
                    '（仅统计 target_exists 为真的关联）。'
                    '局部编辑用 preview_update_testcase 的 data.step_ops，step_id 取 steps[].id。'
                    '生成 UI/接口自动化用例前用它读取步骤与预期结果。',
        examples=({'testcase_id': 101},),
    ),
    # ------------------------- 只读：测试计划与评审 ------------------------- #
    ToolMeta(
        name='list_test_plans', title='测试计划列表', category=CATEGORY_READ,
        domain='executions',
        summary='列出当前用户可访问的测试计划',
        description='列出当前用户创建、被指派或所在项目关联的测试计划。'
                    'project_id 传 0 不限项目；is_active 传 true / false 按启用状态过滤，不传不过滤；'
                    'keyword 模糊匹配计划名称。返回计划基本信息与执行用例数量（testcase_count），'
                    '支持 limit/offset 分页（上限 100），结果带 60 秒缓存。',
        examples=({'project_id': 1, 'is_active': True, 'limit': 20, 'offset': 0},),
    ),
    ToolMeta(
        name='get_test_plan', title='测试计划详情', category=CATEGORY_READ,
        domain='executions',
        summary='获取测试计划详情、执行进度与分页的执行用例',
        description='获取指定测试计划的详情：基本信息、关联项目、指派人、版本、整体执行进度、'
                    '各项目执行记录的进度（test_runs），以及分页的执行用例（run_cases: {total, items}）。'
                    '执行用例按 case_limit/case_offset 分页（默认 50，上限 100），只带轻量字段'
                    '（run_case_id/testcase_id/title/status/priority/actual_result/comments/'
                    'executed_by/executed_at），用例的步骤与预期结果请用 get_testcase 读取。'
                    'include_step_results=true 时附带已保存的 step_results（step_id/status/actual_result），步骤文本不截断。'
                    '修改执行结果请使用 preview_update_test_plan_results，传入 run_case_id。'
                    'actual_result/comments 各截断到 500 字符，勿将截断文本回传覆盖完整结果。',
        examples=({'plan_id': 42}, {'plan_id': 42, 'case_limit': 100, 'case_offset': 100}),
    ),
    ToolMeta(
        name='list_reviews', title='评审列表', category=CATEGORY_READ,
        domain='reviews',
        summary='列出当前用户可访问的用例评审',
        description='列出当前用户创建、参与项目或被指派的用例评审。支持按项目、状态、评审人和标题关键词过滤，'
                    '返回评审基本信息、用例数量和评审人数量，支持 limit/offset 分页（上限 100），结果带 60 秒缓存。',
        examples=({'project_id': 1, 'status': 'pending', 'limit': 20, 'offset': 0},),
    ),
    ToolMeta(
        name='get_review', title='评审详情', category=CATEGORY_READ,
        domain='reviews',
        summary='获取评审详情及评审意见',
        description='获取指定评审的完整详情，包括关联项目、测试用例、评审人分配、评审结论和全部评审意见。',
        examples=({'review_id': 42},),
    ),
    ToolMeta(
        name='get_review_comments', title='获取评审意见', category=CATEGORY_READ,
        domain='reviews',
        summary='分页获取指定评审的评审意见',
        description='分页获取指定评审的评审意见（按发布时间倒序）。testcase_id 传 0 返回全部意见，'
                    '传用例 ID 只返回针对该用例的意见；is_resolved 传 true / false 只返回已解决 / '
                    '未解决的意见，不传不过滤；支持 limit/offset 分页（上限 100）。'
                    'items 里的 id 可传给 preview_update_review_comment 修改意见或其解决状态。',
        examples=({'review_id': 42, 'testcase_id': 101, 'limit': 20},
                  {'review_id': 42, 'is_resolved': False}),
    ),

    # ------------------------- 只读：接口测试 ------------------------- #
    ToolMeta(
        name='list_api_environments', title='接口执行环境', category=CATEGORY_READ,
        domain='api-testing', summary='列出项目可用环境及前置 URL',
        description='列出可访问项目的全局和项目环境，返回环境 ID、名称、默认及其他前置 URL。'
                    '请求路径可用命名前置 URL，例如 {{pay_host}}/orders。',
        examples=({'project_id': 1},),
    ),
    ToolMeta(
        name='list_api_requests', title='接口请求列表', category=CATEGORY_READ,
        domain='api-testing',
        summary='列出 API 项目下的接口请求（支持关键词/方法/集合过滤）',
        description='列出指定 API 测试项目下的接口请求（id/name/method/url/request_type/'
                    'collection_id/collection_name），用于组装场景用例时获取 request_id。'
                    'keyword 模糊匹配名称/URL，method 精确匹配（GET/POST/...），'
                    'collection_id 限定集合；需对该 API 项目有访问权限，按集合与请求顺序排序，'
                    '支持 limit/offset 分页（上限 100），结果带 60 秒缓存。',
        examples=({'project_id': 1, 'keyword': 'login', 'method': 'POST', 'limit': 20},),
    ),
    ToolMeta(
        name='get_api_request', title='接口请求详情', category=CATEGORY_READ,
        domain='api-testing',
        summary='获取单个接口请求的完整配置（认证/断言/提取/脚本）',
        description='获取单个接口请求的完整配置，用于判断能否直接复用到场景用例。'
                    'list_api_requests 只返回摘要，无法据此判断断言、变量提取、认证与脚本'
                    '是否可复用；返回 headers/params/body/auth/assertions/extractors/'
                    'scripts、集合路径（collection_path）'
                    '与 project_id，以及 is_write（方法为 POST/PUT/PATCH/DELETE，'
                    '执行会产生副作用）与 referenced_by_scenarios（被多少个场景引用）。'
                    '需对该 API 项目有访问权限。',
        examples=({'request_id': 12},),
    ),
    ToolMeta(
        name='list_api_collections', title='接口集合目录', category=CATEGORY_READ,
        domain='api-testing',
        summary='列出 API 项目下的接口集合（目录）与请求数',
        description='列出 API 项目下的接口集合（接口目录），扁平返回：'
                    'items 为 [{id, name, parent_id, parent_name, path, level, order, '
                    'request_count}]。新建接口请求时用 id 作为 collection_id，'
                    '或直接传集合名给 preview_create_api_request 的 collection_name。'
                    '需对该 API 项目有访问权限，结果带 60 秒缓存。',
        examples=({'project_id': 1},),
    ),
    ToolMeta(
        name='list_api_scenarios', title='场景用例列表', category=CATEGORY_READ,
        domain='api-testing',
        summary='列出 API 项目下的场景用例（支持目录/关键词过滤）',
        description='列出指定 API 测试项目下的场景用例（id/name/description/folder_id/'
                    'folder_name/folder_path/environment_id/request_count/created_at）。'
                    'folder_id 传 0 不限目录，include_children=True 时含子目录下的场景，'
                    'keyword 模糊匹配名称/描述；目录 ID 可从 list_scenario_case_folders 获取。'
                    '场景用例是接口执行的最小单元，执行请用 preview_run_api_scenario；'
                    '需对该 API 项目有访问权限，支持 limit/offset 分页（上限 100），'
                    '结果带 60 秒缓存。',
        examples=({'project_id': 1, 'folder_id': 5, 'keyword': '下单', 'limit': 20},),
    ),
    ToolMeta(
        name='get_api_scenario_case', title='接口场景详情', category=CATEGORY_READ,
        domain='api-testing',
        summary='获取接口场景配置、完整步骤树和稳定 UUID',
        description='不使用缓存读取可访问的接口场景。返回 scenario_case_id/name/description/'
                    'project_id/project_name/folder_id/folder_path/environment_id/variables/execution_config/'
                    'created_at/updated_at 和 steps。steps 为按树顺序排列的扁平列表，含 id（UUID）/'
                    'reference_id（输出引用编号）/parent（父 UUID）/position（从 0 开始的同级顺序）/'
                    'type/name/enabled/config/source_type/source_id。'
                    '显式编辑前先读取本工具，用 id 作为 step_id，不能使用 reference_id 或 position。',
        examples=({'scenario_case_id': 8},),
    ),
    ToolMeta(
        name='list_scenario_case_folders', title='场景用例目录', category=CATEGORY_READ,
        domain='api-testing',
        summary='列出 API 项目的场景用例目录（含完整路径与场景数）',
        description='列出 API 项目的场景用例目录，扁平返回便于自行组装树：'
                    'items 为 [{id, name, parent_id, parent_name, path, level, case_count}]，'
                    'path 形如「下单/正向流程」，case_count 只统计直接挂在该目录的场景用例；'
                    '另返回 unassigned_case_count（未归目录场景数）。'
                    '拿到的 id 可直接传给 list_api_scenarios 的 folder_id。',
        examples=({'project_id': 1},),
    ),
    ToolMeta(
        name='list_api_suites', title='接口套件列表', category=CATEGORY_READ,
        domain='api-testing',
        summary='列出 API 项目下的测试套件',
        description='列出指定 API 测试项目下的测试套件（id/name/description/environment_id/'
                    'scenario_count/created_at）。套件由多个场景用例按顺序组成，'
                    '执行请用 preview_run_api_suite；需对该 API 项目有访问权限，'
                    '支持 limit/offset 分页（上限 100），结果带 60 秒缓存。',
        examples=({'project_id': 1, 'limit': 20, 'offset': 0},),
    ),
    ToolMeta(
        name='get_api_scenario_execution', title='接口场景执行结果', category=CATEGORY_READ,
        domain='api-testing',
        summary='查询接口场景用例执行结果',
        description='查询接口场景用例执行结果：preview_run_api_scenario 确认执行后返回的执行 ID，'
                    '用本工具轮询。返回状态（PENDING/RUNNING/COMPLETED/FAILED）、请求总数/通过数/'
                    '失败数、逐请求结果（名称/方法/URL/状态码/响应耗时/断言明细）与耗时。'
                    '状态为 PENDING/RUNNING 时请间隔数秒后再次调用。',
        examples=({'execution_id': 42},),
    ),
    ToolMeta(
        name='get_api_suite_execution', title='接口套件执行结果', category=CATEGORY_READ,
        domain='api-testing',
        summary='查询接口测试套件执行结果',
        description='查询接口测试套件执行结果：preview_run_api_suite 确认执行后返回的执行 ID，'
                    '用本工具轮询。返回套件执行状态、场景用例总数/通过数/失败数、每个场景用例的'
                    '结果（含各自 execution_id，可再用 get_api_scenario_execution 查请求级明细）、'
                    '耗时与错误信息。状态为 PENDING/RUNNING 时请间隔数秒后再次调用。',
        examples=({'execution_id': 42},),
    ),

    # ------------------------- 只读：UI 自动化 ------------------------- #
    ToolMeta(
        name='list_ui_cases', title='UI 用例列表', category=CATEGORY_READ,
        domain='ui-automation',
        summary='列出 UI 自动化项目下的测试用例（支持目录/关键词过滤）',
        description='列出指定 UI 自动化项目下的测试用例（id/name/status/priority/'
                    'folder_id/folder_name/folder_path/created_at）。'
                    'folder_id 传 0 不限目录，include_children=True 时含子目录下的用例，'
                    'keyword 模糊匹配名称/描述；目录 ID 可从 list_ui_case_folders 获取。'
                    '需对该 UI 项目有访问权限，支持 limit/offset 分页（上限 100），'
                    '结果带 60 秒缓存。',
        examples=({'project_id': 1, 'folder_id': 7, 'keyword': '登录', 'limit': 20},),
    ),
    ToolMeta(
        name='get_ui_case', title='UI 用例详情', category=CATEGORY_READ,
        domain='ui-automation',
        summary='获取 UI 用例及完整步骤、稳定步骤 ID',
        description='读取可访问的 UI 用例详情，不使用缓存。返回 case_id/name/description/'
                    'project_id/project_name/folder_id/folder_path/priority/status/created_at/updated_at，'
                    'prerequisites（有序前置）和 dependents（引用方）均为 id/name 摘要。'
                    'steps 按执行顺序包含 id/step_number/action_type/element_id/input_value/'
                    'action_params/wait_time/assert_type/assert_value/description。'
                    '修改指定步骤前读取本工具，以 steps[].id 作为 step_ops 的 step_id，序号仅用于展示。',
        examples=({'case_id': 8},),
    ),
    ToolMeta(
        name='list_ui_case_folders', title='UI 用例目录', category=CATEGORY_READ,
        domain='ui-automation',
        summary='列出 UI 项目的用例目录（含完整路径与用例数）',
        description='列出 UI 项目的用例目录，扁平返回便于自行组装树：'
                    'items 为 [{id, name, parent_id, parent_name, path, level, case_count}]，'
                    'path 形如「登录/短信登录」，case_count 只统计直接挂在该目录的用例；'
                    '另返回 unassigned_case_count（未归目录用例数）。'
                    '拿到的 id 可直接传给 list_ui_cases 的 folder_id。',
        examples=({'project_id': 1},),
    ),
    ToolMeta(
        name='list_ui_suites', title='UI 套件列表', category=CATEGORY_READ,
        domain='ui-automation',
        summary='列出 UI 自动化项目下的测试套件',
        description='列出指定 UI 自动化项目下的测试套件（id/name/description/execution_status/'
                    'passed_count/failed_count/case_count/created_at）。执行套件请用 '
                    'preview_run_ui_suite；需对该 UI 项目有访问权限，支持 limit/offset 分页'
                    '（上限 100），结果带 60 秒缓存。',
        examples=({'project_id': 1, 'limit': 20, 'offset': 0},),
    ),
    ToolMeta(
        name='list_ui_elements', title='元素库', category=CATEGORY_READ,
        domain='ui-automation',
        summary='获取元素库数据（页面模块 + 元素列表）',
        description='获取 UI 元素库：返回 page_modules（页面模块/元素分组索引，含每个模块的元素数量）'
                    '与 items（元素列表：id/name/element_type/page/group_id/locator_strategy/'
                    'locator_value/locator_options/backup_locators/validation_status/usage_count）。'
                    '支持按 page（页面名）、group_id（分组）、keyword（名称/描述/页面模糊匹配）过滤；'
                    '分页作用于元素列表，page_modules 始终返回全量索引。'
                    '组装 UI 用例步骤时用 items[].id 作为 element_id。',
        examples=({'project_id': 1, 'page': '登录页', 'limit': 50, 'offset': 0},),
    ),
    ToolMeta(
        name='get_ui_execution', title='UI 执行结果查询', category=CATEGORY_READ,
        domain='ui-automation',
        summary='查询 UI 自动化用例执行结果',
        description='查询 UI 自动化用例执行结果：confirm_run_ui_case 返回执行 ID 后用本工具轮询。'
                    '返回状态（pending/running/passed/failed/error）、错误信息、逐步骤结果、'
                    '耗时与截图元数据（不含 base64 图片数据）。'
                    '状态为 running/pending 时请间隔数秒后再次调用。',
        examples=({'execution_id': 42},),
    ),
    ToolMeta(
        name='get_ui_suite_execution', title='UI 套件执行结果', category=CATEGORY_READ,
        domain='ui-automation',
        summary='查询 UI 自动化套件执行结果',
        description='查询 UI 自动化套件执行结果：preview_run_ui_suite 确认执行后返回的执行 ID，'
                    '用本工具轮询。返回套件状态（PENDING/RUNNING/SUCCESS/FAILED/ABORTED）、'
                    '用例总数/通过数/失败数/跳过数、通过率、耗时、错误信息，以及逐用例结果'
                    '（cases：test_case_id/test_case_name/status/steps/error/时间/截图）'
                    '与逐用例执行记录（case_executions：id/test_case_id/test_case__name/'
                    'status/execution_time/error_message）。'
                    '状态为 PENDING/RUNNING 时请间隔数秒后再次调用。',
        examples=({'execution_id': 42},),
    ),

    # ------------------------- 只读：压测 ------------------------- #
    ToolMeta(
        name='list_perf_scenes', title='压测场景列表', category=CATEGORY_READ,
        domain='perf-testing',
        summary='列出压测项目下的压测场景',
        description='列出指定压测项目下的压测场景（id/name/engine/enabled/created_at）。'
                    '需对该压测项目有访问权限，支持 limit/offset 分页（上限 100），'
                    '结果带 60 秒缓存。',
        examples=({'project_id': 1, 'limit': 20, 'offset': 0},),
    ),
    ToolMeta(
        name='get_report', title='压测报告摘要', category=CATEGORY_READ,
        domain='perf-testing',
        summary='获取压测执行报告摘要',
        description='获取指定压测执行的报告摘要：状态、SLA 结果、结论（verdict）及明细、'
                    '汇总指标、时长与按请求维度的统计（总量/失败/错误率/平均响应/P95/TPS）。'
                    '直接复用执行落库指标，不重新计算。',
        examples=({'execution_id': 42},),
    ),
    ToolMeta(
        name='analyze_failure', title='压测失败 AI 分析', category=CATEGORY_READ,
        domain='perf-testing',
        summary='触发或获取压测失败的 AI 分析',
        description='压测失败 AI 分析：命中缓存时即时返回分析结果（status=completed）；'
                    '未命中时投递 Django-Q2 异步分析任务并返回 status=accepted，'
                    '约 30 秒后再次调用本工具获取结果。队列不可用时报错并提示改用页面 SSE 入口。',
        read_only=False, idempotent=False, open_world=True,
        examples=({'execution_id': 42},),
    ),

    # ------------------- 执行类：preview / confirm 两段（5 组） ------------------- #
    ToolMeta(
        name='preview_run_api_suite', title='预览执行 API 套件', category=CATEGORY_PREVIEW,
        domain='api-testing',
        summary='预览执行接口测试套件（危险操作第一步）',
        description='危险操作第一步：生成执行接口测试套件的影响预览并返回 confirm_token（5 分钟有效）。'
                    '套件由多个场景用例按顺序组成，执行会真实发起 HTTP 调用；'
                    '可选 environment_id 覆盖套件自带执行环境。'
                    '本步骤不执行任何用例，确认执行请调用 confirm_run_api_suite；'
                    '执行后可用 get_api_suite_execution 轮询结果。',
        read_only=False, idempotent=False, paired_with='confirm_run_api_suite',
        examples=({'suite_id': 12, 'environment_id': 3},),
    ),
    ToolMeta(
        name='confirm_run_api_suite', title='确认执行 API 套件', category=CATEGORY_CONFIRM,
        domain='api-testing',
        summary='确认执行接口测试套件（危险操作第二步）',
        description='危险操作第二步：校验 preview_run_api_suite 返回的 confirm_token 后异步执行套件，'
                    '返回套件执行 ID。令牌一次性消费且 5 分钟内有效；'
                    '人工审批模式下返回 awaiting_approval，需轮询 get_approval_status。',
        read_only=False, idempotent=False, paired_with='preview_run_api_suite',
        examples=({'confirm_token': 'cf_xxxxxxxx'},),
    ),
    ToolMeta(
        name='preview_run_api_scenario', title='预览执行接口场景', category=CATEGORY_PREVIEW,
        domain='api-testing',
        summary='预览执行接口场景用例（危险操作第一步）',
        description='危险操作第一步：生成执行接口场景用例的影响预览并返回 confirm_token（5 分钟有效）。'
                    '可选 environment_id 覆盖场景用例自带环境；预览会显示启用的请求数、'
                    '其中写请求（POST/PUT/PATCH/DELETE）数量、执行环境名或「未绑定执行环境'
                    '（使用请求内地址）」，并提示会真实发起 HTTP 调用。'
                    '本步骤不发起任何 HTTP 请求，确认执行请调用 confirm_run_api_scenario。',
        read_only=False, idempotent=False, paired_with='confirm_run_api_scenario',
        examples=({'scenario_case_id': 8, 'environment_id': 3},),
    ),
    ToolMeta(
        name='confirm_run_api_scenario', title='确认执行接口场景', category=CATEGORY_CONFIRM,
        domain='api-testing',
        summary='确认执行接口场景用例（危险操作第二步）',
        description='危险操作第二步：校验令牌后异步执行场景用例，返回执行 ID；'
                    '请用 get_api_scenario_execution 轮询请求级结果。'
                    '令牌一次性消费且 5 分钟内有效；人工审批模式下需轮询 get_approval_status。',
        read_only=False, idempotent=False, paired_with='preview_run_api_scenario',
        examples=({'confirm_token': 'cf_xxxxxxxx'},),
    ),
    ToolMeta(
        name='preview_run_ui_case', title='预览执行 UI 用例', category=CATEGORY_PREVIEW,
        domain='ui-automation',
        summary='预览执行 UI 自动化用例（危险操作第一步）',
        description='危险操作第一步：生成执行 UI 自动化用例的影响预览并返回 confirm_token（5 分钟有效）。'
                    '展示前置执行顺序和拼接后的总步骤数。'
                    '可选执行引擎（playwright/selenium）、浏览器与 headless 模式。'
                    '本步骤不执行任何用例，确认执行请调用 confirm_run_ui_case。',
        read_only=False, idempotent=False, paired_with='confirm_run_ui_case',
        examples=({'case_id': 8, 'engine': 'playwright', 'browser': 'chrome', 'headless': True},),
    ),
    ToolMeta(
        name='confirm_run_ui_case', title='确认执行 UI 用例', category=CATEGORY_CONFIRM,
        domain='ui-automation',
        summary='确认执行 UI 自动化用例（危险操作第二步）',
        description='危险操作第二步：校验 preview_run_ui_case 返回的 confirm_token 后异步执行用例，'
                    '返回执行 ID。令牌一次性消费且 5 分钟内有效；'
                    '人工审批模式下返回 awaiting_approval，需轮询 get_approval_status。',
        read_only=False, idempotent=False, paired_with='preview_run_ui_case',
        examples=({'confirm_token': 'cf_xxxxxxxx'},),
    ),
    ToolMeta(
        name='preview_run_ui_suite', title='预览执行 UI 套件', category=CATEGORY_PREVIEW,
        domain='ui-automation',
        summary='预览执行 UI 自动化套件（危险操作第一步）',
        description='危险操作第一步：生成执行 UI 自动化套件的影响预览并返回 confirm_token（5 分钟有效）。'
                    '按主用例展示前置执行顺序和拼接后的总步骤数。'
                    '可选引擎（playwright/selenium）、浏览器、headless 与登录态 storage_state_id。'
                    '本步骤不启动浏览器，确认执行请调用 confirm_run_ui_suite；'
                    '执行后可用 get_ui_suite_execution 轮询结果。',
        read_only=False, idempotent=False, paired_with='confirm_run_ui_suite',
        examples=({'suite_id': 5, 'engine': 'playwright', 'browser': 'chrome', 'headless': True},),
    ),
    ToolMeta(
        name='confirm_run_ui_suite', title='确认执行 UI 套件', category=CATEGORY_CONFIRM,
        domain='ui-automation',
        summary='确认执行 UI 自动化套件（危险操作第二步）',
        description='危险操作第二步：校验令牌后异步执行套件，返回套件执行 ID；'
                    '请用 get_ui_suite_execution 轮询结果。令牌一次性消费且 5 分钟内有效；'
                    '人工审批模式下需轮询 get_approval_status。',
        read_only=False, idempotent=False, paired_with='preview_run_ui_suite',
        examples=({'confirm_token': 'cf_xxxxxxxx'},),
    ),
    ToolMeta(
        name='preview_run_perf_scene', title='预览发起压测', category=CATEGORY_PREVIEW,
        domain='perf-testing',
        summary='预览发起压测（危险操作第一步）',
        description='危险操作第一步：生成发起压测的影响预览并返回 confirm_token（5 分钟有效）。'
                    '本步骤不产生任何压测流量，确认执行请调用 confirm_run_perf_scene。',
        read_only=False, idempotent=False, paired_with='confirm_run_perf_scene',
        examples=({'scene_id': 3},),
    ),
    ToolMeta(
        name='confirm_run_perf_scene', title='确认发起压测', category=CATEGORY_CONFIRM,
        domain='perf-testing',
        summary='确认发起压测（危险操作第二步）',
        description='危险操作第二步：校验 preview_run_perf_scene 返回的 confirm_token 后异步发起压测，'
                    '返回执行 ID。令牌一次性消费且 5 分钟内有效；'
                    '人工审批模式下返回 awaiting_approval，需轮询 get_approval_status。',
        read_only=False, idempotent=False, paired_with='preview_run_perf_scene',
        examples=({'confirm_token': 'cf_xxxxxxxx'},),
    ),

    # ------------------- 创建类：preview / confirm 两段（4 组） ------------------- #
    ToolMeta(
        name='preview_create_testcase', title='预览创建用例', category=CATEGORY_PREVIEW,
        domain='testcases',
        summary='预览创建功能测试用例（危险操作第一步）',
        description='危险操作第一步：生成创建功能测试用例的影响预览并返回 confirm_token（5 分钟有效）。'
                    'data 结构：{title, description?, notes?, preconditions?, '
                    'steps（[{action, expected}]，必填，一条步骤对应一条预期结果；'
                    '单条步骤的 action 与 expected 可以只填一项；'
                    'priority?（low/medium/high/critical，或中文 低/中/高/紧急）, '
                    'status?（active/deprecated，默认 active）, test_type?, tags?, module_id? 或 module_path?'
                    '（「父模块/子模块」路径，只知模块名时用它；路径天然消除同名歧义）, '
                    'create_missing?（末级模块不存在时是否自动创建，默认 false）, '
                    'assignee_id?, version_ids?}。'
                    '本步骤不落库，确认创建请调用 confirm_create_testcase。',
        read_only=False, idempotent=False, paired_with='confirm_create_testcase',
        examples=({'project_id': 1,
                   'data': {'title': '登录成功', 'priority': 'high',
                            'module_id': 3, 'tags': ['登录'],
                            'steps': [{'action': '输入账号密码并点击登录', 'expected': '登录成功'}]}},),
    ),
    ToolMeta(
        name='confirm_create_testcase', title='确认创建用例', category=CATEGORY_CONFIRM,
        domain='testcases',
        summary='确认创建功能测试用例（危险操作第二步）',
        description='危险操作第二步：校验 preview_create_testcase 返回的 confirm_token 后创建用例，'
                    '返回 testcase_id。令牌一次性消费且 5 分钟内有效；'
                    '人工审批模式下返回 awaiting_approval，需轮询 get_approval_status。',
        read_only=False, idempotent=False, paired_with='preview_create_testcase',
        examples=({'confirm_token': 'cf_xxxxxxxx'},),
    ),
    ToolMeta(
        name='preview_create_ui_case', title='预览新建关联 UI 用例', category=CATEGORY_PREVIEW,
        domain='ui-automation',
        summary='预览新建 UI 自动化用例并关联功能用例（危险操作第一步）',
        description='危险操作第一步：生成新建 UI 自动化用例的影响预览并返回 confirm_token（5 分钟有效）。'
                    'data：{name, description?, folder_id? 或 folder_path?'
                    '（「父目录/子目录」路径，只知目录名时用它）, '
                    'create_missing?（末级目录不存在时是否自动创建，默认 false）, '
                    'priority?（high/medium/low，或中文 高/中/低）, '
                    'status?, prerequisite_case_ids?（同项目有步骤、无前置的用例 ID 有序数组）, steps?: '
                    '[{action_type, element_id?, input_value?, action_params?, wait_time?, '
                    'assert_type?, assert_value?, description?}]}；'
                    'test_case_id 传入功能测试用例 ID 时创建后自动建立 UI 自动化关联；'
                    '该功能用例已有同类型关联时确认会被拒绝，确需替换须显式传 replace_link=true。'
                    '步骤元素必须属于该 UI 项目（可从 list_ui_elements 获取）；'
                    '元素定位器未验证时确认结果会带 warnings 提示可能执行失败。本步骤不落库。',
        read_only=False, idempotent=False, paired_with='confirm_create_ui_case',
        examples=({'project_id': 3, 'test_case_id': 101,
                   'data': {'name': '登录-正常登录', 'priority': 'high', 'status': 'ready',
                            'steps': [{'action_type': 'fill', 'element_id': 12,
                                       'input_value': 'admin'},
                                      {'action_type': 'click', 'element_id': 13}]}},),
    ),
    ToolMeta(
        name='confirm_create_ui_case', title='确认新建关联 UI 用例', category=CATEGORY_CONFIRM,
        domain='ui-automation',
        summary='确认新建 UI 自动化用例并关联功能用例（危险操作第二步）',
        description='危险操作第二步：校验令牌后创建 UI 自动化用例（含步骤）并按需建立与功能用例的关联，'
                    '返回 case_id 与 automation_link；步骤元素定位器未验证时附 warnings。'
                    '功能用例已有同类型关联且未传 replace_link=true 时整体拒绝（不留孤儿用例）。'
                    '令牌一次性消费且 5 分钟内有效；'
                    '人工审批模式下需轮询 get_approval_status。',
        read_only=False, idempotent=False, paired_with='preview_create_ui_case',
        examples=({'confirm_token': 'cf_xxxxxxxx'},),
    ),
    ToolMeta(
        name='preview_create_ui_element', title='预览新建元素', category=CATEGORY_PREVIEW,
        domain='ui-automation',
        summary='预览新建 UI 元素（危险操作第一步）',
        description='危险操作第一步：生成新建 UI 元素的影响预览并返回 confirm_token（5 分钟有效）。'
                    'data：{name, element_type?（INPUT/BUTTON/LINK/DROPDOWN/CHECKBOX/RADIO/TEXT/'
                    'IMAGE/CONTAINER/TABLE/FORM/MODAL，默认 BUTTON）, '
                    'page?, group_id? 或 group_path?（「父分组/子分组」路径，只知分组名时用它，'
                    '优先于 page 的前缀启发式）, create_missing?（末级分组不存在时是否自动创建，默认 false）, '
                    'locator_strategy（策略 ID 或名称，如 CSS/XPath/text）, locator_value, '
                    'locator_options?, backup_locators?: [{strategy, value}], description?, '
                    'component_name?, wait_timeout?, order?}。'
                    'page 未配合 group_id/group_path 时自动挂到同名页面分组；'
                    '同项目内「定位策略 + 定位值 + 定位选项」完全相同的元素直接复用（reused=true）。'
                    '组装 UI 用例步骤前先用 list_ui_elements 查已有元素，缺失时再调用本工具。',
        read_only=False, idempotent=False, paired_with='confirm_create_ui_element',
        examples=({'project_id': 3,
                   'data': {'name': '登录按钮', 'element_type': 'BUTTON', 'page': '登录页',
                            'locator_strategy': 'CSS', 'locator_value': '#login-btn'}},),
    ),
    ToolMeta(
        name='confirm_create_ui_element', title='确认新建元素', category=CATEGORY_CONFIRM,
        domain='ui-automation',
        summary='确认新建 UI 元素（危险操作第二步）',
        description='危险操作第二步：校验令牌后创建元素，返回 element_id、reused 标记'
                    '（reused=true 表示命中已有元素、未新建）、validation_status 与 warning。'
                    '平台暂无真实 DOM 校验能力（validate_locator 为模拟实现），'
                    'validation_status 非 VALID 时 warning 会提示「定位器未经验证」，'
                    '请确认 selector 来自录制脚本、元素库或人工确认，否则用例可能执行失败。'
                    '令牌一次性消费且 5 分钟内有效；人工审批模式下需轮询 get_approval_status。',
        read_only=False, idempotent=False, paired_with='preview_create_ui_element',
        examples=({'confirm_token': 'cf_xxxxxxxx'},),
    ),
    ToolMeta(
        name='preview_create_api_scenario_case', title='预览新建关联接口场景',
        category=CATEGORY_PREVIEW,
        domain='api-testing',
        summary='预览新建接口场景用例并关联功能用例（危险操作第一步）',
        description='危险操作第一步：生成新建接口场景用例的影响预览并返回 confirm_token（5 分钟有效）。'
                    'data：{name, description?, folder_id? 或 folder_path?'
                    '（「父目录/子目录」路径，只知目录名时用它）, '
                    'create_missing?（末级目录不存在时是否自动创建，默认 false）, '
                    'environment_id?, steps: 场景步骤树节点数组；'
                    'test_case_id 传入功能测试用例 ID 时创建后自动建立接口场景关联；'
                    '该功能用例已有同类型关联时确认会被拒绝，确需替换须显式传 replace_link=true。'
                    '本步骤不落库。',
        read_only=False, idempotent=False, paired_with='confirm_create_api_scenario_case',
        examples=({'project_id': 2, 'test_case_id': 101,
                   'data': {'name': '下单主流程', 'environment_id': 4,
                            'steps': []}},),
    ),
    ToolMeta(
        name='confirm_create_api_scenario_case', title='确认新建关联接口场景',
        category=CATEGORY_CONFIRM,
        domain='api-testing',
        summary='确认新建接口场景用例并关联功能用例（危险操作第二步）',
        description='危险操作第二步：校验令牌后创建接口场景用例（含步骤树）并按需建立与功能用例的关联，'
                    '返回 scenario_case_id 与 automation_link。'
                    '功能用例已有同类型关联且未传 replace_link=true 时整体拒绝（不留孤儿场景）。'
                    '令牌一次性消费且 5 分钟内有效；'
                    '人工审批模式下需轮询 get_approval_status。',
        read_only=False, idempotent=False, paired_with='preview_create_api_scenario_case',
        examples=({'confirm_token': 'cf_xxxxxxxx'},),
    ),
    ToolMeta(
        name='preview_create_api_request', title='预览新建接口请求', category=CATEGORY_PREVIEW,
        domain='api-testing',
        summary='预览新建接口请求（危险操作第一步）',
        description='危险操作第一步：生成新建接口请求的影响预览并返回 confirm_token（5 分钟有效）。'
                    'data：{name, method?（默认 GET）, url, '
                    'collection_id? 或 collection_path?（「父集合/子集合」路径）或 collection_name?'
                    '（顶层名称，不存在时自动新建该集合）, '
                    'create_missing?（collection_path 末级不存在时是否自动创建，默认 false）, '
                    'description?, request_type?, headers?, '
                    'params?, body?, auth?, assertions?, extractors?, scripts?, '
                    'script_language?, path_params?, settings?, order?}。集合是请求的归属目录，场景用例与 '
                    'list_api_requests 都按集合所属项目过滤，所以必须落到集合下。'
                    '组装场景用例前先用 list_api_requests 查已有接口，缺失时再调用本工具。',
        read_only=False, idempotent=False, paired_with='confirm_create_api_request',
        examples=({'project_id': 2,
                   'data': {'name': '登录接口', 'method': 'POST',
                            'url': '{{base_url}}/api/login',
                            'collection_name': '用户模块',
                            'body': {'username': 'admin', 'password': '123456'}}},),
    ),
    ToolMeta(
        name='confirm_create_api_request', title='确认新建接口请求', category=CATEGORY_CONFIRM,
        domain='api-testing',
        summary='确认新建接口请求（危险操作第二步）',
        description='危险操作第二步：校验令牌后创建接口请求，返回 request_id、所属集合'
                    '（collection_created=true 表示顺带新建了集合）与 similar_requests'
                    '（同 method + url 的既有请求，用于判断是否重复）。'
                    '令牌一次性消费且 5 分钟内有效；人工审批模式下需轮询 get_approval_status。',
        read_only=False, idempotent=False, paired_with='preview_create_api_request',
        examples=({'confirm_token': 'cf_xxxxxxxx'},),
    ),
    ToolMeta(
        name='preview_import_recorded_script', title='预览导入录制脚本', category=CATEGORY_PREVIEW,
        domain='ui-automation',
        summary='预览导入 Python Playwright 录制脚本',
        description='校验项目权限、脚本大小、Python 语法及脚本安全规则，返回导入摘要与 confirm_token（5 分钟有效）。'
                    'content 为 UTF-8 Python Playwright 脚本文本，最大 2MB；本步骤不创建脚本。'
                    '确认导入请调用 confirm_import_recorded_script；人工审批模式下还需轮询 get_approval_status。',
        read_only=False, idempotent=False, paired_with='confirm_import_recorded_script',
        examples=({'project_id': 3,
                   'content': 'from playwright.sync_api import sync_playwright\n'},),
    ),
    ToolMeta(
        name='confirm_import_recorded_script', title='确认导入录制脚本', category=CATEGORY_CONFIRM,
        domain='ui-automation',
        summary='确认创建 UI 自动化录制脚本',
        description='校验 preview_import_recorded_script 返回的 confirm_token 后创建 Python Playwright 录制脚本，'
                    '返回脚本 ID 与内容摘要。令牌一次性消费且 5 分钟内有效；'
                    '人工审批模式下返回 awaiting_approval，需轮询 get_approval_status。',
        read_only=False, idempotent=False, paired_with='preview_import_recorded_script',
        examples=({'confirm_token': 'cf_xxxxxxxx'},),
    ),

    # ------------------- 更新类：preview / confirm 两段（4 组） ------------------- #
    ToolMeta(
        name='preview_update_testcase', title='预览更新功能用例', category=CATEGORY_PREVIEW,
        domain='testcases',
        summary='预览更新功能测试用例（危险操作第一步）',
        description='危险操作第一步：生成更新功能测试用例的影响预览并返回 confirm_token（5 分钟有效）。'
                    'data 为需要更新的字段集合（未提供的字段保持不变）：{title?, description?, '
                    'notes?, preconditions?, steps? 或 step_ops?, '
                    'priority?（low/medium/high/critical，或中文 低/中/高/紧急）, status?（active/deprecated）, '
                    'test_type?, tags?, module_id? 或 module_path?（「父模块/子模块」）, '
                    'create_missing?, assignee_id?, version_ids?}。'
                    'steps 为完整列表 [{id?, sort_order?, action, expected}]，带 id 更新、不带 id 新建、'
                    '遗漏的旧步骤删除，[] 清空。局部编辑使用非空 step_ops 数组，与 steps 互斥。'
                    '先用 get_testcase 获取步骤 ID。支持 {op:"update",step_id,changes:{action?,expected?}}、'
                    '{op:"delete",step_id}、{op:"insert",step:{action?,expected?},before_step_id? 或 after_step_id?}。'
                    '默认追加，同一位置按请求顺序插入。未传字段保留，空字符串清空，操作与预期不能同时为空。'
                    '不可重复修改或删除同一步骤，也不可在待删除步骤旁定位。删除步骤会删除其关联执行结果。',
        read_only=False, idempotent=False, paired_with='confirm_update_testcase',
        examples=({'testcase_id': 101, 'data': {'step_ops': [
            {'op': 'update', 'step_id': 3, 'changes': {'expected': '登录成功并跳转首页'}},
        ]}}, {'testcase_id': 101, 'data': {'priority': 'high', 'status': 'active', 'tags': ['回归']}}),
    ),
    ToolMeta(
        name='confirm_update_testcase', title='确认更新功能用例', category=CATEGORY_CONFIRM,
        domain='testcases',
        summary='确认更新功能测试用例（危险操作第二步）',
        description='危险操作第二步：校验令牌后更新功能测试用例，返回变更字段和步骤增删改数量。'
                    'step_ops 按最新步骤重新校验，另返回 created_step_ids、updated_step_ids（含重排）、deleted_step_ids。'
                    '令牌一次性消费且 5 分钟内有效；人工审批模式下需轮询 get_approval_status。',
        read_only=False, idempotent=False, destructive=True,
        paired_with='preview_update_testcase',
        examples=({'confirm_token': 'cf_xxxxxxxx'},),
    ),
    ToolMeta(
        name='preview_update_ui_case', title='预览更新 UI 用例', category=CATEGORY_PREVIEW,
        domain='ui-automation',
        summary='预览更新 UI 自动化用例（危险操作第一步）',
        description='预览更新 UI 用例，返回步骤增删改差异及 confirm_token（5 分钟有效）。'
                    'prerequisite_case_ids 为有序前置用例 ID 数组，省略保留，[] 清空，不允许嵌套。'
                    'data 支持 name/description/folder_id 或 folder_path/create_missing/'
                    'priority（high/medium/low 或 高/中/低）/status（draft/ready/running/passed/failed）。'
                    'steps 为完整列表：带 id 更新、不带 id 新增、未提交的删除，[] 清空，按数组顺序重排并保留 ID。'
                    'step_ops 为非空显式操作数组，与 steps 互斥，不涉及的步骤保留：'
                    '{op:"update",step_id,changes:{字段}}、{op:"delete",step_id}、'
                    '{op:"insert",step:{新步骤},before_step_id? 或 after_step_id?}；'
                    '不指定位置则追加，同一位置多次插入按请求顺序排列。'
                    'step/changes 支持 action_type/element_id/input_value/action_params/wait_time/'
                    'assert_type/assert_value/description；新增必须提供 action_type。'
                    '未传字段保留，文本清空用空字符串，element_id 清空用 null，action_params 整对象替换，'
                    'wait_time 为非负整数毫秒。先用 get_ui_case 获取步骤 ID，目标和定位步骤必须属于本用例，'
                    '不能重复修改/删除同一步骤或以待删除步骤为插入位置。'
                    '全部操作同事务执行，不进行版本检查；预览不修改用例。',
        read_only=False, idempotent=False, paired_with='confirm_update_ui_case',
        examples=({'case_id': 8, 'data': {'step_ops': [
            {'op': 'update', 'step_id': 101, 'changes': {'input_value': '新内容'}},
            {'op': 'insert', 'after_step_id': 101, 'step': {'action_type': 'wait', 'wait_time': 500}},
        ]}},),
    ),
    ToolMeta(
        name='confirm_update_ui_case', title='确认更新 UI 用例', category=CATEGORY_CONFIRM,
        domain='ui-automation',
        summary='确认更新 UI 自动化用例（危险操作第二步）',
        description='校验令牌及步骤目标后原子更新 UI 用例，返回 updated_fields、'
                    'steps_created/steps_updated/steps_deleted 及 created_step_ids/updated_step_ids/deleted_step_ids；'
                    '修改统计包含重排。'
                    '令牌一次性消费且 5 分钟内有效；人工审批模式下需轮询 get_approval_status。',
        read_only=False, idempotent=False, destructive=True,
        paired_with='preview_update_ui_case',
        examples=({'confirm_token': 'cf_xxxxxxxx'},),
    ),
    ToolMeta(
        name='preview_update_api_scenario_case', title='预览更新接口场景',
        category=CATEGORY_PREVIEW,
        domain='api-testing',
        summary='预览更新接口场景用例（危险操作第一步）',
        description='预览更新接口场景，返回具体步骤差异和 confirm_token（5 分钟有效）。'
                    'data 支持 name/description/folder_id 或 folder_path/create_missing/environment_id。'
                    'steps 为完整扁平步骤树：按 UUID 同步，保留 ID，未提交的删除，[] 清空。'
                    'step_ops 与 steps 互斥：{op:"update",step_id,changes:{字段}}、{op:"delete",step_id}、'
                    '{op:"insert",step:{type,id?,name?,enabled?,config?,source_type?,source_id?},'
                    'parent_id?,before_step_id? 或 after_step_id?}。不传 id 时预览生成 UUID；'
                    '定位步骤决定父节点，显式 parent_id 必须匹配，不传位置则追加至指定父容器，'
                    'parent_id 不传或 null 表示根，同一位置多次插入保持请求顺序。'
                    'changes 只允许 name/enabled/config/source_type/source_id，config 整对象替换，其他字段保留；'
                    'name 能否修改由步骤类型决定，系统名称不可改。'
                    '删除容器含子树，删除 If 含配对 Else 子树，删除 Else 保留 If；'
                    'If/Else enabled 同步，冲突报错，不能插入到配对节点之间。'
                    '用 get_api_scenario_case 获取 UUID；父节点和定位步骤须已存在且不在删除范围，'
                    '不能重复修改/删除或修改待删除子树内步骤，新增容器的子步骤须下一次提交或使用完整 steps。'
                    '确认时重新校验并同事务提交，不检查版本。',
        read_only=False, idempotent=False, paired_with='confirm_update_api_scenario_case',
        examples=({'scenario_case_id': 8, 'data': {'step_ops': [
            {'op': 'insert', 'step': {'type': 'wait', 'config': {'duration_ms': 500}}},
        ]}},),
    ),
    ToolMeta(
        name='confirm_update_api_scenario_case', title='确认更新接口场景',
        category=CATEGORY_CONFIRM,
        domain='api-testing',
        summary='确认更新接口场景用例（危险操作第二步）',
        description='确认并原子更新接口场景，返回 updated_fields、steps_created/steps_updated/steps_deleted、'
                    'created_step_ids/updated_step_ids/deleted_step_ids（UUID，含重排及级联变化）。'
                    '令牌一次性消费且 5 分钟内有效；人工审批模式下需轮询 get_approval_status。',
        read_only=False, idempotent=False, destructive=True,
        paired_with='preview_update_api_scenario_case',
        examples=({'confirm_token': 'cf_xxxxxxxx'},),
    ),
    ToolMeta(
        name='preview_update_ui_element', title='预览更新元素', category=CATEGORY_PREVIEW,
        domain='ui-automation',
        summary='预览更新 UI 元素（危险操作第一步）',
        description='危险操作第一步：生成更新 UI 元素的影响预览并返回 confirm_token（5 分钟有效）。'
                    'data：{name?, description?, page?, component_name?, element_type?, '
                    'locator_strategy?（策略 ID 或名称，如 CSS/XPath/text）, locator_value?, '
                    'locator_options?, backup_locators?, group_id?, parent_element_id?, '
                    'wait_timeout?, order?, is_visible?, is_enabled?, force_action?}。本步骤不修改数据。',
        read_only=False, idempotent=False, paired_with='confirm_update_ui_element',
        examples=({'element_id': 12,
                   'data': {'locator_strategy': 'CSS', 'locator_value': '#login-btn',
                            'wait_timeout': 10}},),
    ),
    ToolMeta(
        name='confirm_update_ui_element', title='确认更新元素', category=CATEGORY_CONFIRM,
        domain='ui-automation',
        summary='确认更新 UI 元素（危险操作第二步）',
        description='危险操作第二步：校验令牌后更新元素，返回变更字段与最新定位信息。'
                    '令牌一次性消费且 5 分钟内有效；人工审批模式下需轮询 get_approval_status。',
        read_only=False, idempotent=False, destructive=True,
        paired_with='preview_update_ui_element',
        examples=({'confirm_token': 'cf_xxxxxxxx'},),
    ),

    # ------------------------- 测试计划（preview → confirm） ------------------------- #
    ToolMeta(
        name='preview_create_test_plan', title='预览创建测试计划', category=CATEGORY_PREVIEW,
        domain='executions',
        summary='预览创建测试计划（危险操作第一步）',
        description='危险操作第一步：校验参数并返回影响预览与 confirm_token（5 分钟有效），本步骤不落库。'
                    'data：{name（必填）, description?, projects: [项目 ID]（必填，至少一个，须有访问权限）, '
                    'testcases?: [功能用例 ID]（须属于所选项目）, assignees?: [用户 ID], '
                    'version?: 版本 ID, is_active?（默认 true）}。'
                    '创建后每个关联项目生成一条执行记录，用例按所属项目归入对应执行记录；'
                    'assignees 恰好一人时，该人自动成为各执行用例的默认执行人，否则使用操作发起用户。'
                    '参数或权限有问题时本步骤直接报错，不生成待确认记录。',
        read_only=False, idempotent=False, paired_with='confirm_create_test_plan',
        examples=({'data': {'name': '版本回归计划', 'projects': [1],
                            'testcases': [101, 102], 'assignees': [2]}},),
    ),
    ToolMeta(
        name='confirm_create_test_plan', title='确认创建测试计划', category=CATEGORY_CONFIRM,
        domain='executions',
        summary='确认创建测试计划（危险操作第二步）',
        description='危险操作第二步：校验令牌后创建测试计划并生成各项目的执行记录'
                    '（计划、执行记录、执行用例同事务落库），返回 plan_id、test_run_ids 与用例数。'
                    '令牌一次性消费且 5 分钟内有效；人工审批模式下需轮询 get_approval_status。',
        read_only=False, idempotent=False, paired_with='preview_create_test_plan',
        examples=({'confirm_token': 'cf_xxxxxxxx'},),
    ),
    ToolMeta(
        name='preview_update_test_plan', title='预览修改测试计划', category=CATEGORY_PREVIEW,
        domain='executions',
        summary='预览修改测试计划（危险操作第一步）',
        description='危险操作第一步：校验参数并返回影响预览（含将被移除的执行用例数、'
                    '其中已有执行结果的条数）与 confirm_token（5 分钟有效），本步骤不修改数据。'
                    'data 只需包含要改的字段，未传的保持原样：{name?, description?, is_active?, '
                    'version?（null 表示不关联版本）, assignees?: [用户 ID]（整体替换，[] 清空）, '
                    'projects?: [项目 ID]（整体替换，至少一个；被移除项目的执行记录与结果一并删除）, '
                    'testcases?: [功能用例 ID]（整体替换：不在数组里的执行用例及其结果会被删除）, '
                    'add_testcases? / remove_testcases?: [功能用例 ID]（增量增删，不能与 testcases 同用）, '
                    'executor_id?: 用户 ID（仅指定本次新增用例的执行人）}。'
                    'executor_id 不传或 null 时使用默认规则：更新后计划恰好指派一人则取该人，否则取操作发起用户。'
                    '指定用户须存在且启用，与页面批量指派规则一致，不会自动修改计划指派名单。'
                    '已有用例不重新指派，该参数不会成为后续默认值；预览显示新增数量和指定执行人。'
                    '只想增删个别用例时用 add_testcases / remove_testcases，其余用例的执行结果不受影响。'
                    '增删项目或用例时要求对涉及的项目有访问权限。',
        read_only=False, idempotent=False, paired_with='confirm_update_test_plan',
        examples=({'plan_id': 42, 'data': {'name': '回归计划-v2', 'is_active': True}},
                  {'plan_id': 42, 'data': {'add_testcases': [105], 'remove_testcases': [101]}},
                  {'plan_id': 42, 'data': {'add_testcases': [105, 106], 'executor_id': 2}}),
    ),
    ToolMeta(
        name='confirm_update_test_plan', title='确认修改测试计划', category=CATEGORY_CONFIRM,
        domain='executions',
        summary='确认修改测试计划（危险操作第二步）',
        description='危险操作第二步：校验令牌后修改测试计划并同步各项目执行记录，'
                    '返回变更字段与实际增删的项目、执行用例数。'
                    '令牌一次性消费且 5 分钟内有效；人工审批模式下需轮询 get_approval_status。',
        read_only=False, idempotent=False, destructive=True,
        paired_with='preview_update_test_plan',
        examples=({'confirm_token': 'cf_xxxxxxxx'},),
    ),

    ToolMeta(
        name='preview_update_test_plan_results', title='预览修改计划用例执行结果',
        category=CATEGORY_PREVIEW, domain='executions',
        summary='预览单条或批量修改执行状态、实际结果与备注',
        description='传入 plan_id 和 results（1～100 项），每项包含 run_case_id 及至少一个结果字段：'
                    'status（untested/passed/failed/blocked/skipped）、actual_result、comments、step_results。'
                    'step_results 为 [{step_id, status?, actual_result?}]，step_id 来自 get_testcase；'
                    '步骤只记录当前结果，未测试仅用于初始化，不支持重置，不要求填写原因。'
                    'run_case_id 来自 get_test_plan，不是功能用例 testcase_id。'
                    '未传字段保持原值，空字符串清空文本，不接受 null、重复 ID 或跨计划目标。'
                    '计划创建者/指派人可更新整个计划，项目成员仅可更新自己项目的执行用例。'
                    '返回变更前后预览及 5 分钟有效的 confirm_token；结果发生变化时须重新预览。',
        read_only=False, idempotent=False, paired_with='confirm_update_test_plan_results',
        examples=({'plan_id': 42, 'results': [
            {'run_case_id': 301, 'status': 'passed', 'actual_result': '登录成功'},
            {'run_case_id': 302, 'status': 'failed', 'comments': '错误密码未显示提示'},
        ]},),
    ),
    ToolMeta(
        name='confirm_update_test_plan_results', title='确认修改计划用例执行结果',
        category=CATEGORY_CONFIRM, domain='executions',
        summary='确认写入执行结果和历史，整批成功或整批回滚',
        description='校验一次性令牌、最新权限、归属和预览快照后写入结果与执行历史。'
                    '保留已有执行人，未指派时使用原操作发起人；执行时间由服务端生成，不接受客户端指定执行人。'
                    '返回 plan_id、updated 和更新后的 items。人工审批模式下需轮询 get_approval_status；'
                    '成功后使用 get_test_plan 查看最新执行进度。',
        read_only=False, idempotent=False, destructive=True,
        paired_with='preview_update_test_plan_results',
        examples=({'confirm_token': 'cf_xxxxxxxx'},),
    ),

    # ------------------------- 用例评审（preview → confirm） ------------------------- #
    ToolMeta(
        name='preview_create_review', title='预览创建评审', category=CATEGORY_PREVIEW,
        domain='reviews', summary='预览创建用例评审',
        description='data 必填 title、projects（可访问的项目 ID 数组）、testcases（所选项目的功能用例 ID 数组）、'
                    'reviewers（启用的用户 ID 数组），每个数组至少一项。可选 description、priority'
                    '（low/medium/high/urgent）、deadline（ISO 8601 时间）和 template（启用的模板 ID）。'
                    '返回影响预览与 5 分钟有效的 confirm_token。',
        read_only=False, idempotent=False, paired_with='confirm_create_review',
        examples=({'data': {'title': '登录用例评审', 'projects': [1],
                            'testcases': [101, 102], 'reviewers': [2]}},),
    ),
    ToolMeta(
        name='confirm_create_review', title='确认创建评审', category=CATEGORY_CONFIRM,
        domain='reviews', summary='确认创建用例评审',
        description='凭预览令牌创建待评审记录并分配评审人，返回 review_id、标题、状态、项目 ID、'
                    '用例数和评审人 ID。人工审批模式下可用 get_approval_status 查询结果。',
        read_only=False, idempotent=False, paired_with='preview_create_review',
        examples=({'confirm_token': 'cf_xxxxxxxx'},),
    ),
    ToolMeta(
        name='preview_update_review', title='预览修改评审', category=CATEGORY_PREVIEW,
        domain='reviews',
        summary='预览修改用例评审（危险操作第一步）',
        description='危险操作第一步：校验参数并返回影响预览与 confirm_token（5 分钟有效），本步骤不修改数据。'
                    '仅评审创建人可修改，且评审须处于待评审 / 评审中。'
                    'data 只需包含要改的字段，未传的保持原样：{title?, description?, '
                    'priority?（low/medium/high/urgent）, deadline?（ISO 8601 时间，null 清空）, '
                    'template?（评审模板 ID，null 清空）, projects?: [项目 ID]（整体替换，至少一个）, '
                    'add_testcases?: [功能用例 ID]（增量新增，已关联用例按幂等处理；须属于更新后的评审项目）, '
                    'remove_testcases?: [功能用例 ID]（增量移除，必须已关联且至少保留一条用例）, '
                    'reviewers?: [用户 ID]（整体替换，至少一个）}。'
                    'add_testcases 与 remove_testcases 可单独或同时传入，不能对同一用例同时操作；'
                    'data.testcases 不支持全量替换。'
                    'reviewers 按差量同步：留在名单里的评审人保留已提交的结论，'
                    '被移除的评审人其结论一并删除（预览会给出数量）。'
                    '评审状态由评审人提交结论后自动流转，不支持直接修改。',
        read_only=False, idempotent=False, paired_with='confirm_update_review',
        examples=({'review_id': 42, 'data': {'title': '登录模块用例评审', 'priority': 'high'}},
                  {'review_id': 42, 'data': {'reviewers': [2, 5]}}),
    ),
    ToolMeta(
        name='confirm_update_review', title='确认修改评审', category=CATEGORY_CONFIRM,
        domain='reviews',
        summary='确认修改用例评审（危险操作第二步）',
        description='危险操作第二步：校验令牌后修改评审，返回变更字段与实际增删的项目、用例、评审人。'
                    '令牌一次性消费且 5 分钟内有效；人工审批模式下需轮询 get_approval_status。',
        read_only=False, idempotent=False, destructive=True,
        paired_with='preview_update_review',
        examples=({'confirm_token': 'cf_xxxxxxxx'},),
    ),
    ToolMeta(
        name='preview_add_review_comment', title='预览添加评审意见', category=CATEGORY_PREVIEW,
        domain='reviews',
        summary='预览添加评审意见（危险操作第一步）',
        description='危险操作第一步：校验参数并返回预览与 confirm_token（5 分钟有效），本步骤不落库。'
                    'comment_type：general（整体意见，不能传 testcase_id）/ testcase（用例意见）/ '
                    'step（步骤意见，可用 step_number 指明步骤序号）；用例意见与步骤意见必须传 '
                    'testcase_id，且该用例须属于这个评审。content 不能为空。'
                    '能查看该评审的用户（创建人、评审人、关联项目成员）都可以添加意见；'
                    '评审须处于待评审 / 评审中，评审结束后不能再添加。',
        read_only=False, idempotent=False, paired_with='confirm_add_review_comment',
        examples=(
            {'review_id': 42, 'content': '整体方案覆盖完整'},
            {'review_id': 42, 'comment_type': 'testcase', 'testcase_id': 101,
             'content': '请补充异常场景'},
        ),
    ),
    ToolMeta(
        name='confirm_add_review_comment', title='确认添加评审意见', category=CATEGORY_CONFIRM,
        domain='reviews',
        summary='确认添加评审意见（危险操作第二步）',
        description='危险操作第二步：校验令牌后添加评审意见，返回 comment_id。'
                    '令牌一次性消费且 5 分钟内有效；人工审批模式下需轮询 get_approval_status。',
        read_only=False, idempotent=False, paired_with='preview_add_review_comment',
        examples=({'confirm_token': 'cf_xxxxxxxx'},),
    ),
    ToolMeta(
        name='preview_update_review_comment', title='预览修改评审意见', category=CATEGORY_PREVIEW,
        domain='reviews',
        summary='预览修改评审意见或其解决状态（危险操作第一步）',
        description='危险操作第一步：校验参数并返回预览与 confirm_token（5 分钟有效），本步骤不修改数据。'
                    'data 只需包含要改的字段：{content?, '
                    'comment_type?（general/testcase/step）, testcase?（功能用例 ID，须属于该评审；'
                    'null 解除关联）, step_number?, is_resolved?（true 标记已解决 / false 重新打开）}。'
                    '内容类字段只有意见作者能改；is_resolved 意见作者和评审创建人都能改。'
                    '评审须处于待评审 / 评审中，评审结束后意见及其解决状态都不能再改。'
                    '改成整体意见（general）时会自动解除用例关联；意见不能移动到其他评审。',
        read_only=False, idempotent=False, paired_with='confirm_update_review_comment',
        examples=({'comment_id': 9, 'data': {'content': '请补充边界条件'}},
                  {'comment_id': 9, 'data': {'is_resolved': True}}),
    ),
    ToolMeta(
        name='confirm_update_review_comment', title='确认修改评审意见', category=CATEGORY_CONFIRM,
        domain='reviews',
        summary='确认修改评审意见（危险操作第二步）',
        description='危险操作第二步：校验令牌后修改评审意见，返回变更字段与最新的意见类型、关联用例、解决状态。'
                    '令牌一次性消费且 5 分钟内有效；人工审批模式下需轮询 get_approval_status。',
        read_only=False, idempotent=False, destructive=True,
        paired_with='preview_update_review_comment',
        examples=({'confirm_token': 'cf_xxxxxxxx'},),
    ),

    # ------------------------- 审批查询（1） ------------------------- #
    ToolMeta(
        name='get_approval_status', title='审批状态查询', category=CATEGORY_APPROVAL,
        domain='platform',
        summary='查询危险操作的人工审批状态',
        description='只读查询危险操作的人工审批状态，供 Agent 轮询：confirm_* 返回 awaiting_approval 后，'
                    '用同一 confirm_token 反复调用本工具，直至返回 approved（附执行结果）/ '
                    'rejected / expired。',
        examples=({'confirm_token': 'cf_xxxxxxxx'},),
    ),
]

#: 工具注册表：name -> ToolMeta
TOOL_REGISTRY = {meta.name: meta for meta in _TOOLS}


def get_tool_meta(name: str):
    """按工具名获取元数据，未登记返回 None。"""
    return TOOL_REGISTRY.get(name)


def catalog_summary() -> dict:
    """目录汇总：总数 + 分类计数。"""
    by_category = {c: 0 for c in CATEGORY_ORDER}
    for meta in _TOOLS:
        by_category[meta.category] = by_category.get(meta.category, 0) + 1
    return {
        'total': len(_TOOLS),
        'by_category': by_category,
    }
