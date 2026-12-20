from django.db import models
from django.db.models import Case, F, When
from django.contrib.auth import get_user_model
from django.conf import settings
from django.utils import timezone
from cryptography.fernet import Fernet
import base64
import hashlib
import json
import uuid
from apps.projects.models import Project
from apps.projects.managers import ActiveProjectManager

User = get_user_model()


def default_request_scripts():
    """Return the canonical empty request-script configuration."""
    return {'pre_request': '', 'post_request': ''}


class ApiProject(models.Model):
    """API项目模型"""
    PROJECT_TYPE_CHOICES = [
        ('HTTP', 'HTTP'),
        ('WEBSOCKET', 'WebSocket'),
    ]

    STATUS_CHOICES = [
        ('NOT_STARTED', '未开始'),
        ('IN_PROGRESS', '进行中'),
        ('COMPLETED', '已结束'),
    ]

    name = models.CharField(max_length=200, verbose_name='项目名称')
    description = models.TextField(blank=True, verbose_name='项目描述')
    project_type = models.CharField(max_length=20, choices=PROJECT_TYPE_CHOICES, verbose_name='项目类型')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, verbose_name='项目状态')
    start_date = models.DateField(null=True, blank=True, verbose_name='开始日期')
    end_date = models.DateField(null=True, blank=True, verbose_name='结束日期')
    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name='owned_api_projects', verbose_name='负责人')
    members = models.ManyToManyField(User, blank=True, related_name='api_projects', verbose_name='团队成员')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='更新时间')
    workspace_project = models.OneToOneField(
        Project, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='api_project', verbose_name='统一项目'
    )
    is_deleted = models.BooleanField(default=False, verbose_name='是否删除')
    deleted_at = models.DateTimeField(null=True, blank=True, verbose_name='删除时间')
    deleted_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='deleted_api_projects', verbose_name='删除人'
    )
    objects = ActiveProjectManager()
    all_objects = models.Manager()

    class Meta:
        db_table = 'api_projects'
        verbose_name = 'API项目'
        verbose_name_plural = 'API项目'
        ordering = ['-created_at']

    def __str__(self):
        return self.name


class ApiCollection(models.Model):
    """API集合模型"""
    name = models.CharField(max_length=200, verbose_name='集合名称')
    description = models.TextField(blank=True, verbose_name='集合描述')
    order = models.IntegerField(default=0, verbose_name='排序')
    project = models.ForeignKey(ApiProject, on_delete=models.CASCADE, related_name='collections',
                                verbose_name='所属项目')
    parent = models.ForeignKey('self', on_delete=models.CASCADE, null=True, blank=True, related_name='children',
                               verbose_name='父级集合')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='更新时间')

    class Meta:
        db_table = 'api_collections'
        verbose_name = 'API集合'
        verbose_name_plural = 'API集合'
        ordering = ['order', 'created_at']

    def __str__(self):
        return self.name


class ApiRequestQuerySet(models.QuerySet):
    def in_projects(self, project_ids):
        """按接口自身归属的项目过滤；挂不挂目录不影响项目归属。"""
        return self.filter(project_id__in=project_ids)


class ApiRequest(models.Model):
    """API请求模型"""
    REQUEST_TYPE_CHOICES = [
        ('HTTP', 'HTTP'),
        ('WEBSOCKET', 'WebSocket'),
    ]

    HTTP_METHODS = [
        ('GET', 'GET'),
        ('POST', 'POST'),
        ('PUT', 'PUT'),
        ('DELETE', 'DELETE'),
        ('PATCH', 'PATCH'),
        ('HEAD', 'HEAD'),
        ('OPTIONS', 'OPTIONS'),
    ]

    objects = ApiRequestQuerySet.as_manager()
    project = models.ForeignKey(ApiProject, on_delete=models.CASCADE, null=True, blank=True,
                                related_name='requests', verbose_name='所属项目')
    collection = models.ForeignKey(ApiCollection, on_delete=models.CASCADE, null=True, blank=True,
                                   related_name='requests', verbose_name='所属集合')
    name = models.CharField(max_length=200, verbose_name='请求名称')
    description = models.TextField(blank=True, verbose_name='请求描述')
    request_type = models.CharField(max_length=20, choices=REQUEST_TYPE_CHOICES, default='HTTP',
                                    verbose_name='请求类型')
    method = models.CharField(max_length=10, choices=HTTP_METHODS, default='GET', verbose_name='请求方法')
    url = models.TextField(verbose_name='请求URL')
    headers = models.JSONField(default=list, blank=True, verbose_name='请求头')
    params = models.JSONField(default=list, blank=True, verbose_name='URL参数')
    path_params = models.JSONField(default=list, blank=True, verbose_name='路径参数')
    settings = models.JSONField(default=dict, blank=True, verbose_name='请求设置')
    body = models.JSONField(default=dict, blank=True, verbose_name='请求体')
    auth = models.JSONField(default=dict, blank=True, verbose_name='认证信息')
    scripts = models.JSONField(default=default_request_scripts, blank=True, verbose_name='前后置脚本')
    script_language = models.CharField(max_length=20, default='python', verbose_name='脚本语言')
    assertions = models.JSONField(default=list, blank=True, verbose_name='断言规则')
    extractors = models.JSONField(default=list, blank=True, verbose_name='变量提取规则')

    order = models.IntegerField(default=0, verbose_name='排序')
    created_by = models.ForeignKey(User, on_delete=models.CASCADE, verbose_name='创建者')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='更新时间')

    class Meta:
        db_table = 'api_requests'
        verbose_name = 'API请求'
        verbose_name_plural = 'API请求'
        ordering = ['order', 'created_at']

    def save(self, *args, **kwargs):
        # 挂目录但未指定归属项目时，自动与目录的项目保持一致。
        if not self.project_id and self.collection_id:
            self.project_id = self.collection.project_id
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class Environment(models.Model):
    """环境变量模型"""
    SCOPE_CHOICES = [
        ('GLOBAL', '全局环境变量'),
        ('LOCAL', '局部环境变量'),
    ]

    name = models.CharField(max_length=200, verbose_name='环境名称')
    scope = models.CharField(max_length=10, choices=SCOPE_CHOICES, verbose_name='作用域')
    variables = models.JSONField(default=dict, verbose_name='环境变量')
    base_url = models.TextField(blank=True, default='', verbose_name='前置URL')
    # Only the named extra addresses live here; the default one stays in
    # ``base_url`` so every existing reader keeps working unchanged.
    extra_base_urls = models.JSONField(
        default=list, blank=True, verbose_name='其他前置URL',
        help_text='形如 [{"name": "pay_host", "url": "https://pay.test.com"}]')
    is_active = models.BooleanField(default=False, verbose_name='是否激活')
    project = models.ForeignKey(ApiProject, on_delete=models.CASCADE, null=True, blank=True,
                                related_name='environments', verbose_name='关联项目')
    created_by = models.ForeignKey(User, on_delete=models.CASCADE, verbose_name='创建者')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='更新时间')

    class Meta:
        db_table = 'api_environments'
        verbose_name = '环境变量'
        verbose_name_plural = '环境变量'

    def __str__(self):
        return f"{self.name} ({self.get_scope_display()})"


def _database_fernet_key():
    # Fernet wants 32 bytes, url-safe base64 encoded; derive it from SECRET_KEY
    # so no separate key has to be configured.
    digest = hashlib.sha256(settings.SECRET_KEY.encode('utf-8')).digest()
    return base64.urlsafe_b64encode(digest)


class DatabaseConnection(models.Model):
    """Saved database connection for scenario database steps.

    Global rows can be used by any project, and local rows belong to one
    project. Scenario steps reference a row through
    ``source_type='database_connection'`` so a reference survives copying.

    The password is stored encrypted; ``set_password`` takes plaintext and
    ``decrypt_password`` returns it.
    """
    SCOPE_CHOICES = [
        ('GLOBAL', '全局'),
        ('LOCAL', '项目级'),
    ]
    DB_TYPES = [
        ('mysql', 'MySQL'),
        ('postgresql', 'PostgreSQL'),
    ]
    DEFAULT_PORTS = {'mysql': 3306, 'postgresql': 5432}

    scope = models.CharField(max_length=10, choices=SCOPE_CHOICES, verbose_name='作用域')
    project = models.ForeignKey(ApiProject, on_delete=models.CASCADE, null=True, blank=True,
                                related_name='database_connections', verbose_name='关联项目')
    name = models.CharField(max_length=200, verbose_name='连接名称')
    # MySQL supports a unique index on a stored generated column. Local rows
    # use NULL here and keep their separate project/name constraint.
    global_name = models.GeneratedField(
        expression=Case(When(scope='GLOBAL', then=F('name'))),
        output_field=models.CharField(max_length=200), db_persist=True, null=True,
    )
    db_type = models.CharField(max_length=20, choices=DB_TYPES, verbose_name='数据库类型')
    host = models.CharField(max_length=255, verbose_name='数据库地址')
    port = models.PositiveIntegerField(verbose_name='端口')
    username = models.CharField(max_length=255, blank=True, default='', verbose_name='用户名')
    encrypted_password = models.TextField(blank=True, default='',
                                          verbose_name='密码', db_column='password')
    database = models.CharField(max_length=255, blank=True, default='', verbose_name='数据库名')
    created_by = models.ForeignKey(User, on_delete=models.CASCADE, verbose_name='创建者')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='更新时间')

    class Meta:
        db_table = 'api_database_connections'
        verbose_name = '数据库连接'
        verbose_name_plural = '数据库连接'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['global_name'], name='api_db_connection_global_key_uniq'),
            models.UniqueConstraint(fields=['project', 'name'],
                                    name='api_db_connection_project_name_uniq'),
        ]

    def __str__(self):
        return f'{self.name} ({self.db_type})'

    @property
    def has_password(self):
        return bool(self.encrypted_password)

    def set_password(self, plaintext):
        """Store ``plaintext`` encrypted; an empty value clears it."""
        if not plaintext:
            self.encrypted_password = ''
            return
        self.encrypted_password = Fernet(_database_fernet_key()).encrypt(
            plaintext.encode('utf-8')).decode('utf-8')

    def decrypt_password(self):
        """Return the plaintext, ``''`` when no password is stored, or ``None``.

        ``None`` means the stored ciphertext cannot be read (for example after a
        ``SECRET_KEY`` change); callers must report that instead of connecting
        with an empty password.
        """
        if not self.encrypted_password:
            return ''
        try:
            return Fernet(_database_fernet_key()).decrypt(
                self.encrypted_password.encode('utf-8')).decode('utf-8')
        except Exception:  # noqa: BLE001 - any decryption failure means unusable
            return None


class RequestHistory(models.Model):
    """请求历史模型"""
    request = models.ForeignKey(ApiRequest, on_delete=models.CASCADE, related_name='histories', verbose_name='关联请求')
    scheduled_task = models.ForeignKey('ScheduledTask', on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name='request_histories', verbose_name='关联定时任务')
    environment = models.ForeignKey(Environment, on_delete=models.SET_NULL, null=True, blank=True,
                                    verbose_name='使用环境')
    request_data = models.JSONField(verbose_name='请求数据')
    response_data = models.JSONField(null=True, blank=True, verbose_name='响应数据')
    status_code = models.IntegerField(null=True, blank=True, verbose_name='状态码')
    response_time = models.FloatField(null=True, blank=True, verbose_name='响应时间(ms)')
    error_message = models.TextField(blank=True, verbose_name='错误信息')
    assertions_results = models.JSONField(null=True, blank=True, verbose_name='断言结果')
    execution_details = models.JSONField(default=dict, blank=True, verbose_name='执行阶段详情')
    executed_by = models.ForeignKey(User, on_delete=models.CASCADE, verbose_name='执行者')
    executed_at = models.DateTimeField(auto_now_add=True, verbose_name='执行时间')

    class Meta:
        db_table = 'api_request_histories'
        verbose_name = '请求历史'
        verbose_name_plural = '请求历史'
        ordering = ['-executed_at']

    def __str__(self):
        return f"{self.request.name} - {self.executed_at}"


class ScenarioCaseFolder(models.Model):
    """场景用例文件夹，通过父级关联保存嵌套目录结构。"""
    project = models.ForeignKey(ApiProject, on_delete=models.CASCADE, related_name='scenario_case_folders',
                                verbose_name='所属项目')
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.CASCADE,
                               related_name='children', verbose_name='父文件夹')
    name = models.CharField(max_length=200, verbose_name='文件夹名称')
    order = models.IntegerField(default=0, editable=False, verbose_name='树中排序')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='更新时间')

    class Meta:
        db_table = 'api_scenario_case_folders'
        verbose_name = '场景用例文件夹'
        verbose_name_plural = '场景用例文件夹'
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(fields=['project', 'parent', 'name'], name='unique_scenario_case_folder_name'),
        ]

    def __str__(self):
        return self.name


class ScenarioCase(models.Model):
    """接口测试中的场景用例，由多个 API 请求组成。"""
    project = models.ForeignKey(ApiProject, on_delete=models.CASCADE, related_name='scenario_cases',
                                verbose_name='所属项目')
    name = models.CharField(max_length=200, verbose_name='场景用例名称')
    description = models.TextField(blank=True, verbose_name='场景用例描述')
    folder = models.ForeignKey(ScenarioCaseFolder, null=True, blank=True, on_delete=models.SET_NULL,
                               related_name='scenario_cases', verbose_name='所属文件夹')
    # Initial variables only; extracted runtime values are never written back here.
    variables = models.JSONField(default=dict, verbose_name='场景初始变量')
    execution_config = models.JSONField(default=dict, verbose_name='执行配置')
    environment = models.ForeignKey(Environment, on_delete=models.SET_NULL, null=True, blank=True,
                                    verbose_name='执行环境')
    created_by = models.ForeignKey(User, on_delete=models.CASCADE, related_name='scenario_cases',
                                   verbose_name='创建者')
    order = models.IntegerField(default=0, editable=False, verbose_name='树中排序')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='更新时间')

    class Meta:
        db_table = 'api_scenario_cases'
        verbose_name = '场景用例'
        verbose_name_plural = '场景用例'
        ordering = ['-created_at']

    def __str__(self):
        return self.name


class ScenarioStep(models.Model):
    """Ordered step in a scenario tree.

    Steps keep their own configuration snapshot. ``source_type``/``source_id``
    only record where a step came from or which scenario it references, so the
    same source request can appear in several steps.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, verbose_name='步骤ID')
    reference_id = models.PositiveIntegerField(verbose_name='步骤引用编号')
    scenario_case = models.ForeignKey(ScenarioCase, on_delete=models.CASCADE, related_name='steps',
                                      verbose_name='所属场景')
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.CASCADE,
                               related_name='children', verbose_name='父步骤')
    position = models.PositiveIntegerField(default=0, verbose_name='同级顺序')
    type = models.CharField(max_length=20, verbose_name='步骤类型')
    name = models.CharField(max_length=255, verbose_name='步骤名称')
    enabled = models.BooleanField(default=True, verbose_name='是否启用')
    config = models.JSONField(default=dict, verbose_name='步骤配置')
    source_type = models.CharField(max_length=32, null=True, blank=True, verbose_name='来源类型')
    source_id = models.CharField(max_length=64, null=True, blank=True, verbose_name='来源ID')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='更新时间')

    class Meta:
        db_table = 'api_scenario_steps'
        verbose_name = '场景步骤'
        verbose_name_plural = '场景步骤'
        ordering = ['position', 'id']
        indexes = [
            models.Index(fields=['scenario_case', 'parent', 'position'],
                         name='api_step_tree_order_idx'),
            models.Index(fields=['source_type', 'source_id'], name='api_step_source_idx'),
        ]
        constraints = [
            models.UniqueConstraint(fields=['scenario_case', 'reference_id'],
                                    name='api_step_scenario_reference_uniq'),
        ]

    def __str__(self):
        return f'{self.scenario_case_id} - {self.name}'


class TestSuite(models.Model):
    """测试套件：将多个场景用例组合为固定回归集，可定时执行。"""
    project = models.ForeignKey(ApiProject, on_delete=models.CASCADE, related_name='test_suites',
                                verbose_name='所属项目')
    name = models.CharField(max_length=200, verbose_name='测试套件名称')
    description = models.TextField(blank=True, verbose_name='描述')
    scenario_cases = models.ManyToManyField(ScenarioCase, through='TestSuiteItem', verbose_name='包含场景用例')
    environment = models.ForeignKey(Environment, on_delete=models.SET_NULL, null=True, blank=True,
                                    verbose_name='执行环境')
    created_by = models.ForeignKey(User, on_delete=models.CASCADE, related_name='test_suites',
                                   verbose_name='创建者')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='更新时间')

    class Meta:
        db_table = 'api_test_suites'
        verbose_name = '测试套件'
        verbose_name_plural = '测试套件'
        ordering = ['-created_at']

    def __str__(self):
        return self.name


class TestSuiteItem(models.Model):
    """测试套件与场景用例的顺序关联。"""
    test_suite = models.ForeignKey(TestSuite, on_delete=models.CASCADE, verbose_name='测试套件')
    scenario_case = models.ForeignKey(ScenarioCase, on_delete=models.CASCADE, verbose_name='场景用例')
    order = models.IntegerField(default=0, verbose_name='执行顺序')
    enabled = models.BooleanField(default=True, verbose_name='是否启用')

    class Meta:
        db_table = 'api_test_suite_items'
        verbose_name = '测试套件项'
        verbose_name_plural = '测试套件项'
        unique_together = [('test_suite', 'scenario_case')]
        ordering = ['order']

    def __str__(self):
        return f"{self.test_suite.name} - {self.scenario_case.name}"


class TestExecution(models.Model):
    """测试执行模型"""
    EXECUTION_STATUS_CHOICES = [
        ('PENDING', '待执行'),
        ('RUNNING', '执行中'),
        ('COMPLETED', '已完成'),
        ('FAILED', '执行失败'),
        ('CANCELLED', '已取消'),
    ]

    scenario_case = models.ForeignKey(ScenarioCase, on_delete=models.CASCADE, related_name='executions',
                                      verbose_name='场景用例')
    scheduled_task = models.ForeignKey('ScheduledTask', on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name='scenario_executions', verbose_name='关联定时任务')
    status = models.CharField(max_length=20, choices=EXECUTION_STATUS_CHOICES, default='PENDING',
                              verbose_name='执行状态')
    # Lifecycle (status) and test verdict (conclusion) are separate: a run that
    # finishes normally with failed assertions is COMPLETED + FAILED, while a
    # crash or a user cancellation is never reported as a passed test.
    conclusion = models.CharField(max_length=20, blank=True, default='', verbose_name='测试结论')
    start_time = models.DateTimeField(null=True, blank=True, verbose_name='开始时间')
    end_time = models.DateTimeField(null=True, blank=True, verbose_name='结束时间')
    heartbeat_at = models.DateTimeField(null=True, blank=True, verbose_name='心跳时间')
    cancel_requested = models.BooleanField(default=False, verbose_name='已请求取消')
    environment_snapshot = models.JSONField(default=dict, blank=True, verbose_name='执行环境快照')
    total_requests = models.IntegerField(default=0, verbose_name='总请求数')
    passed_requests = models.IntegerField(default=0, verbose_name='通过请求数')
    failed_requests = models.IntegerField(default=0, verbose_name='失败请求数')
    skipped_steps = models.IntegerField(default=0, verbose_name='跳过步骤数')
    results = models.JSONField(default=dict, verbose_name='执行摘要')
    executed_by = models.ForeignKey(User, on_delete=models.CASCADE, verbose_name='执行者')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')

    class Meta:
        db_table = 'api_test_executions'
        verbose_name = '测试执行'
        verbose_name_plural = '测试执行'
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.scenario_case.name} - {self.created_at}"


class StepExecution(models.Model):
    """One step instance of one run.

    Identity is snapshotted so a report stays readable after the step definition
    is edited or deleted. ``invocation_id`` nests through scenario references and
    ``iteration_path`` records the loop rounds, which is what keeps repeated
    invocations of the same step distinguishable.
    """
    STATUS_CHOICES = [
        ('RUNNING', '执行中'),
        ('PASSED', '通过'),
        ('FAILED', '失败'),
        ('SKIPPED', '跳过'),
        ('CANCELLED', '已取消'),
    ]

    execution = models.ForeignKey(TestExecution, on_delete=models.CASCADE,
                                  related_name='step_executions', verbose_name='所属执行')
    step_id_snapshot = models.UUIDField(null=True, blank=True, verbose_name='步骤ID快照')
    name_snapshot = models.CharField(max_length=255, blank=True, default='', verbose_name='步骤名称快照')
    type_snapshot = models.CharField(max_length=20, blank=True, default='', verbose_name='步骤类型快照')
    invocation_id = models.CharField(max_length=255, blank=True, default='', verbose_name='调用标识')
    parent_invocation_id = models.CharField(max_length=255, blank=True, default='', verbose_name='父调用标识')
    iteration_path = models.CharField(max_length=255, blank=True, default='', verbose_name='循环轮次路径')
    sequence = models.PositiveIntegerField(default=0, verbose_name='顺序游标')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='RUNNING',
                              verbose_name='步骤状态')
    request_data = models.JSONField(default=dict, blank=True, verbose_name='请求数据')
    response_data = models.JSONField(default=dict, blank=True, verbose_name='响应数据')
    assertion_results = models.JSONField(default=list, blank=True, verbose_name='断言结果')
    extraction_results = models.JSONField(default=list, blank=True, verbose_name='提取结果')
    logs = models.JSONField(default=list, blank=True, verbose_name='脚本日志')
    output = models.JSONField(default=dict, blank=True, verbose_name='步骤输出')
    started_at = models.DateTimeField(null=True, blank=True, verbose_name='开始时间')
    finished_at = models.DateTimeField(null=True, blank=True, verbose_name='结束时间')
    error = models.TextField(blank=True, default='', verbose_name='错误信息')

    class Meta:
        db_table = 'api_step_executions'
        verbose_name = '步骤执行记录'
        verbose_name_plural = '步骤执行记录'
        ordering = ['sequence']
        indexes = [
            models.Index(fields=['execution', 'sequence'], name='api_step_exec_seq_idx'),
        ]

    def __str__(self):
        return f'{self.execution_id} #{self.sequence} {self.name_snapshot}'


class ApiSuiteExecution(models.Model):
    """测试套件整体执行记录。

    单个场景用例的执行结果仍落在 TestExecution（按 scenario_case 维度），
    本模型记录一次「套件执行」的汇总状态与各场景用例的引用，供 MCP 工具
    与后续页面按套件维度查询执行结果。
    """

    STATUS_CHOICES = [
        ('PENDING', '待执行'),
        ('RUNNING', '执行中'),
        ('COMPLETED', '已完成'),
        ('FAILED', '执行失败'),
        ('CANCELLED', '已取消'),
    ]

    test_suite = models.ForeignKey(TestSuite, on_delete=models.CASCADE,
                                   related_name='suite_executions', verbose_name='测试套件')
    scheduled_task = models.ForeignKey('ScheduledTask', on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name='suite_executions_by_task', verbose_name='关联定时任务')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='PENDING',
                              verbose_name='执行状态')
    start_time = models.DateTimeField(null=True, blank=True, verbose_name='开始时间')
    end_time = models.DateTimeField(null=True, blank=True, verbose_name='结束时间')
    total_scenarios = models.IntegerField(default=0, verbose_name='场景用例总数')
    passed_scenarios = models.IntegerField(default=0, verbose_name='通过场景用例数')
    failed_scenarios = models.IntegerField(default=0, verbose_name='失败场景用例数')
    results = models.JSONField(default=list, blank=True, verbose_name='各场景用例执行结果')
    error_message = models.TextField(blank=True, verbose_name='错误信息')
    executed_by = models.ForeignKey(User, on_delete=models.CASCADE, verbose_name='执行者')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')

    class Meta:
        db_table = 'api_suite_executions'
        verbose_name = '套件执行记录'
        verbose_name_plural = '套件执行记录'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['test_suite', '-created_at']),
        ]

    def __str__(self):
        return f"{self.test_suite.name} - {self.created_at}"

    @property
    def duration(self):
        """执行时长（秒），未结束时返回 None。"""
        if not self.start_time or not self.end_time:
            return None
        return round((self.end_time - self.start_time).total_seconds(), 2)


# 定时任务相关模型
class ScheduledTask(models.Model):
    """定时任务模型"""
    TASK_TYPE_CHOICES = [
        ('TEST_SUITE', '测试套件执行'),
        ('API_REQUEST', 'API请求执行'),
        ('SCENARIO_CASE', '场景用例执行'),
    ]

    STATUS_CHOICES = [
        ('ACTIVE', '激活'),
        ('PAUSED', '暂停'),
        ('COMPLETED', '已完成'),
        ('FAILED', '失败'),
    ]

    TRIGGER_TYPE_CHOICES = [
        ('CRON', 'Cron表达式'),
        ('INTERVAL', '固定间隔'),
        ('ONCE', '单次执行'),
    ]

    name = models.CharField(max_length=200, verbose_name='任务名称')
    description = models.TextField(blank=True, verbose_name='任务描述')
    task_type = models.CharField(max_length=20, choices=TASK_TYPE_CHOICES, verbose_name='任务类型')
    trigger_type = models.CharField(max_length=20, choices=TRIGGER_TYPE_CHOICES, verbose_name='触发器类型')

    # Cron表达式配置
    cron_expression = models.CharField(max_length=100, blank=True, verbose_name='Cron表达式')

    # 固定间隔配置（秒）
    interval_seconds = models.IntegerField(null=True, blank=True, verbose_name='间隔秒数')

    # 单次执行时间
    execute_at = models.DateTimeField(null=True, blank=True, verbose_name='执行时间')

    # 任务配置
    test_suite = models.ForeignKey(TestSuite, on_delete=models.CASCADE, null=True, blank=True,
                                   verbose_name='测试套件')
    api_requests = models.JSONField(default=list, blank=True, verbose_name='API请求列表',
                                    help_text='API请求ID列表，用于API_REQUEST类型任务')
    scenario_cases = models.JSONField(default=list, blank=True, verbose_name='场景用例列表',
                                      help_text='场景用例ID列表，用于SCENARIO_CASE类型任务')
    environment = models.ForeignKey('Environment', on_delete=models.SET_NULL, null=True, blank=True,
                                    verbose_name='执行环境')

    # 状态管理
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='ACTIVE', verbose_name='任务状态')
    last_run_time = models.DateTimeField(null=True, blank=True, verbose_name='最后运行时间')
    next_run_time = models.DateTimeField(null=True, blank=True, verbose_name='下次运行时间')
    total_runs = models.IntegerField(default=0, verbose_name='总运行次数')
    successful_runs = models.IntegerField(default=0, verbose_name='成功运行次数')
    failed_runs = models.IntegerField(default=0, verbose_name='失败运行次数')

    # 执行结果
    last_result = models.JSONField(default=dict, verbose_name='最后执行结果')
    error_message = models.TextField(blank=True, verbose_name='错误信息')

    # 通知配置
    notify_on_success = models.BooleanField(default=False, verbose_name='成功时通知')
    notify_on_failure = models.BooleanField(default=True, verbose_name='失败时通知')
    notify_emails = models.JSONField(default=list, verbose_name='通知邮箱列表')

    created_by = models.ForeignKey(User, on_delete=models.CASCADE, verbose_name='创建者')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='更新时间')

    class Meta:
        db_table = 'api_scheduled_tasks'
        verbose_name = '定时任务'
        verbose_name_plural = '定时任务'
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.name} ({self.get_task_type_display()})"

    def calculate_next_run(self):
        """计算下次运行时间"""
        from datetime import datetime, timedelta
        from croniter import croniter

        now = timezone.now()

        if self.trigger_type == 'CRON' and self.cron_expression:
            try:
                iter = croniter(self.cron_expression, now)
                return iter.get_next(datetime)
            except Exception:
                return None

        elif self.trigger_type == 'INTERVAL' and self.interval_seconds:
            return now + timedelta(seconds=self.interval_seconds)

        elif self.trigger_type == 'ONCE' and self.execute_at:
            return self.execute_at if self.execute_at > now else None

        return None

    def should_run_now(self):
        """检查是否应该现在运行"""
        if self.status != 'ACTIVE':
            return False

        if not self.next_run_time:
            return False

        return timezone.now() >= self.next_run_time

    def update_run_stats(self, success=True):
        """记录本次结果，调度时间由领取任务时更新。"""
        self.total_runs += 1
        if success:
            self.successful_runs += 1
        else:
            self.failed_runs += 1
        self.last_run_time = timezone.now()
        self.save(update_fields=[
            'total_runs', 'successful_runs', 'failed_runs', 'last_run_time',
            'last_result', 'error_message', 'updated_at',
        ])


class TaskExecutionLog(models.Model):
    """任务执行日志模型"""
    STATUS_CHOICES = [
        ('PENDING', '待执行'),
        ('RUNNING', '执行中'),
        ('COMPLETED', '已完成'),
        ('FAILED', '失败'),
        ('CANCELLED', '已取消'),
    ]

    task = models.ForeignKey(ScheduledTask, on_delete=models.CASCADE, related_name='execution_logs',
                             verbose_name='关联任务')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='PENDING', verbose_name='执行状态')
    start_time = models.DateTimeField(null=True, blank=True, verbose_name='开始时间')
    end_time = models.DateTimeField(null=True, blank=True, verbose_name='结束时间')
    duration = models.FloatField(null=True, blank=True, verbose_name='执行时长(秒)')
    result = models.JSONField(default=dict, verbose_name='执行结果')
    error_message = models.TextField(blank=True, verbose_name='错误信息')
    executed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, verbose_name='执行者')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')

    class Meta:
        db_table = 'api_task_execution_logs'
        verbose_name = '任务执行日志'
        verbose_name_plural = '任务执行日志'
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.task.name} - {self.created_at}"

    def save(self, *args, **kwargs):
        if self.start_time and self.end_time:
            self.duration = (self.end_time - self.start_time).total_seconds()
        super().save(*args, **kwargs)


# ================ 通知管理相关模型 ================


class NotificationLog(models.Model):
    """通知日志模型"""
    NOTIFICATION_TYPES = [
        ('task_execution', '定时任务执行'),
        ('test_suite_execution', '测试套件执行'),
        ('api_request_execution', 'API请求执行'),
        ('system_alert', '系统警告'),
        ('manual', '手动通知'),
    ]

    STATUS_CHOICES = [
        ('pending', '待发送'),
        ('sending', '发送中'),
        ('success', '发送成功'),
        ('failed', '发送失败'),
        ('cancelled', '已取消'),
    ]

    task = models.ForeignKey(ScheduledTask, on_delete=models.SET_NULL, null=True, blank=True, verbose_name='关联任务')
    task_name = models.CharField(max_length=200, verbose_name='任务名称', help_text='相关任务的名称')
    task_type = models.CharField(max_length=20, blank=True, null=True, verbose_name='任务类型快照', help_text='发送通知时的任务类型')
    notification_type = models.CharField(max_length=50, choices=NOTIFICATION_TYPES, verbose_name='通知类型')
    sender_name = models.CharField(max_length=100, verbose_name='发件人姓名')
    sender_email = models.EmailField(verbose_name='发件人邮箱')
    recipient_info = models.JSONField(verbose_name='收件人信息', help_text='接收通知的用户信息')
    webhook_bot_info = models.JSONField(default=dict, blank=True, null=True, verbose_name='Webhook机器人信息')
    notification_content = models.TextField(verbose_name='通知内容', help_text='发送的通知内容')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending', verbose_name='发送状态')
    error_message = models.TextField(blank=True, null=True, verbose_name='错误信息', help_text='发送失败时的错误信息')
    response_info = models.JSONField(default=dict, blank=True, null=True, verbose_name='响应信息',
                                     help_text='接收方返回的响应信息')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')
    sent_at = models.DateTimeField(null=True, blank=True, verbose_name='发送时间')
    retry_count = models.IntegerField(default=0, verbose_name='重试次数', help_text='已重试的次数')
    is_retried = models.BooleanField(default=False, verbose_name='是否已重试')

    class Meta:
        db_table = 'api_notification_logs'
        verbose_name = '通知日志'
        verbose_name_plural = '通知日志'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['status']),
            models.Index(fields=['notification_type']),
            models.Index(fields=['created_at']),
        ]

    def __str__(self):
        task_name = self.task.name if self.task else self.task_name
        return f"{task_name} - {self.get_notification_type_display()} - {self.status}"

    def get_recipient_names(self):
        """获取收件人姓名列表"""
        if self.recipient_info:
            if isinstance(self.recipient_info, list):
                recipient_list = []
                for rec in self.recipient_info:
                    email = rec.get('email', '')
                    name = rec.get('name', '')
                    if name and email:
                        recipient_list.append(f"{name}（{email}）")
                    elif email:
                        recipient_list.append(email)
                    else:
                        recipient_list.append('未知用户')
                return ', '.join(recipient_list)
            elif isinstance(self.recipient_info, dict):
                email = self.recipient_info.get('email', '')
                name = self.recipient_info.get('name', '')
                if name and email:
                    return f"{name}（{email}）"
                elif email:
                    return email
                else:
                    return '未知用户'
        return "未知收件人"

    def get_retry_status(self):
        """获取重试状态"""
        if self.is_retried:
            return f"已重试 {self.retry_count} 次"
        return "未重试"


class TaskNotificationSetting(models.Model):
    """定时任务通知设置模型"""
    NOTIFICATION_TYPES = [
        ('email', '邮箱通知'),
        ('webhook', 'Webhook机器人'),
        ('both', '两种都发送'),
    ]

    task = models.ForeignKey(ScheduledTask, on_delete=models.CASCADE, related_name='notification_settings',
                             verbose_name='关联任务')
    notification_type = models.CharField(max_length=20, choices=NOTIFICATION_TYPES, default='both',
                                         verbose_name='通知类型')
    notification_config = models.ForeignKey('core.UnifiedNotificationConfig', on_delete=models.SET_NULL,
                                            null=True, blank=True, related_name='task_notification_settings',
                                            verbose_name='通知配置')
    is_enabled = models.BooleanField(default=False, verbose_name='是否启用通知')
    notify_on_success = models.BooleanField(default=True, verbose_name='成功时通知')
    notify_on_failure = models.BooleanField(default=True, verbose_name='失败时通知')
    notify_on_timeout = models.BooleanField(default=False, verbose_name='超时时通知')
    notify_on_error = models.BooleanField(default=True, verbose_name='错误时通知')
    custom_webhook_bots = models.JSONField(default=dict, blank=True, null=True, verbose_name='自定义Webhook机器人',
                                           help_text='临时覆盖通知配置中的Webhook机器人设置')
    custom_recipients = models.ManyToManyField(User, blank=True,
                                               related_name='task_notification_settings_as_custom_recipient',
                                               verbose_name='自定义收件人', help_text='临时覆盖通知配置中的收件人设置')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='更新时间')

    class Meta:
        db_table = 'api_task_notification_settings'
        verbose_name = '任务通知设置'
        verbose_name_plural = '任务通知设置'
        unique_together = ['task']
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.task.name} - {self.get_notification_type_display()}"

    def get_active_notification_types(self):
        """获取当前激活的通知类型"""
        active_types = []
        if self.notification_type in ['email', 'both']:
            active_types.append('email')
        if self.notification_type in ['webhook', 'both']:
            active_types.append('webhook')
        return active_types

    def get_notification_config(self):
        """获取通知配置，优先使用任务自定义配置"""
        if self.notification_config:
            return self.notification_config
        # 如果没有指定配置，返回系统默认配置
        # 使用字符串引用避免循环导入
        from apps.core.models import UnifiedNotificationConfig
        return UnifiedNotificationConfig.objects.filter(is_default=True, is_active=True).first()

    def should_notify(self, execution_status):
        """判断是否应该发送通知"""
        if not self.is_enabled:
            return False

        if execution_status == 'success' and self.notify_on_success:
            return True
        elif execution_status == 'failed' and self.notify_on_failure:
            return True
        elif execution_status == 'timeout' and self.notify_on_timeout:
            return True
        elif execution_status == 'error' and self.notify_on_error:
            return True

        return False


class OperationLog(models.Model):
    """操作日志模型"""
    OPERATION_TYPE_CHOICES = [
        ('create', '新增'),
        ('edit', '编辑'),
        ('delete', '删除'),
        ('execute', '执行'),
        ('run', '运行'),
        ('save', '保存'),
    ]

    RESOURCE_TYPE_CHOICES = [
        ('project', '项目'),
        ('collection', '集合'),
        ('request', '请求'),
        ('scenario_case', '场景用例'),
        ('environment', '环境'),
        ('database_connection', '数据库连接'),
        ('task', '定时任务'),
        ('execution', '执行记录'),
    ]

    operation_type = models.CharField(max_length=20, choices=OPERATION_TYPE_CHOICES, verbose_name='操作类型')
    resource_type = models.CharField(max_length=20, choices=RESOURCE_TYPE_CHOICES, verbose_name='资源类型')
    resource_id = models.IntegerField(verbose_name='资源ID')
    resource_name = models.CharField(max_length=200, verbose_name='资源名称')
    description = models.TextField(verbose_name='操作描述')
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, verbose_name='操作用户')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')

    class Meta:
        db_table = 'api_operation_logs'
        verbose_name = 'API操作日志'
        verbose_name_plural = 'API操作日志'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['-created_at']),
            models.Index(fields=['resource_type', 'resource_id']),
            models.Index(fields=['user', '-created_at']),
        ]

    def __str__(self):
        return f"{self.get_operation_type_display()} - {self.resource_name}"


class AIServiceConfig(models.Model):
    """AI服务配置模型"""
    SERVICE_TYPE_CHOICES = [
        ('openai', 'OpenAI'),
        ('azure', 'Azure OpenAI'),
        ('anthropic', 'Anthropic'),
        ('deepseek', 'DeepSeek'),
        ('qwen', '通义千问'),
        ('siliconflow', '硅基流动'),
        ('other', '其他'),
    ]

    ROLE_CHOICES = [
        ('doc_extractor', 'API文档提取'),
        ('naming', '参数命名规范化'),
        ('mock_data', '模拟数据生成'),
        ('description', '参数描述补全'),
    ]

    name = models.CharField(max_length=200, verbose_name='配置名称')
    service_type = models.CharField(max_length=20, choices=SERVICE_TYPE_CHOICES, verbose_name='服务类型')
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, verbose_name='角色类型')
    api_key = models.CharField(max_length=500, verbose_name='API Key')
    base_url = models.CharField(max_length=500, verbose_name='API Base URL')
    model_name = models.CharField(max_length=200, verbose_name='模型名称')
    max_tokens = models.IntegerField(default=4096, verbose_name='最大Token数')
    temperature = models.FloatField(default=0.7, verbose_name='温度参数')
    is_active = models.BooleanField(default=True, verbose_name='是否启用')
    created_by = models.ForeignKey(User, on_delete=models.CASCADE, verbose_name='创建者')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='更新时间')

    class Meta:
        db_table = 'api_ai_service_configs'
        verbose_name = 'AI服务配置'
        verbose_name_plural = 'AI服务配置'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['service_type', 'role']),
            models.Index(fields=['is_active']),
        ]

    def __str__(self):
        return self.name
