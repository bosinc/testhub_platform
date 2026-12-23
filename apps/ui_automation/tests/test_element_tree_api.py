from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework.test import APIClient

from apps.ui_automation.models import (
    Element, ElementGroup, LocatorStrategy, ScriptElementUsage,
    TestCase as UiTestCase, TestCaseStep, TestScript, UiProject,
)


class ElementTreeApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(username='element-tree-user')
        cls.other_user = get_user_model().objects.create_user(username='element-tree-other')
        cls.project = UiProject.objects.create(
            name='Element tree', base_url='https://example.test', owner=cls.user,
        )
        cls.strategy = LocatorStrategy.objects.create(name='role')
        cls.group = ElementGroup.objects.create(project=cls.project, name='Product')
        cls.element = Element.objects.create(
            project=cls.project, group=cls.group, name='Submit', page='Product',
            locator_strategy=cls.strategy, locator_value='button',
            locator_options={'name': 'Submit', 'exact': True}, order=2,
            usage_count=99,
            description='Submit the product form',
        )
        case = UiTestCase.objects.create(project=cls.project, created_by=cls.user, name='Create product')
        TestCaseStep.objects.bulk_create([
            TestCaseStep(test_case=case, element=cls.element, step_number=index, action_type='click')
            for index in (1, 2)
        ])
        script = TestScript.objects.create(project=cls.project, name='Recorded script', content='pass\n' * 1000)
        ScriptElementUsage.objects.create(
            script=script, element=cls.element, line_number=1, usage_type='CLICK',
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.url = reverse('element-tree')

    def nodes(self, tree):
        """以带类型的树 key 索引，验证分组和元素主键相同时也不丢节点。"""
        nodes = {}
        pending = list(reversed(tree))
        while pending:
            node = pending.pop()
            self.assertNotIn(node['key'], nodes)
            nodes[node['key']] = node
            pending.extend(reversed(node.get('children', [])))
        return nodes

    def assert_lightweight_queries(self, queries, *, includes_groups=False):
        """列表和树不得因为详情统计或嵌套关系增加关联查询。"""
        for query in queries:
            sql = query['sql'].lower()
            for table in ('ui_test_case_steps', 'ui_script_element_usages', 'ui_test_scripts',
                          'users_user'):
                self.assertNotIn(table, sql)
            if not includes_groups:
                self.assertNotIn('ui_element_groups', sql)
            else:
                self.assertNotIn('description', sql)
            self.assertNotIn('group by', sql)

    def test_tree_uses_two_queries_without_loading_scripts_or_project_details(self):
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(self.url, {'project': self.project.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(queries), 2)
        self.assertNotIn('ui_script_element_usages', queries[0]['sql'])
        self.assertNotIn('ui_test_scripts', queries[0]['sql'])
        self.assert_lightweight_queries(queries, includes_groups=True)
        self.assertEqual(response.data[0]['key'], f'group:{self.group.pk}')
        self.assertEqual(set(response.data[0]), {'key', 'id', 'name', 'type', 'parent_group', 'order', 'children'})
        self.assertEqual(response.data[0]['children'], [{
            'key': f'element:{self.element.pk}', 'id': self.element.pk, 'name': 'Submit', 'type': 'element', 'element_type': 'BUTTON',
            'order': 2, 'group_id': self.group.pk, 'page': 'Product', 'children': [],
        }])
        element_sql = queries[1]['sql'].lower()
        for name in ('locator_strategies', 'locator_value', 'locator_options'):
            self.assertNotIn(name, element_sql)

    def test_detail_always_returns_locator_fields(self):
        url = reverse('element-detail', args=[self.element.pk])
        detail = self.client.get(url).data
        self.assertEqual(detail['name'], 'Submit')
        self.assertEqual(detail['usage_count'], 2)
        self.assertEqual(detail['locator_strategy']['name'], 'role')
        self.assertEqual(detail['locator_strategy_id'], self.strategy.pk)
        self.assertEqual(detail['locator_value'], 'button')
        self.assertEqual(detail['locator_options'], {'name': 'Submit', 'exact': True})

        self.element.locator_value = 'link'
        self.element.save(update_fields=['locator_value', 'updated_at'])
        detail = self.client.get(url).data
        self.assertEqual(detail['locator_value'], 'link')

    def test_tree_is_not_paginated_and_query_count_does_not_grow(self):
        Element.objects.bulk_create([
            Element(project=self.project, name=f'Extra {index:03}',
                    locator_strategy=self.strategy, locator_value='button', page='Another page')
            for index in range(1001)
        ])
        ordered = [
            Element.objects.create(
                project=self.project, group=self.group, name=name, page='Product', order=1,
                locator_strategy=self.strategy, locator_value='button',
            )
            for name in ('Zulu', 'Alpha')
        ]
        with self.assertNumQueries(2):
            response = self.client.get(self.url, {'project': self.project.pk, 'page_size': 1, 'page': 999})
        self.assertEqual(response.status_code, 200)
        elements = [node for node in self.nodes(response.data).values() if node['type'] == 'element']
        self.assertEqual(len(elements), 1004)
        self.assertEqual(response.data[0]['key'], 'group:unassigned')
        self.assertEqual(response.data[0]['children'][0]['name'], 'Extra 000')
        self.assertNotIn('usage_count', elements[0])
        self.assertEqual([item['id'] for item in response.data[1]['children']], [
            ordered[0].pk, ordered[1].pk, self.element.pk,
        ])

    def test_tree_preserves_owner_member_and_soft_delete_permissions(self):
        self.client.force_authenticate(user=self.other_user)
        self.assertEqual(self.client.get(self.url, {'project': self.project.pk}).data, [])
        self.project.members.add(self.other_user)
        response = self.client.get(self.url, {'project': self.project.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data[0]['children'][0]['id'], self.element.pk)
        self.project.is_deleted = True
        self.project.save(update_fields=['is_deleted'])
        self.assertEqual(self.client.get(self.url, {'project': self.project.pk}).data, [])

    def test_tree_requires_project_and_authentication(self):
        self.assertEqual(self.client.get(self.url).status_code, 400)
        for project in ('invalid', '-1', '0', '1.5', '9' * 30):
            self.assertEqual(self.client.get(self.url, {'project': project}).status_code, 400)
        empty_project = UiProject.objects.create(name='Empty project', owner=self.user)
        self.assertEqual(self.client.get(self.url, {'project': empty_project.pk}).data, [])
        self.assertEqual(self.client.get(self.url, {'project': 999999}).data, [])
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get(self.url, {'project': self.project.pk}).status_code, 401)

    def test_tree_includes_nested_empty_groups_and_elements_with_stable_order(self):
        child = ElementGroup.objects.create(project=self.project, name='Child', parent_group=self.group)
        empty = ElementGroup.objects.create(project=self.project, name='Empty', parent_group=child)
        first = Element.objects.create(
            project=self.project, group=child, name='Same', page='Child',
            locator_strategy=self.strategy, locator_value='first', order=1,
        )
        second = Element.objects.create(
            project=self.project, group=child, name='Same', page='Child',
            locator_strategy=self.strategy, locator_value='second', order=1,
        )
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(self.url, {'project': self.project.pk})
        self.assertEqual(len(queries), 2)
        nodes = self.nodes(response.data)
        self.assertEqual([node['key'] for node in nodes[f'group:{self.group.pk}']['children']], [
            f'group:{child.pk}', f'element:{self.element.pk}',
        ])
        self.assertEqual([node['key'] for node in nodes[f'group:{child.pk}']['children']], [
            f'group:{empty.pk}', f'element:{first.pk}', f'element:{second.pk}',
        ])
        self.assertEqual(nodes[f'group:{empty.pk}']['children'], [])

    def test_tree_handles_cross_project_links_and_group_cycles_without_losing_nodes(self):
        private_project = UiProject.objects.create(name='Private', owner=self.other_user)
        private_group = ElementGroup.objects.create(project=private_project, name='Secret')
        Element.objects.create(
            project=private_project, group=private_group, name='Secret element',
            locator_strategy=self.strategy, locator_value='secret',
        )
        ElementGroup.objects.filter(pk=self.group.pk).update(parent_group=private_group)
        Element.objects.filter(pk=self.element.pk).update(group=private_group)
        response = self.client.get(self.url, {'project': self.project.pk})
        nodes = self.nodes(response.data)
        self.assertEqual(len(nodes), 3)
        self.assertTrue(nodes['group:unassigned']['synthetic'])
        self.assertIsNone(nodes[f'element:{self.element.pk}']['group_id'])
        self.assertIsNone(nodes[f'group:{self.group.pk}']['parent_group'])
        self.assertNotIn('Secret', str(response.data))

        child = ElementGroup.objects.create(project=self.project, name='Child', parent_group=self.group)
        ElementGroup.objects.filter(pk=self.group.pk).update(parent_group=child)
        cycle_tree = self.client.get(self.url, {'project': self.project.pk})
        self.assertEqual(cycle_tree.status_code, 200)
        self.assertEqual(len(self.nodes(cycle_tree.data)), 4)
        ElementGroup.objects.filter(pk=child.pk).update(parent_group=child)
        self.assertEqual(len(self.nodes(self.client.get(self.url, {'project': self.project.pk}).data)), 4)

    def test_tree_reflects_element_moves_updates_and_group_deletion(self):
        target = ElementGroup.objects.create(project=self.project, name='Target')
        updated = self.client.patch(reverse('element-detail', args=[self.element.pk]), {
            'group_id': target.pk, 'page': 'Target', 'name': 'Renamed',
            'locator_options': {'name': 'Renamed', 'exact': True},
        }, format='json')
        self.assertEqual(updated.status_code, 200)
        nodes = self.nodes(self.client.get(self.url, {'project': self.project.pk}).data)
        element = nodes[f'element:{self.element.pk}']
        self.assertEqual(nodes[f'group:{target.pk}']['children'], [element])
        self.assertEqual(element['name'], 'Renamed')
        detail = self.client.get(reverse('element-detail', args=[self.element.pk])).data
        self.assertEqual(detail['locator_options'], {'name': 'Renamed', 'exact': True})
        self.assertEqual(self.client.delete(reverse('elementgroup-detail', args=[target.pk])).status_code, 204)
        nodes = self.nodes(self.client.get(self.url, {'project': self.project.pk}).data)
        self.assertNotIn(f'group:{target.pk}', nodes)
        self.assertEqual(nodes['group:unassigned']['children'][0]['id'], self.element.pk)

    def test_list_defaults_to_flat_fields(self):
        url = reverse('element-list')
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(url, {'project': self.project.pk, 'page_size': 1000})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(queries), 3)
        self.assert_lightweight_queries(queries)
        item = response.data['results'][0]
        self.assertEqual(set(item), {
            'id', 'name', 'element_type', 'locator_strategy', 'locator_value',
            'locator_options', 'page', 'group_id', 'description', 'created_at', 'updated_at',
        })
        self.assertEqual(item['locator_strategy'], 'role')
        self.assertEqual(item['group_id'], self.group.pk)
        self.assertEqual(item['description'], self.element.description)

        # 扩大列表后查询数仍固定，避免 only 字段遗漏造成逐行延迟加载。
        Element.objects.bulk_create([
            Element(project=self.project, name=f'Extra {index:03}',
                    locator_strategy=self.strategy, locator_value='button')
            for index in range(30)
        ])
        with CaptureQueriesContext(connection) as many_queries:
            response = self.client.get(url, {'project': self.project.pk, 'page_size': 1000})
        self.assertEqual(response.data['count'], 31)
        self.assertEqual(len(many_queries), len(queries))
        self.assert_lightweight_queries(many_queries)

    def test_list_preserves_filters_pagination_order_and_permissions(self):
        url = reverse('element-list')
        extra = Element.objects.create(
            project=self.project, group=self.group, name='Submit', page='Product',
            locator_strategy=self.strategy, locator_value='other', order=2,
        )
        params = {'project': self.project.pk, 'page_name': 'Product', 'search': 'Submit',
                  'group': self.group.pk, 'locator_strategy': self.strategy.pk, 'page_size': 1}
        response = self.client.get(url, params)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 2)
        self.assertEqual(response.data['results'][0]['id'], self.element.pk)
        self.assertIsNotNone(response.data['next'])
        second = self.client.get(url, {**params, 'page': 2})
        self.assertEqual(second.data['results'][0]['id'], extra.pk)
        self.assertIsNone(second.data['next'])
        self.assertEqual(self.client.get(url, {**params, 'page_name': 'Missing'}).data['count'], 0)

        self.client.force_authenticate(user=self.other_user)
        self.assertEqual(self.client.get(url, params).data['results'], [])
        self.project.members.add(self.other_user)
        self.assertEqual(self.client.get(url, params).data['count'], 2)
        self.project.is_deleted = True
        self.project.save(update_fields=['is_deleted'])
        self.assertEqual(self.client.get(url).data['results'], [])
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get(url).status_code, 401)

    def test_list_returns_all_elements_in_group_with_pagination_disabled(self):
        url = reverse('element-list')
        # 超过普通列表的分页上限，同时保留同名页面用于验证只按分组 ID 取元素。
        elements = Element.objects.bulk_create([
            Element(
                project=self.project, group=self.group, name=f'Extra {index:04}', page='Product',
                locator_strategy=self.strategy, locator_value='button', order=index + 3,
            )
            for index in range(1001)
        ])
        other_group = ElementGroup.objects.create(project=self.project, name='Product')
        Element.objects.create(
            project=self.project, group=other_group, name='Other', page='Product',
            locator_strategy=self.strategy, locator_value='button',
        )
        params = {'project': self.project.pk, 'group': self.group.pk}
        paginated = self.client.get(url, params)
        self.assertEqual(paginated.data['count'], 1002)
        self.assertEqual(len(paginated.data['results']), 20)

        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(url, {**params, 'paginate': 'false'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([item['id'] for item in response.data],
                         [self.element.pk, *(element.pk for element in elements)])
        self.assertEqual(response.data[0]['locator_options'], {'name': 'Submit', 'exact': True})
        self.assertTrue(all('COUNT(' not in query['sql'].upper() for query in queries))

    def test_unpaginated_list_supports_legacy_page_name_and_preserves_permissions(self):
        url = reverse('element-list')
        legacy = Element.objects.create(
            project=self.project, name='Legacy element', page='Legacy page',
            locator_strategy=self.strategy, locator_value='button',
        )
        params = {'project': self.project.pk, 'page_name': 'Legacy page', 'paginate': 'false'}
        self.assertEqual(self.client.get(url, params).data[0]['id'], legacy.pk)
        for invalid in (
            {'page_name': 'Legacy page'},
            {'project': self.project.pk},
            {'project': self.project.pk, 'group': '9' * 30},
        ):
            with self.subTest(params=invalid):
                self.assertEqual(self.client.get(url, {**invalid, 'paginate': 'false'}).status_code, 400)

        self.client.force_authenticate(user=self.other_user)
        self.assertEqual(self.client.get(url, params).data, [])
        self.project.members.add(self.other_user)
        self.assertEqual(self.client.get(url, params).data[0]['id'], legacy.pk)
        self.project.is_deleted = True
        self.project.save(update_fields=['is_deleted'])
        self.assertEqual(self.client.get(url, params).status_code, 400)
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get(url, params).status_code, 401)

    def test_detail_keeps_full_fields_and_real_case_reference_count(self):
        response = self.client.get(reverse('element-detail', args=[self.element.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['usage_count'], 2)
        self.assertEqual(response.data['locator_strategy']['name'], 'role')
        self.assertEqual(response.data['project']['id'], self.project.pk)
        self.assertEqual(response.data['description'], self.element.description)
        self.assertEqual(len(response.data['usage_scripts']), 1)
        self.assertIn('backup_locators', response.data)
        self.assertIn('all_locators', response.data)

    def test_suggestions_still_compute_reference_count_on_demand(self):
        response = self.client.post(reverse('element-generate-suggestions', args=[self.element.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {'suggestions': ['建议验证按钮点击后的页面跳转或状态变化']})
        TestCaseStep.objects.filter(element=self.element).delete()
        response = self.client.post(reverse('element-generate-suggestions', args=[self.element.pk]))
        self.assertIn('此元素尚未被任何正式用例步骤引用，考虑是否需要删除', response.data['suggestions'])
