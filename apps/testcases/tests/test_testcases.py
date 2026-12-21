from io import BytesIO
from tempfile import TemporaryDirectory
from datetime import datetime

from django.core.files.base import ContentFile
from django.test import override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient, APITestCase
from openpyxl import Workbook, load_workbook

from apps.projects.models import Project, ProjectMember
from apps.testcases.models import TestCase as TCModel, TestCaseAutomationLink, TestCaseImportRecord, TestCaseModule, TestCaseStep, TestCaseComment
from apps.testcases.services import TestCaseExcelImportService, TestCaseImportTemplateService
from apps.users.models import User
from apps.api_testing.models import ApiProject, ScenarioCase, ScenarioCaseFolder
from apps.ui_automation.models import TestCase as UiTestCase, TestCaseFolder as UiTestCaseFolder, UiProject

# 注意：testcase-list / testcase-detail URL name 与 ui_automation 模块的 router 冲突，
# 这里直接使用路径常量以避免 reverse() 解析到错误的路由。
TC_LIST_URL = '/api/testcases/'


def tc_detail_url(pk):
    return f'/api/testcases/{pk}/'


class TestCaseApiTests(APITestCase):
    """Testcases 模块 - 测试用例 API 冒烟测试"""

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(username='tc_tester', password='pass123456')
        self.other_user = User.objects.create_user(username='tc_other', password='pass123456')
        self.project = Project.objects.create(name='用例测试项目', owner=self.user)
        ProjectMember.objects.create(project=self.project, user=self.user, role='tester')
        self.client.force_authenticate(self.user)
        self.list_url = TC_LIST_URL

    def test_list_requires_authentication(self):
        """未认证用户无法访问用例列表"""
        anon_client = APIClient()
        response = anon_client.get(self.list_url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_create_testcase(self):
        """创建测试用例"""
        payload = {
            'title': '登录功能验证',
            'description': '验证正常登录流程',
            'preconditions': '用户已注册',
            'steps': [
                {'action': '打开登录页', 'expected': '登录页正常展示'},
                {'action': '输入账号密码', 'expected': '输入框正常回显'},
                {'action': '点击登录', 'expected': '登录成功进入首页'},
            ],
            'priority': 'high',
            'test_type': 'functional',
            'project_id': self.project.id,
        }
        response = self.client.post(self.list_url, payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['title'], '登录功能验证')
        self.assertEqual(response.data['status'], 'active')
        self.assertEqual(TCModel.objects.count(), 1)
        self.assertEqual(TCModel.objects.get().status, 'active')

    def test_list_testcases_with_pagination(self):
        """列表查询支持分页"""
        for i in range(15):
            TCModel.objects.create(
                title=f'用例{i}', project=self.project, author=self.user,
            )

        response = self.client.get(self.list_url, {'page': 1, 'page_size': 5})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 5)
        self.assertEqual(response.data['count'], 15)

    def test_list_summary_counts_each_case_once(self):
        """负责人同时是成员时用例不重复，自动化统计总数与分页总数一致"""
        ProjectMember.objects.create(project=self.project, user=self.other_user, role='tester')
        for i in range(3):
            TCModel.objects.create(
                title=f'用例{i}', project=self.project, author=self.user, automatability=i != 0,
            )

        response = self.client.get(self.list_url, {'page': 1, 'page_size': 2})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 3)
        self.assertEqual(response.data['automation_summary']['total'], 3)
        self.assertEqual(response.data['automation_summary']['automatable_total'], 2)
        self.assertEqual(len({case['id'] for case in response.data['results']}), 2)

    def test_retrieve_testcase_detail(self):
        """获取用例详情"""
        tc = TCModel.objects.create(
            title='详情测试', project=self.project, author=self.user,
        )
        TestCaseStep.objects.create(testcase=tc, sort_order=0, action='点击按钮', expected='跳转')
        detail_url = tc_detail_url(tc.id)
        response = self.client.get(detail_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['title'], '详情测试')
        self.assertEqual(len(response.data['steps']), 1)

    def test_update_testcase(self):
        """更新测试用例"""
        tc = TCModel.objects.create(
            title='旧标题', project=self.project, author=self.user,
        )
        detail_url = tc_detail_url(tc.id)
        response = self.client.patch(detail_url, {'title': '新标题'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        tc.refresh_from_db()
        self.assertEqual(tc.title, '新标题')

    def test_bulk_update_automatability_updates_only_selected_cases(self):
        """批量设为否或是均能保存，列表的可自动化统计随之更新。"""
        selected = [TCModel.objects.create(title=f'已选{i}', project=self.project, author=self.user) for i in range(2)]
        unselected = TCModel.objects.create(title='未选', project=self.project, author=self.user)
        ids = [case.id for case in selected]

        for value, expected_total in [(False, 1), (True, 3)]:
            with self.subTest(automatability=value):
                response = self.client.post(f'{self.list_url}bulk-update/', {
                    'testcase_ids': [*ids, ids[0]], 'automatability': value,
                }, format='json')
                self.assertEqual(response.status_code, status.HTTP_200_OK)
                self.assertEqual(response.data['updated'], 2)
                self.assertEqual(TCModel.objects.filter(pk__in=ids, automatability=value).count(), 2)
                unselected.refresh_from_db()
                self.assertTrue(unselected.automatability)
                response = self.client.get(self.list_url)
                self.assertEqual(response.data['automation_summary']['automatable_total'], expected_total)

    def test_bulk_update_rejects_inaccessible_cases_without_updating_any(self):
        """混入无权访问的用例时，已授权用例也不会被修改。"""
        selected = TCModel.objects.create(title='已选', project=self.project, author=self.user)
        other_project = Project.objects.create(name='其他项目', owner=self.other_user)
        inaccessible = TCModel.objects.create(title='无权访问', project=other_project, author=self.other_user)
        response = self.client.post(f'{self.list_url}bulk-update/', {
            'testcase_ids': [selected.id, inaccessible.id], 'automatability': False,
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        selected.refresh_from_db()
        inaccessible.refresh_from_db()
        self.assertTrue(selected.automatability)
        self.assertTrue(inaccessible.automatability)

    def test_bulk_update_changes_only_the_requested_fields(self):
        """一次提交多个字段，所选项目的共同成员可设为维护人。"""
        other_project = Project.objects.create(name='第二个项目', owner=self.other_user)
        ProjectMember.objects.create(project=other_project, user=self.user, role='tester')
        ProjectMember.objects.create(project=self.project, user=self.other_user, role='tester')
        selected = [
            TCModel.objects.create(title='已选一', project=self.project, author=self.user),
            TCModel.objects.create(title='已选二', project=other_project, author=self.user, automatability=False),
        ]
        unselected = TCModel.objects.create(title='未选', project=self.project, author=self.user)
        response = self.client.post(f'{self.list_url}bulk-update/', {
            'testcase_ids': [case.id for case in selected],
            'priority': 'critical', 'test_type': 'api', 'maintainer_id': self.other_user.id,
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['updated'], 2)
        for case, original_automatability in zip(selected, [True, False]):
            case.refresh_from_db()
            self.assertEqual((case.priority, case.test_type, case.author_id), ('critical', 'api', self.other_user.id))
            self.assertEqual(case.automatability, original_automatability)
        unselected.refresh_from_db()
        self.assertEqual((unselected.priority, unselected.test_type, unselected.author_id), ('medium', 'functional', self.user.id))

    def test_bulk_update_rolls_back_when_maintainer_is_ineligible_for_one_project(self):
        """维护人须有资格维护每条用例，否则其他字段也不会部分保存。"""
        ProjectMember.objects.create(project=self.project, user=self.other_user, role='tester')
        other_project = Project.objects.create(name='第二个项目', owner=self.user)
        first = TCModel.objects.create(title='已选一', project=self.project, author=self.user)
        second = TCModel.objects.create(title='已选二', project=other_project, author=self.user)
        response = self.client.post(f'{self.list_url}bulk-update/', {
            'testcase_ids': [first.id, second.id], 'maintainer_id': self.other_user.id, 'priority': 'high',
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('maintainer_id', response.data)
        for case in [first, second]:
            case.refresh_from_db()
            self.assertEqual((case.priority, case.author_id), ('medium', self.user.id))

    def test_bulk_update_validates_choices_and_requires_changes(self):
        """空修改及无效的优先级或测试类型均会被拒绝。"""
        case = TCModel.objects.create(title='已选', project=self.project, author=self.user)
        for updates, error_field in [({}, 'non_field_errors'), ({'priority': 'other'}, 'priority'),
                                     ({'test_type': 'other'}, 'test_type')]:
            with self.subTest(updates=updates):
                response = self.client.post(f'{self.list_url}bulk-update/', {
                    'testcase_ids': [case.id], **updates,
                }, format='json')
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn(error_field, response.data)

    def test_delete_testcase(self):
        """删除测试用例"""
        tc = TCModel.objects.create(
            title='待删除', project=self.project, author=self.user,
        )
        detail_url = tc_detail_url(tc.id)
        response = self.client.delete(detail_url)
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertEqual(TCModel.objects.count(), 0)

    def test_search_testcase_by_title(self):
        """按标题搜索用例"""
        TCModel.objects.create(
            title='支付流程验证', project=self.project, author=self.user,
        )
        TCModel.objects.create(
            title='登录流程验证', project=self.project, author=self.user,
        )
        response = self.client.get(self.list_url, {'search': '支付'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 1)
        self.assertIn('支付', response.data['results'][0]['title'])

    def test_search_testcase_by_id(self):
        """输入纯数字时按 ID 精确匹配用例"""
        target = TCModel.objects.create(
            title='目标用例', project=self.project, author=self.user,
        )
        TCModel.objects.create(
            title='其他用例', project=self.project, author=self.user,
        )
        response = self.client.get(self.list_url, {'search': str(target.id)})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 1)
        self.assertEqual(response.data['results'][0]['id'], target.id)

    def test_search_does_not_match_description(self):
        """搜索不再匹配用例描述，仅匹配标题或 ID"""
        TCModel.objects.create(
            title='标题无关键词', description='描述里有唯一关键词',
            project=self.project, author=self.user,
        )
        response = self.client.get(self.list_url, {'search': '唯一关键词'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 0)

    def test_filter_by_priority(self):
        """按优先级过滤用例"""
        TCModel.objects.create(
            title='高优用例', project=self.project, author=self.user, priority='high',
        )
        TCModel.objects.create(
            title='低优用例', project=self.project, author=self.user, priority='low',
        )
        response = self.client.get(self.list_url, {'priority': 'high'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 1)
        self.assertEqual(response.data['results'][0]['priority'], 'high')

    def test_only_project_members_see_testcases(self):
        """非项目成员无法看到用例"""
        TCModel.objects.create(
            title='内部用例', project=self.project, author=self.user,
        )
        self.client.force_authenticate(self.other_user)
        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 0)


class TestCaseModuleApiTests(APITestCase):
    """模块树层级、移动和用例归属的接口验证。"""

    def setUp(self):
        self.user = User.objects.create_user(username='module_tester', password='pass123456')
        self.project = Project.objects.create(name='模块测试项目', owner=self.user)
        self.other_project = Project.objects.create(name='其他项目', owner=self.user)
        self.client.force_authenticate(self.user)

    def create_module(self, project=None, parent=None, name='模块'):
        return TestCaseModule.objects.create(project=project or self.project, parent=parent, name=name)

    def test_module_creation_enforces_eight_level_limit(self):
        parent = None
        for level in range(1, 9):
            response = self.client.post('/api/testcases/modules/', {
                'project_id': self.project.id, 'parent_id': parent, 'name': f'第{level}层',
            }, format='json')
            self.assertEqual(response.status_code, status.HTTP_201_CREATED)
            parent = response.data['id']

        response = self.client.post('/api/testcases/modules/', {
            'project_id': self.project.id, 'parent_id': parent, 'name': '第9层',
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_module_move_rejects_cycle_and_depth_overflow(self):
        root = self.create_module(name='根')
        child = self.create_module(parent=root, name='子')
        response = self.client.put(f'/api/testcases/modules/{root.id}/', {'parent_id': child.id}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        deep_parent = None
        for level in range(1, 8):
            deep_parent = self.create_module(name=f'深{level}') if deep_parent is None else self.create_module(parent=deep_parent, name=f'深{level}')
        response = self.client.put(f'/api/testcases/modules/{root.id}/', {'parent_id': deep_parent.id}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_module_move_rejects_cross_project_parent(self):
        module = self.create_module(name='待移动')
        foreign_parent = self.create_module(project=self.other_project, name='外部模块')
        response = self.client.put(f'/api/testcases/modules/{module.id}/', {'parent_id': foreign_parent.id}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_module_reorder_persists_manual_sibling_order(self):
        first = self.create_module(name='Charlie')
        second = self.create_module(name='Alpha')
        third = self.create_module(name='Bravo')

        response = self.client.get('/api/testcases/modules/', {'project': self.project.id})
        self.assertEqual([module['name'] for module in response.data], ['Alpha', 'Bravo', 'Charlie'])

        response = self.client.post('/api/testcases/modules/reorder/', {
            'project_id': self.project.id,
            'parent_id': None,
            'module_ids': [first.id, second.id, third.id],
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        response = self.client.get('/api/testcases/modules/', {'project': self.project.id})
        self.assertEqual([module['id'] for module in response.data], [first.id, second.id, third.id])

    def test_module_reorder_requires_the_complete_sibling_set(self):
        parent = self.create_module(name='父目录')
        child = self.create_module(parent=parent, name='子目录')
        sibling = self.create_module(name='另一个根目录')

        response = self.client.post('/api/testcases/modules/reorder/', {
            'project_id': self.project.id,
            'parent_id': None,
            'module_ids': [parent.id],
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        response = self.client.post('/api/testcases/modules/reorder/', {
            'project_id': self.project.id,
            'parent_id': parent.id,
            'module_ids': [sibling.id],
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        response = self.client.post('/api/testcases/modules/reorder/', {
            'project_id': self.project.id,
            'parent_id': parent.id,
            'module_ids': [child.id, child.id],
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_new_and_moved_modules_are_appended_to_siblings(self):
        self.create_module(name='Zulu')
        self.create_module(name='Alpha')
        response = self.client.post('/api/testcases/modules/', {
            'project_id': self.project.id, 'parent_id': None, 'name': 'Aardvark',
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        destination = self.create_module(name='目标目录')
        self.create_module(parent=destination, name='Zulu 子目录')
        self.create_module(parent=destination, name='Alpha 子目录')
        source = self.create_module(name='待移动目录')
        response = self.client.put(f'/api/testcases/modules/{source.id}/', {
            'parent_id': destination.id,
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        response = self.client.get('/api/testcases/modules/', {'project': self.project.id})
        roots = {module['name']: module for module in response.data}
        root_names = [module['name'] for module in response.data]
        self.assertLess(root_names.index('Alpha'), root_names.index('Zulu'))
        self.assertEqual(root_names[-1], 'Aardvark')
        self.assertEqual(
            [module['name'] for module in roots['目标目录']['children']],
            ['Alpha 子目录', 'Zulu 子目录', '待移动目录'],
        )

    def test_module_filter_includes_descendants_and_cases_can_move_to_unassigned(self):
        parent = self.create_module(name='父模块')
        child = self.create_module(parent=parent, name='子模块')
        case = TCModel.objects.create(title='子模块用例', project=self.project, author=self.user, module=child)
        response = self.client.get(TC_LIST_URL, {'project': self.project.id, 'module': parent.id, 'include_children': 'true'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)

        response = self.client.post('/api/testcases/move/', {'testcase_ids': [case.id], 'module_id': None}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        case.refresh_from_db()
        self.assertIsNone(case.module_id)

    def test_module_tree_can_include_unassigned_count(self):
        parent = self.create_module(name='父模块')
        child = self.create_module(parent=parent, name='子模块')
        TCModel.objects.create(title='子模块用例', project=self.project, author=self.user, module=child)
        TCModel.objects.create(title='未分配用例1', project=self.project, author=self.user)
        TCModel.objects.create(title='未分配用例2', project=self.project, author=self.user)
        TCModel.objects.create(title='其他项目用例', project=self.other_project, author=self.user)

        # 默认仍返回模块树数组，兼容只需要模块树的调用方
        response = self.client.get('/api/testcases/modules/', {'project': self.project.id})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([(module['name'], module['count']) for module in response.data], [('父模块', 1)])

        response = self.client.get('/api/testcases/modules/', {
            'project': self.project.id, 'include_unassigned': 'true',
        })
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['unassigned_count'], 2)
        self.assertEqual(response.data['modules'][0]['count'], 1)
        self.assertEqual(response.data['modules'][0]['children'][0]['count'], 1)


class TestCaseImportTemplateTests(APITestCase):
    def test_template_matches_module_columns_and_case_fields(self):
        workbook = load_workbook(TestCaseImportTemplateService.build_template(), read_only=True)
        headers = list(next(workbook.worksheets[0].iter_rows(min_row=1, max_row=1, values_only=True)))
        self.assertEqual(headers[:3], [f'{level}级模块' for level in ('一', '二', '三')])
        self.assertEqual(headers[3:], ['用例标题', '优先级', '测试类型', '前置条件', '操作步骤', '预期结果', '备注', '维护人'])


class TestCaseModuleFilterTests(APITestCase):
    """右侧列表条件必须同步到目录数量，且统计覆盖全部分页及子模块。"""

    def setUp(self):
        self.user = User.objects.create_user(username='module_filter_user')
        self.maintainer = User.objects.create_user(username='module_filter_maintainer')
        self.project = Project.objects.create(name='筛选项目', owner=self.user)
        ProjectMember.objects.create(project=self.project, user=self.user, role='tester')
        self.parent = TestCaseModule.objects.create(project=self.project, name='父模块')
        self.child = TestCaseModule.objects.create(project=self.project, name='子模块', parent=self.parent)
        self.sibling = TestCaseModule.objects.create(project=self.project, name='其他模块')
        self.cases = []
        for title, module, priority, automatability, author, day in [
            ('登录成功', self.child, 'high', True, self.user, 1),
            ('登录失败', self.child, 'low', False, self.maintainer, 2),
            ('登录超时', self.sibling, 'high', False, self.user, 3),
            ('支付成功', None, 'high', True, self.maintainer, 2),
        ]:
            case = TCModel.objects.create(
                title=title, module=module, priority=priority, automatability=automatability,
                author=author, project=self.project,
            )
            TCModel.objects.filter(pk=case.pk).update(
                created_at=timezone.make_aware(datetime(2026, 12, day, 12)),
            )
            self.cases.append(case)
        self.client.force_authenticate(self.user)

    def test_module_counts_match_list_filters_and_restore_when_cleared(self):
        for filters, expected_ids in [
            ({'search': '登录'}, [0, 1, 2]),
            ({'search': str(self.cases[0].id)}, [0]),
            ({'priority': 'high'}, [0, 2, 3]),
            ({'automatability': 'false'}, [1, 2]),
            ({'maintainer': self.maintainer.id}, [1, 3]),
            ({'start_date': '2026-12-02', 'end_date': '2026-12-02'}, [1, 3]),
            ({'search': '登录', 'priority': 'high', 'automatability': 'true',
              'maintainer': self.user.id, 'start_date': '2026-12-01', 'end_date': '2026-12-02'}, [0]),
            ({'search': '没有匹配项'}, []),
            ({}, [0, 1, 2, 3]),
        ]:
            with self.subTest(filters=filters):
                params = {'project': self.project.id, **filters}
                response = self.client.get('/api/testcases/modules/', {**params, 'include_unassigned': 'true'})
                self.assertEqual(response.status_code, status.HTTP_200_OK)
                roots = {node['id']: node for node in response.data['modules']}
                expected = [self.cases[index] for index in expected_ids]
                child_count = sum(case.module_id == self.child.id for case in expected)
                self.assertEqual(roots[self.parent.id]['count'], child_count)
                self.assertEqual(roots[self.parent.id]['children'][0]['count'], child_count)
                self.assertEqual(roots[self.sibling.id]['count'], sum(case.module_id == self.sibling.id for case in expected))
                self.assertEqual(response.data['unassigned_count'], sum(case.module_id is None for case in expected))
                # 即使列表每页只有一条，左侧仍反映全部匹配用例。
                listing = self.client.get(TC_LIST_URL, {**params, 'page_size': 1})
                self.assertEqual(listing.status_code, status.HTTP_200_OK)
                self.assertEqual(listing.data['count'], len(expected))
                self.assertEqual(sum(node['count'] for node in roots.values()) + response.data['unassigned_count'], len(expected))

    def test_module_counts_ignore_selected_directory_pagination_and_ordering(self):
        response = self.client.get('/api/testcases/modules/', {
            'project': self.project.id, 'include_unassigned': 'true', 'search': '登录',
            'module': self.child.id, 'page': 2, 'page_size': 1, 'ordering': '-priority',
        })
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        counts = {node['id']: node['count'] for node in response.data['modules']}
        self.assertEqual(counts, {self.parent.id: 2, self.sibling.id: 1})
        self.assertEqual(response.data['unassigned_count'], 0)

    def test_module_filters_validate_dates_and_project_access(self):
        for date_value in ['invalid', '2026-02-30']:
            response = self.client.get('/api/testcases/modules/', {
                'project': self.project.id, 'start_date': date_value,
            })
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        private_project = Project.objects.create(name='无权访问项目', owner=self.maintainer)
        response = self.client.get('/api/testcases/modules/', {
            'project': private_project.id, 'search': '登录',
        })
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


class TestCaseModuleImportTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='module_importer', password='pass123456')
        self.project = Project.objects.create(name='模块导入项目', owner=self.user)

    def test_import_builds_and_reuses_module_hierarchy_from_eight_level_columns(self):
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.title = '用例导入模板'
        module_headers = [f'{level}级模块' for level in ('一', '二', '三', '四', '五', '六', '七', '八')]
        worksheet.append(module_headers + TestCaseImportTemplateService.HEADERS[3:])
        full_path = [f'模块{level}' for level in range(1, 9)]
        case_fields = ['高', '功能测试', '', '步骤描述', '预期结果', '备注内容', '']
        worksheet.append(full_path + ['完整路径用例1'] + case_fields)
        worksheet.append(full_path + ['完整路径用例2'] + case_fields)
        worksheet.append(['模块1'] + [''] * 7 + ['一级模块用例'] + ['中', '功能测试', '', '步骤描述', '预期结果', '', ''])
        worksheet.append([''] * 8 + ['无模块用例'] + ['低', '功能测试', '', '步骤描述', '预期结果', '', ''])
        worksheet.append(['跳级父模块', '', '跳级子模块'] + [''] * 5 + ['跳级用例'] + ['中', '功能测试', '', '步骤描述', '预期结果', '', ''])
        output = BytesIO()
        workbook.save(output)

        with TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            record = TestCaseImportRecord.objects.create(
                import_no='IMP_MODULE_PATH_TEST',
                project=self.project,
                created_by=self.user,
            )
            record.import_file.save('module-paths.xlsx', ContentFile(output.getvalue()), save=True)
            summary = TestCaseExcelImportService.import_record(record)

        self.assertEqual((summary.total_rows, summary.success_count, summary.failed_count), (5, 4, 1))
        self.assertIn('模块层级不能跳级填写', summary.failure_details[0]['errors'])
        self.assertEqual(TestCaseModule.objects.filter(project=self.project).count(), 8)

        leaf = TestCaseModule.objects.get(project=self.project, name='模块8')
        self.assertEqual(leaf.parent.name, '模块7')
        self.assertEqual(leaf.parent.parent.name, '模块6')
        full_path_cases = TCModel.objects.filter(title__startswith='完整路径用例')
        self.assertEqual(full_path_cases.count(), 2)
        self.assertEqual(set(TCModel.objects.values_list('status', flat=True)), {'active'})
        self.assertEqual(set(full_path_cases.values_list('module_id', flat=True)), {leaf.id})
        self.assertEqual(set(full_path_cases.values_list('priority', flat=True)), {'high'})
        self.assertEqual(TCModel.objects.get(title='一级模块用例').module.name, '模块1')
        self.assertEqual(TCModel.objects.get(title='一级模块用例').priority, 'medium')
        self.assertIsNone(TCModel.objects.get(title='无模块用例').module_id)
        self.assertEqual(TCModel.objects.get(title='无模块用例').priority, 'low')

    def test_import_preserves_optional_created_and_updated_timestamps(self):
        created_at = datetime(2023, 4, 5, 6, 7, 8)
        updated_at = datetime(2024, 5, 6, 7, 8, 9)
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.title = '用例导入模板'
        worksheet.append(TestCaseImportTemplateService.HEADERS + ['创建时间', '更新时间'])
        worksheet.append([''] * 3 + [
            '时间导入用例', '中', '功能测试', '', '步骤描述', '预期结果', '', '', created_at, updated_at,
        ])
        output = BytesIO()
        workbook.save(output)

        with TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            record = TestCaseImportRecord.objects.create(
                import_no='IMP_IMPORT_CASE_TIMESTAMPS',
                project=self.project,
                created_by=self.user,
            )
            record.import_file.save('case-timestamps.xlsx', ContentFile(output.getvalue()), save=True)
            summary = TestCaseExcelImportService.import_record(record)

        self.assertEqual((summary.success_count, summary.failed_count), (1, 0))
        testcase = TCModel.objects.get(title='时间导入用例')
        self.assertEqual(testcase.created_at, timezone.make_aware(created_at, timezone.get_current_timezone()))
        self.assertEqual(testcase.updated_at, timezone.make_aware(updated_at, timezone.get_current_timezone()))

    def test_import_accepts_reordered_headers(self):
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.title = '用例导入模板'
        headers = ['操作步骤', '二级模块', '用例标题', '优先级', '测试类型', '前置条件', '预期结果', '备注', '维护人', '一级模块']
        worksheet.append(headers)
        worksheet.append(['步骤描述', '子模块', '可调换顺序用例', '高', '功能测试', '', '预期结果', '', '', '父模块'])
        output = BytesIO()
        workbook.save(output)

        with TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            record = TestCaseImportRecord.objects.create(
                import_no='IMP_IMPORT_REORDERED_HEADERS',
                project=self.project,
                created_by=self.user,
            )
            record.import_file.save('reordered-headers.xlsx', ContentFile(output.getvalue()), save=True)
            summary = TestCaseExcelImportService.import_record(record)

        self.assertEqual((summary.success_count, summary.failed_count), (1, 0))
        testcase = TCModel.objects.get(title='可调换顺序用例')
        self.assertEqual(
            list(testcase.step_details.values_list('action', 'expected')),
            [('步骤描述', '预期结果')],
        )
        self.assertEqual(testcase.priority, 'high')
        self.assertEqual(testcase.module.name, '子模块')
        self.assertEqual(testcase.module.parent.name, '父模块')

    def test_import_reads_first_sheet_regardless_of_name(self):
        """工作表名称不限：始终读取第一个 sheet，后续 sheet 全部忽略。"""
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.title = '随意命名的工作表'
        worksheet.append(TestCaseImportTemplateService.HEADERS)
        worksheet.append([''] * 3 + ['首个工作表用例', '中', '功能测试', '', '#打开页面', '#页面展示', '', ''])
        # 旧逻辑会按名称读取这张表，用干扰数据验证它确实被忽略
        other = workbook.create_sheet('用例导入模板')
        other.append(['干扰数据'])
        other.append(['不应被导入'])
        output = BytesIO()
        workbook.save(output)

        with TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            record = TestCaseImportRecord.objects.create(
                import_no='IMP_IMPORT_FIRST_SHEET',
                project=self.project,
                created_by=self.user,
            )
            record.import_file.save('arbitrary-sheet.xlsx', ContentFile(output.getvalue()), save=True)
            summary = TestCaseExcelImportService.import_record(record)

        self.assertEqual((summary.success_count, summary.failed_count), (1, 0))
        self.assertTrue(TCModel.objects.filter(title='首个工作表用例').exists())
        self.assertFalse(TCModel.objects.filter(title='不应被导入').exists())

    def test_import_rejects_legacy_header_names(self):
        """旧表头「用例名称」「用例描述」「步骤描述」不再兼容，必须改用模板新表头。"""
        variants = [('用例名称', '步骤描述'), ('用例描述', '操作步骤'), ('用例名称', '操作步骤')]
        for index, (title_header, steps_header) in enumerate(variants):
            headers = list(TestCaseImportTemplateService.HEADERS)
            headers[3] = title_header
            headers[7] = steps_header
            workbook = Workbook()
            workbook.active.append(headers)
            workbook.active.append([''] * 3 + ['旧表头用例', '中', '功能测试', '', '#点击按钮', '#按钮响应', '', ''])
            output = BytesIO()
            workbook.save(output)

            with TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
                record = TestCaseImportRecord.objects.create(
                    import_no=f'IMP_IMPORT_LEGACY_HEADERS_{index}',
                    project=self.project,
                    created_by=self.user,
                )
                record.import_file.save(f'legacy-headers-{index}.xlsx', ContentFile(output.getvalue()), save=True)
                with self.assertRaises(ValueError) as context:
                    TestCaseExcelImportService.import_record(record)

            self.assertIn('表头不匹配', str(context.exception), (title_header, steps_header))
            self.assertFalse(TCModel.objects.filter(title='旧表头用例').exists())

    def test_downloaded_template_is_importable(self):
        """下载的模板（首个工作表 + 填写说明）示例行可直接导入。"""
        template = TestCaseImportTemplateService.build_template()
        with TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            record = TestCaseImportRecord.objects.create(
                import_no='IMP_IMPORT_DOWNLOADED_TEMPLATE',
                project=self.project,
                created_by=self.user,
            )
            record.import_file.save('template.xlsx', ContentFile(template.getvalue()), save=True)
            summary = TestCaseExcelImportService.import_record(record)

        self.assertEqual((summary.success_count, summary.failed_count), (1, 0))
        self.assertTrue(TCModel.objects.filter(title='用户登录成功校验').exists())


class TestCaseAutomationLinkTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='automation_link_user', password='pass123456')
        self.workspace_project = Project.objects.create(name='自动化关联项目', owner=self.user)
        self.test_case = TCModel.objects.create(
            title='正式登录用例',
            project=self.workspace_project,
            author=self.user,
        )
        self.ui_project = UiProject.objects.create(
            name='UI关联项目',
            base_url='https://example.test',
            owner=self.user,
            workspace_project=self.workspace_project,
        )
        self.ui_folder = UiTestCaseFolder.objects.create(name='UI登录目录', project=self.ui_project)
        self.ui_case = UiTestCase.objects.create(
            name='UI登录流程',
            project=self.ui_project,
            folder=self.ui_folder,
            created_by=self.user,
        )
        self.api_project = ApiProject.objects.create(
            name='接口关联项目',
            project_type='HTTP',
            status='IN_PROGRESS',
            owner=self.user,
            workspace_project=self.workspace_project,
        )
        self.api_folder = ScenarioCaseFolder.objects.create(name='接口登录目录', project=self.api_project)
        self.scenario_case = ScenarioCase.objects.create(
            name='登录接口场景',
            project=self.api_project,
            folder=self.api_folder,
            created_by=self.user,
        )
        self.client.force_authenticate(self.user)

    def test_formal_case_can_link_one_case_of_each_type(self):
        ui_response = self.client.post(
            f'/api/testcases/{self.test_case.id}/automation-links/',
            {'type': 'ui_test_case', 'object_id': self.ui_case.id},
            format='json',
        )
        api_response = self.client.post(
            f'/api/testcases/{self.test_case.id}/automation-links/',
            {'type': 'api_scenario_case', 'object_id': self.scenario_case.id},
            format='json',
        )
        self.assertEqual(ui_response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(api_response.status_code, status.HTTP_201_CREATED)

        list_response = self.client.get(TC_LIST_URL)
        self.assertEqual(list_response.status_code, status.HTTP_200_OK)
        listed_case = list_response.data['results'][0]
        self.assertEqual(listed_case['id'], self.test_case.id)
        self.assertEqual(
            {link['type'] for link in listed_case['automation_links']},
            {'ui_test_case', 'api_scenario_case'},
        )
        self.assertEqual(
            {link['target_name'] for link in listed_case['automation_links']},
            {'UI登录流程', '登录接口场景'},
        )

    def test_duplicate_type_returns_conflict(self):
        url = f'/api/testcases/{self.test_case.id}/automation-links/'
        first = self.client.post(url, {'type': 'ui_test_case', 'object_id': self.ui_case.id}, format='json')
        second = self.client.post(url, {'type': 'ui_test_case', 'object_id': self.ui_case.id}, format='json')
        self.assertEqual(first.status_code, status.HTTP_201_CREATED)
        self.assertEqual(second.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(TestCaseAutomationLink.objects.filter(test_case=self.test_case).count(), 1)

    def test_options_are_limited_to_same_workspace_project(self):
        other_workspace = Project.objects.create(name='其他项目', owner=self.user)
        other_ui_project = UiProject.objects.create(
            name='其他UI项目',
            base_url='https://other.example.test',
            owner=self.user,
            workspace_project=other_workspace,
        )
        UiTestCase.objects.create(name='不可关联的用例', project=other_ui_project, created_by=self.user)

        response = self.client.get(
            f'/api/testcases/{self.test_case.id}/automation-options/',
            {'type': 'ui_test_case'},
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([item['id'] for item in response.data['results']], [self.ui_case.id])

    def test_options_include_folder_hierarchy_for_tree_selection(self):
        ui_response = self.client.get(
            f'/api/testcases/{self.test_case.id}/automation-options/',
            {'type': 'ui_test_case'},
        )
        api_response = self.client.get(
            f'/api/testcases/{self.test_case.id}/automation-options/',
            {'type': 'api_scenario_case'},
        )

        self.assertEqual(ui_response.data['results'][0]['folder_id'], self.ui_folder.id)
        self.assertEqual(ui_response.data['folders'][0]['id'], self.ui_folder.id)
        self.assertEqual(ui_response.data['folders'][0]['parent_id'], None)
        self.assertEqual(api_response.data['results'][0]['folder_id'], self.api_folder.id)
        self.assertEqual(api_response.data['folders'][0]['id'], self.api_folder.id)

    def test_link_rejects_target_from_another_workspace_project(self):
        other_workspace = Project.objects.create(name='不匹配的关联项目', owner=self.user)
        other_ui_project = UiProject.objects.create(
            name='不匹配UI项目',
            base_url='https://other-workspace.example.test',
            owner=self.user,
            workspace_project=other_workspace,
        )
        other_ui_case = UiTestCase.objects.create(
            name='跨项目UI用例',
            project=other_ui_project,
            created_by=self.user,
        )

        response = self.client.post(
            f'/api/testcases/{self.test_case.id}/automation-links/',
            {'type': 'ui_test_case', 'object_id': other_ui_case.id},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertFalse(TestCaseAutomationLink.objects.filter(test_case=self.test_case).exists())

    def test_deleting_automation_target_clears_its_link(self):
        link = TestCaseAutomationLink.objects.create(
            test_case=self.test_case,
            case_type='ui_test_case',
            object_id=self.ui_case.id,
            linked_by=self.user,
        )
        self.ui_case.delete()
        self.assertFalse(TestCaseAutomationLink.objects.filter(pk=link.pk).exists())

    def test_missing_target_remains_visible_for_unlinking(self):
        link = TestCaseAutomationLink.objects.create(
            test_case=self.test_case,
            case_type='ui_test_case',
            object_id=999999,
            linked_by=self.user,
        )
        response = self.client.get(TC_LIST_URL)
        listed_link = response.data['results'][0]['automation_links'][0]
        self.assertEqual(listed_link['id'], link.id)
        self.assertFalse(listed_link['target_exists'])
        self.assertIsNone(listed_link['detail_url'])

        unlink_response = self.client.delete(
            f'/api/testcases/{self.test_case.id}/automation-links/{link.id}/'
        )
        self.assertEqual(unlink_response.status_code, status.HTTP_204_NO_CONTENT)
