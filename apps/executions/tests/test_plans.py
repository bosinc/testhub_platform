from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from apps.executions import services
from apps.executions.models import TestPlan, TestRun, TestRunCase, TestRunCaseHistory
from apps.projects.models import Project
from apps.testcases.models import TestCase, TestCaseModule
from apps.versions.models import Version

User = get_user_model()


class PlanTestBase(APITestCase):
    def setUp(self):
        self.user = User.objects.create(username='plan_owner', email='owner@example.com')
        self.assignee = User.objects.create(username='plan_assignee', email='assignee@example.com')
        self.project = Project.objects.create(name='计划项目', owner=self.user)
        self.other_project = Project.objects.create(name='另一个项目', owner=self.user)
        self.case_a = TestCase.objects.create(project=self.project, title='用例 A', author=self.user)
        self.case_b = TestCase.objects.create(project=self.project, title='用例 B', author=self.user)
        self.version = Version.objects.create(name='v1.0', created_by=self.user)
        self.client.force_authenticate(self.user)

    def create_plan(self, **overrides):
        params = {
            'creator': self.user,
            'fields': {'name': '回归计划'},
            'version_id': self.version.id,
            'assignee_ids': [self.assignee.id],
            'project_ids': [self.project.id],
            'testcase_ids': [self.case_a.id, self.case_b.id],
        }
        params.update(overrides)
        return services.create_test_plan(**params)

    def run_case(self, plan, testcase):
        return TestRunCase.objects.get(test_run__test_plan=plan, testcase=testcase)


class TestPlanServiceTests(PlanTestBase):
    """services 是视图与 MCP 共用的唯一写入口。"""

    def test_create_builds_runs_and_assigns_single_assignee_as_executor(self):
        plan = self.create_plan(fields={'name': '回归计划', 'description': '说明'})

        self.assertEqual(plan.description, '说明')
        self.assertEqual(plan.version, self.version)
        run = TestRun.objects.get(test_plan=plan)
        self.assertEqual(run.project, self.project)
        self.assertEqual(run.run_cases.count(), 2)
        self.assertEqual(self.run_case(plan, self.case_a).executed_by, self.assignee)

    def test_create_ignores_cases_outside_plan_projects(self):
        foreign_case = TestCase.objects.create(
            project=self.other_project, title='别的项目用例', author=self.user)

        plan = self.create_plan(testcase_ids=[self.case_a.id, foreign_case.id])

        self.assertEqual(
            list(TestRunCase.objects.filter(test_run__test_plan=plan).values_list('testcase_id', flat=True)),
            [self.case_a.id],
        )

    def test_create_rolls_back_when_run_sync_fails(self):
        with mock.patch.object(services, 'sync_test_runs', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                self.create_plan()

        self.assertFalse(TestPlan.objects.exists())

    def test_update_without_relations_keeps_runs_version_and_assignees(self):
        plan = self.create_plan()
        TestRunCase.objects.filter(pk=self.run_case(plan, self.case_a).pk).update(status='passed')

        services.update_test_plan(plan, operator=self.user, fields={'name': '改名', 'is_active': False})

        plan.refresh_from_db()
        self.assertEqual((plan.name, plan.is_active), ('改名', False))
        self.assertEqual(plan.version, self.version)
        self.assertEqual(list(plan.assignees.all()), [self.assignee])
        self.assertEqual(self.run_case(plan, self.case_a).status, 'passed')

    def test_update_version_none_clears_version(self):
        plan = self.create_plan()

        services.update_test_plan(plan, operator=self.user, version_id=None)

        plan.refresh_from_db()
        self.assertIsNone(plan.version)

    def test_update_testcases_keeps_results_of_remaining_cases(self):
        plan = self.create_plan()
        TestRunCase.objects.filter(pk=self.run_case(plan, self.case_a).pk).update(status='passed')
        case_c = TestCase.objects.create(project=self.project, title='用例 C', author=self.user)

        services.update_test_plan(plan, operator=self.user, testcase_ids=[self.case_a.id, case_c.id])

        self.assertEqual(self.run_case(plan, self.case_a).status, 'passed')
        self.assertFalse(
            TestRunCase.objects.filter(test_run__test_plan=plan, testcase=self.case_b).exists())
        self.assertEqual(self.run_case(plan, case_c).status, 'untested')

    def test_update_projects_only_keeps_current_cases(self):
        plan = self.create_plan()

        services.update_test_plan(
            plan, operator=self.user, project_ids=[self.project.id, self.other_project.id])

        self.assertEqual(TestRun.objects.filter(test_plan=plan).count(), 2)
        self.assertEqual(TestRunCase.objects.filter(test_run__test_plan=plan).count(), 2)

    def test_accessible_plans_cover_creator_assignee_and_project_member(self):
        plan = self.create_plan()
        member = User.objects.create(username='plan_member', email='member@example.com')
        self.project.members.add(member)
        stranger = User.objects.create(username='plan_stranger', email='stranger@example.com')

        for user in (self.user, self.assignee, member):
            self.assertEqual(list(services.accessible_test_plans(user)), [plan])
        self.assertFalse(services.accessible_test_plans(stranger).exists())


class TestPlanApiTests(PlanTestBase):
    """计划接口经 services 落库后的对外行为。"""

    list_url = '/api/executions/plans/'

    def detail_url(self, plan):
        return f'{self.list_url}{plan.id}/'

    def test_list_all_returns_plans_newest_first_with_optional_filters(self):
        # 构造超过默认一页的计划，并覆盖未开始、进行中、已完成和停用状态。
        empty_plans = TestPlan.objects.bulk_create([
            TestPlan(creator=self.user, name=f'待关联计划 {index}') for index in range(25)
        ])
        untested = self.create_plan(fields={'name': '未开始计划'})
        in_progress = self.create_plan(fields={'name': '进行中计划'})
        TestRunCase.objects.filter(pk=self.run_case(in_progress, self.case_a).pk).update(status='passed')
        completed = self.create_plan(fields={'name': '已完成计划'})
        TestRunCase.objects.filter(test_run__test_plan=completed).update(status='passed')
        inactive = self.create_plan(fields={'name': '停用计划', 'is_active': False})

        # 让创建时间顺序与主键顺序不同，验证接口按创建时间降序返回。
        plans_by_creation = [in_progress, *empty_plans, inactive, untested, completed]
        latest_time = timezone.now()
        for index, plan in enumerate(plans_by_creation):
            plan.created_at = latest_time - timedelta(seconds=index)
        TestPlan.objects.bulk_update(plans_by_creation, ['created_at'])

        url = f'{self.list_url}list/'
        active_unfinished = [
            {'id': plan.id, 'name': plan.name} for plan in [in_progress, *empty_plans, untested]
        ]
        response = self.client.get(url, {'is_active': 'true', 'execution_status': 'not_completed'})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, active_unfinished)

        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, [
            {'id': plan.id, 'name': plan.name} for plan in plans_by_creation
        ])

    def test_case_list_progress_counts_all_filtered_pages(self):
        module = TestCaseModule.objects.create(project=self.project, name='登录模块')
        TestCase.objects.filter(pk__in=[self.case_a.pk, self.case_b.pk]).update(module=module)
        outside = TestCase.objects.create(project=self.project, title='未分配用例', author=self.user)
        plan = self.create_plan(testcase_ids=[self.case_a.pk, self.case_b.pk, outside.pk])
        run = plan.test_runs.get()
        run.run_cases.filter(testcase=self.case_a).update(status='passed')
        run.run_cases.filter(testcase=outside).update(status='failed')
        url = f'/api/executions/runs/{run.pk}/cases/'

        page = self.client.get(url, {'module': module.pk, 'page_size': 1})
        self.assertEqual(page.status_code, status.HTTP_200_OK)
        self.assertEqual(len(page.data['results']), 1)
        self.assertEqual(page.data['progress'], {
            'total': 2, 'tested': 1, 'untested': 1, 'passed': 1,
            'failed': 0, 'blocked': 0, 'skipped': 0, 'progress': 50.0,
        })
        second_page = self.client.get(url, {'module': module.pk, 'page_size': 1, 'page': 2})
        self.assertEqual(second_page.status_code, status.HTTP_200_OK)
        self.assertNotIn('progress', second_page.data)

        filtered = self.client.get(url, {'module': module.pk, 'status': 'passed'})
        self.assertEqual(filtered.data['progress']['total'], 1)
        self.assertEqual(filtered.data['progress']['progress'], 100.0)
        empty = self.client.get(url, {'module': module.pk, 'status': 'failed'})
        self.assertEqual(empty.data['progress']['total'], 0)
        self.assertEqual(empty.data['progress']['progress'], 0)

        overview = self.client.get(self.detail_url(plan), {'overview': 'true'})
        self.assertEqual(overview.data['test_runs'][0]['progress']['total'], 3)
        self.assertEqual(overview.data['test_runs'][0]['progress']['failed'], 1)

    def test_create_saves_description_and_builds_runs(self):
        response = self.client.post(self.list_url, {
            'name': '接口创建',
            'description': '页面填写的描述',
            'projects': [self.project.id],
            'version': self.version.id,
            'testcases': [self.case_a.id],
            'assignees': [self.assignee.id],
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        plan = TestPlan.objects.get(id=response.data['id'])
        self.assertEqual(plan.creator, self.user)
        self.assertEqual(plan.description, '页面填写的描述')
        self.assertEqual(plan.version, self.version)
        self.assertEqual(self.run_case(plan, self.case_a).executed_by, self.assignee)

    def test_create_allows_plan_without_testcases(self):
        response = self.client.post(self.list_url, {
            'name': '稍后关联用例的计划',
            'projects': [self.project.id],
            'testcases': [],
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        plan = TestPlan.objects.get(id=response.data['id'])
        self.assertFalse(TestRunCase.objects.filter(test_run__test_plan=plan).exists())

    def test_create_defaults_executor_to_single_assignee_or_request_user(self):
        for assignees, expected in (([], self.user), ([self.assignee.id], self.assignee),
                                    ([self.user.id, self.assignee.id], self.user)):
            with self.subTest(assignees=assignees):
                response = self.client.post(self.list_url, {
                    'name': '默认执行人', 'projects': [self.project.id],
                    'testcases': [self.case_a.id], 'assignees': assignees,
                }, format='json')
                self.assertEqual(response.status_code, status.HTTP_201_CREATED)
                row = self.run_case(response.data['id'], self.case_a)
                self.assertEqual(row.executed_by, expected)
                self.assertEqual(row.status, 'untested')
                self.assertIsNone(row.executed_at)
                self.assertFalse(row.history.exists())

    def test_link_and_update_use_operator_and_preserve_existing_execution(self):
        # 操作人与计划创建者、原执行人均不同，避免错误回退到计划创建者。
        operator = User.objects.create(username='plan_operator', email='operator@example.com')
        self.project.members.add(operator)
        self.client.force_authenticate(operator)
        cases = [self.case_a.id, self.case_b.id]
        for endpoint in ('link_testcases', 'patch', 'put'):
            for assignees, expected in (([], operator), ([self.assignee.id], self.assignee),
                                        ([self.user.id, self.assignee.id], operator)):
                with self.subTest(endpoint=endpoint, assignees=assignees):
                    plan = self.create_plan(testcase_ids=[self.case_a.id])
                    old = self.run_case(plan, self.case_a)
                    services.update_run_case_results(user=self.assignee, results=[{
                        'run_case_id': old.id, 'status': 'passed',
                        'actual_result': '原结果', 'comments': '原备注',
                    }])
                    original = TestRunCase.objects.filter(pk=old.pk).values().get()
                    history = list(old.history.values())

                    if endpoint == 'link_testcases':
                        plan.assignees.set(assignees)
                        response = self.client.post(
                            f'{self.detail_url(plan)}link_testcases/', {'testcases': cases}, format='json')
                    else:
                        # 更新指派名单和新增用例在同次请求中完成，默认值须取更新后的名单。
                        response = getattr(self.client, endpoint)(self.detail_url(plan), {
                            'name': plan.name, 'assignees': assignees, 'testcases': cases,
                        }, format='json')
                    self.assertEqual(response.status_code, status.HTTP_200_OK)
                    new = self.run_case(plan, self.case_b)
                    self.assertEqual(new.executed_by, expected)
                    self.assertEqual(new.status, 'untested')
                    self.assertIsNone(new.executed_at)
                    self.assertFalse(new.history.exists())
                    self.assertEqual(TestRunCase.objects.filter(pk=old.pk).values().get(), original)
                    self.assertEqual(list(old.history.values()), history)

    def test_status_toggle_keeps_version_and_runs(self):
        plan = self.create_plan()

        response = self.client.patch(self.detail_url(plan), {'is_active': False}, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        plan.refresh_from_db()
        self.assertFalse(plan.is_active)
        self.assertEqual(plan.version, self.version)
        self.assertEqual(list(plan.assignees.all()), [self.assignee])
        self.assertEqual(TestRunCase.objects.filter(test_run__test_plan=plan).count(), 2)

    def test_full_update_syncs_runs_and_clears_assignees(self):
        plan = self.create_plan()
        TestRunCase.objects.filter(pk=self.run_case(plan, self.case_a).pk).update(status='failed')

        response = self.client.put(self.detail_url(plan), {
            'name': '回归计划-v2',
            'description': '改过的描述',
            'projects': [self.project.id],
            'version': None,
            'testcases': [self.case_a.id],
            'assignees': [],
            'is_active': True,
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        plan.refresh_from_db()
        self.assertEqual((plan.name, plan.description), ('回归计划-v2', '改过的描述'))
        self.assertIsNone(plan.version)
        self.assertFalse(plan.assignees.exists())
        self.assertEqual(self.run_case(plan, self.case_a).status, 'failed')
        self.assertFalse(
            TestRunCase.objects.filter(test_run__test_plan=plan, testcase=self.case_b).exists())

    def test_link_testcases_replaces_plan_cases(self):
        plan = self.create_plan(testcase_ids=[self.case_a.id])

        response = self.client.post(
            f'{self.detail_url(plan)}link_testcases/', {'testcases': [self.case_b.id]}, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            list(TestRunCase.objects.filter(test_run__test_plan=plan).values_list('testcase_id', flat=True)),
            [self.case_b.id],
        )

    def test_removing_case_deletes_run_case_and_history_only_in_target_plan(self):
        # 关联弹窗、计划编辑和详情页删除均须移除执行用例，不能删除功能用例或其他计划记录。
        for endpoint in ('link_testcases', 'patch', 'delete'):
            with self.subTest(endpoint=endpoint):
                plan = self.create_plan()
                other_plan = self.create_plan(testcase_ids=[self.case_a.id])
                removed = self.run_case(plan, self.case_a)
                other = self.run_case(other_plan, self.case_a)
                services.update_run_case_results(user=self.user, results=[
                    {'run_case_id': row.id, 'status': 'passed'} for row in (removed, other)])
                other_before = TestRunCase.objects.filter(pk=other.pk).values().get()
                other_history = list(other.history.values())
                if endpoint == 'link_testcases':
                    response = self.client.post(f'{self.detail_url(plan)}link_testcases/',
                                                {'testcases': [self.case_b.id]}, format='json')
                elif endpoint == 'patch':
                    response = self.client.patch(self.detail_url(plan),
                                                 {'testcases': [self.case_b.id]}, format='json')
                else:
                    response = self.client.delete(f'/api/executions/run_cases/{removed.id}/')
                self.assertEqual(response.status_code, 204 if endpoint == 'delete' else 200)
                self.assertFalse(TestRunCase.objects.filter(pk=removed.pk).exists())
                self.assertFalse(TestRunCaseHistory.objects.filter(run_case_id=removed.pk).exists())
                self.assertFalse(removed.test_run.testcases.filter(pk=self.case_a.id).exists())
                self.assertTrue(removed.test_run.testcases.filter(pk=self.case_b.id).exists())
                self.assertTrue(TestCase.objects.filter(pk=self.case_a.pk).exists())
                self.assertEqual(TestRunCase.objects.filter(pk=other.pk).values().get(), other_before)
                self.assertEqual(list(other.history.values()), other_history)
