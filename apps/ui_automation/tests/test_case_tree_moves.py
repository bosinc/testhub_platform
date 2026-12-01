"""树移动的权限、事务、兼容入口和持久化顺序回归。"""

from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.urls import reverse
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from apps.ui_automation import case_tree
from apps.ui_automation.models import TestCase as UiCase, TestCaseFolder, TestCaseStep, UiProject


class CaseTreeMoveTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(username='tree-move-owner')
        cls.other = get_user_model().objects.create_user(username='tree-move-outsider')
        cls.project = UiProject.objects.create(name='Tree', owner=cls.user)
        cls.folder = TestCaseFolder.objects.create(project=cls.project, name='B folder')
        cls.case = UiCase.objects.create(project=cls.project, created_by=cls.user, name='A case')
        cls.empty = TestCaseFolder.objects.create(project=cls.project, name='A folder')
        cls.child = TestCaseFolder.objects.create(project=cls.project, parent=cls.folder, name='Child')
        cls.nested = UiCase.objects.create(project=cls.project, created_by=cls.user, folder=cls.child, name='Nested')
        TestCaseStep.objects.create(test_case=cls.nested, step_number=1, action_type='wait', input_value='1')

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.url = reverse('testcase-move-tree-node')

    def move(self, source_node, target_node=None, position='inner', **overrides):
        return self.client.post(self.url, {
            'project': self.project.pk, 'source': case_tree.node_key(source_node),
            'target': case_tree.node_key(target_node) if target_node else None, 'position': position, **overrides,
        }, format='json')

    def keys(self, parent=None):
        response = self.client.get(reverse('testcase-tree'), {'project': self.project.pk})
        self.assertEqual(response.status_code, 200)
        children = response.data
        if parent:
            pending = list(children)
            while pending:
                node = pending.pop()
                if node['key'] == case_tree.node_key(parent):
                    children = node['children']
                    break
                pending.extend(node.get('children', []))
            else:
                self.fail('Missing parent')
        return [node['key'] for node in children]

    def test_mixed_reorder_is_persisted_and_renaming_keeps_position(self):
        self.assertEqual(self.move(self.empty, self.case, 'before').status_code, 200)
        self.assertEqual(self.keys(), list(map(case_tree.node_key, [self.folder, self.empty, self.case])))
        self.assertEqual(self.move(self.case, self.folder, 'before').status_code, 200)
        self.client.patch(reverse('testcase-detail', args=[self.case.pk]), {'name': 'Z renamed'}, format='json')
        self.assertEqual(self.keys(), list(map(case_tree.node_key, [self.case, self.folder, self.empty])))

    def test_move_into_empty_folder_and_back_to_root(self):
        response = self.move(self.case, self.empty)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['parent'], self.empty.pk)
        self.assertEqual(self.keys(self.empty), [case_tree.node_key(self.case)])
        self.assertEqual(self.move(self.case).status_code, 200)
        self.assertEqual(self.keys()[-1], case_tree.node_key(self.case))
        self.case.refresh_from_db()
        self.assertIsNone(self.case.folder_id)

    def test_folder_move_keeps_entire_subtree_and_steps(self):
        self.assertEqual(self.move(self.folder, self.empty).status_code, 200)
        self.assertEqual(self.keys(self.empty), [case_tree.node_key(self.folder)])
        self.assertEqual(self.keys(self.child), [case_tree.node_key(self.nested)])
        self.nested.refresh_from_db()
        self.assertEqual(self.nested.folder_id, self.child.pk)
        self.assertEqual(self.nested.steps.get().input_value, '1')

    def test_cross_parent_insert_before_and_after(self):
        self.assertEqual(self.move(self.nested, self.case, 'before').status_code, 200)
        self.assertEqual(self.keys(), list(map(case_tree.node_key, [self.folder, self.nested, self.case, self.empty])))
        self.assertEqual(self.move(self.case, self.child, 'after').status_code, 200)
        self.assertEqual(self.keys(self.folder), list(map(case_tree.node_key, [self.child, self.case])))
        self.assertEqual(self.keys(self.child), [])

    def test_reject_cycles_self_and_case_as_container(self):
        for source, target, position in (
            (self.folder, self.folder, 'inner'), (self.folder, self.child, 'inner'),
            (self.folder, self.nested, 'before'), (self.folder, self.child, 'after'),
            (self.empty, self.case, 'inner'),
        ):
            with self.subTest(position=position, source=source.pk, target=target.pk):
                self.assertEqual(self.move(source, target, position).status_code, 400)
        self.folder.refresh_from_db()
        self.assertIsNone(self.folder.parent_id)

    def test_reject_duplicate_folder_names_including_root(self):
        duplicate = TestCaseFolder.objects.create(project=self.project, parent=self.empty, name=self.folder.name)
        self.assertEqual(self.move(duplicate).status_code, 400)
        self.assertEqual(self.move(self.folder, self.empty).status_code, 400)
        response = self.client.post(reverse('test-case-folder-list'), {
            'project': self.project.pk, 'name': self.folder.name, 'parent': None,
        }, format='json')
        self.assertEqual(response.status_code, 400)
        duplicate.refresh_from_db()
        self.assertEqual(duplicate.parent_id, self.empty.pk)

    def test_permissions_members_and_cross_project_nodes(self):
        private = UiProject.objects.create(name='Private', owner=self.other)
        foreign = TestCaseFolder.objects.create(project=private, name='Secret')
        self.assertEqual(self.move(self.case, foreign).status_code, 404)
        self.assertEqual(self.move(foreign, self.folder).status_code, 404)
        self.client.force_authenticate(self.other)
        self.assertEqual(self.move(self.case, self.empty).status_code, 404)
        self.project.members.add(self.other)
        self.assertEqual(self.move(self.case, self.empty).status_code, 200)
        self.project.is_deleted = True
        self.project.save(update_fields=['is_deleted'])
        self.assertEqual(self.move(self.case).status_code, 404)
        self.client.force_authenticate(None)
        self.assertEqual(self.move(self.case).status_code, 401)

    def test_invalid_keys_and_positions_are_rejected(self):
        for changes in ({'source': 'case:0'}, {'source': 'case:' + '9' * 30}, {'target': ''},
                        {'position': 'inside'}, {'position': 'before', 'target': None},
                        {'project': None}, {'project': '9' * 30}):
            with self.subTest(changes=changes):
                self.assertEqual(self.move(self.case, **changes).status_code, 400)
        self.assertEqual(self.move(self.case, source='case:999999').status_code, 404)

    def test_failed_write_rolls_back_parent_and_order(self):
        before = self.keys()
        with patch('apps.ui_automation.case_tree.write_order', side_effect=ValidationError('write failed')):
            self.assertEqual(self.move(self.case, self.empty).status_code, 400)
        self.case.refresh_from_db()
        self.assertIsNone(self.case.folder_id)
        self.assertEqual(self.keys(), before)

    def test_legacy_patch_move_and_new_copy_append_to_destination(self):
        response = self.client.patch(reverse('testcase-detail', args=[self.case.pk]), {
            'folder': self.folder.pk,
        }, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.keys(self.folder), list(map(case_tree.node_key, [self.child, self.case])))
        copy = self.client.post(reverse('testcase-copy-case', args=[self.case.pk]), {}, format='json')
        self.assertEqual(copy.status_code, 201)
        self.assertEqual(self.keys(self.folder)[-1], f"case:{copy.data['id']}")
        created = self.client.post(reverse('testcase-list'), {
            'project': self.project.pk, 'name': 'New', 'folder': self.folder.pk, 'steps': [],
        }, format='json')
        self.assertEqual(created.status_code, 201)
        self.assertEqual(self.keys(self.folder)[-1], f"case:{created.data['id']}")
        moved_folder = self.client.patch(reverse('test-case-folder-detail', args=[self.empty.pk]), {
            'parent': self.folder.pk,
        }, format='json')
        self.assertEqual(moved_folder.status_code, 200)
        self.assertEqual(self.keys(self.folder)[-1], case_tree.node_key(self.empty))

    def test_folder_delete_appends_descendant_cases_without_losing_content(self):
        self.assertEqual(self.client.delete(reverse('test-case-folder-detail', args=[self.folder.pk])).status_code, 204)
        self.assertEqual(self.keys(), list(map(case_tree.node_key, [self.case, self.empty, self.nested])))
        self.nested.refresh_from_db()
        self.assertIsNone(self.nested.folder_id)
        self.assertEqual(self.nested.steps.count(), 1)

    def test_folder_patch_can_rename_and_move_when_old_name_conflicts(self):
        TestCaseFolder.objects.create(project=self.project, parent=self.empty, name=self.folder.name)
        response = self.client.patch(reverse('test-case-folder-detail', args=[self.folder.pk]), {
            'name': 'Renamed', 'parent': self.empty.pk,
        }, format='json')
        self.assertEqual(response.status_code, 200)
        self.folder.refresh_from_db()
        self.assertEqual((self.folder.name, self.folder.parent_id), ('Renamed', self.empty.pk))

    def test_historical_order_initialization(self):
        migration = import_module('apps.ui_automation.migrations.0008_test_case_tree_order')
        migration.initialize_tree_order(apps, SimpleNamespace(connection=connection))
        self.assertEqual(self.keys(), list(map(case_tree.node_key, [self.empty, self.folder, self.case])))
        self.assertEqual(self.keys(self.child), [case_tree.node_key(self.nested)])


class CaseTreeConcurrencyTests(TransactionTestCase):
    @skipUnlessDBFeature('has_select_for_update')
    def test_opposite_moves_cannot_create_a_cycle(self):
        """需真实行锁数据库；两个并发相反移动只有一个能成功。"""
        user = get_user_model().objects.create_user(username='tree-concurrent')
        project = UiProject.objects.create(name='Concurrent', owner=user)
        first = TestCaseFolder.objects.create(project=project, name='First')
        second = TestCaseFolder.objects.create(project=project, name='Second')
        barrier = Barrier(2)

        def move(source, target):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                case_tree.move_node(project.pk, case_tree.node_key(source), case_tree.node_key(target), 'inner')
                return True
            except ValidationError:
                return False
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(move, first, second), executor.submit(move, second, first)]
            self.assertEqual(sorted(future.result(timeout=20) for future in futures), [False, True])
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertFalse(first.parent_id == second.pk and second.parent_id == first.pk)
