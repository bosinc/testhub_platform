"""页面及元素移动后的树、编辑字段和事务边界。"""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from apps.ui_automation.models import Element, ElementGroup, LocatorStrategy, OperationRecord, UiProject


class ElementTreeMoveTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = get_user_model().objects.create_user(username='element-tree-owner')
        cls.other = get_user_model().objects.create_user(username='element-tree-other')
        cls.project = UiProject.objects.create(name='UI', owner=cls.owner)
        cls.first = ElementGroup.objects.create(project=cls.project, name='First')
        cls.second = ElementGroup.objects.create(project=cls.project, name='Second')
        cls.child = ElementGroup.objects.create(project=cls.project, name='Child', parent_group=cls.first)
        cls.strategy = LocatorStrategy.objects.create(name='CSS')
        cls.button = Element.objects.create(
            project=cls.project, name='Button', group=cls.first, page='First', order=4,
            locator_strategy=cls.strategy, locator_value='#button', locator_options={'nth': 1},
        )
        cls.link = Element.objects.create(
            project=cls.project, name='Link', group=cls.child, page='Child', order=5,
            locator_strategy=cls.strategy, locator_value='#link',
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.owner)
        self.url = reverse('element-move-tree-node')

    @staticmethod
    def key(node):
        if isinstance(node, ElementGroup):
            return f'group:{node.pk}'
        if isinstance(node, Element):
            return f'element:{node.pk}'
        return node

    def move(self, source, target=None, position='inner', **kwargs):
        return self.client.post(self.url, {
            'project': self.project.pk, 'source': self.key(source), 'target': self.key(target),
            'position': position, **kwargs,
        }, format='json')

    def tree(self):
        return self.client.get(reverse('element-tree'), {'project': self.project.pk}).data

    def assert_order(self, nodes, *expected):
        self.assertEqual([node['key'] for node in nodes], [self.key(item) for item in expected])
        self.assertEqual([node['order'] for node in nodes], list(range(len(expected))))

    def test_mix_pages_and_elements_and_move_across_parents(self):
        result = self.move(self.button, self.child, 'before')
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.data['sort_order'], 0)
        self.assertEqual(result.data['tree'], self.tree())
        self.assert_order(self.tree()[0]['children'], self.button, self.child)
        self.assertEqual(self.move(self.link, self.button, 'after').status_code, 200)
        children = self.tree()[0]['children']
        self.assert_order(children, self.button, self.link, self.child)
        self.assertEqual(children[-1]['children'], [])
        self.link.refresh_from_db()
        self.assertEqual((self.link.group_id, self.link.page), (self.first.pk, self.first.name))
        self.assertEqual(self.move(self.child, self.button, 'before').status_code, 200)
        self.assert_order(self.tree()[0]['children'], self.child, self.button, self.link)
        edits = OperationRecord.objects.filter(user=self.owner, resource_type='element', operation_type='edit')
        self.assertCountEqual(edits.values_list('resource_id', flat=True), [self.button.pk, self.link.pk])

    def test_page_subtree_moves_to_empty_page_and_back_to_root(self):
        result = self.move(self.first, self.second)
        self.assertEqual(result.data['parent'], self.second.pk)
        self.assert_order(self.tree()[0]['children'], self.first)
        self.assertEqual(self.move(self.first).status_code, 200)
        self.assert_order(self.tree(), self.second, self.first)
        self.assertEqual(self.move(self.first, self.second, 'before').status_code, 200)
        tree = self.tree()
        self.assert_order(tree, self.first, self.second)
        self.assertEqual(tree[0]['children'][0]['children'][0]['key'], self.key(self.link))
        self.button.refresh_from_db()
        self.assertEqual((self.button.group_id, self.button.page, self.button.order), (self.first.pk, 'First', 4))

    def test_unassigned_is_pinned_separate_from_roots_and_disappears_when_empty(self):
        result = self.move(self.button)
        self.assertIsNone(result.data['parent'])
        self.assertEqual(result.data['tree'][0]['key'], 'group:unassigned')
        self.button.refresh_from_db()
        self.assertEqual((self.button.group_id, self.button.page), (None, ''))
        self.assertEqual(self.button.locator_options, {'nth': 1})
        self.assertEqual(self.move(self.link, 'group:unassigned').status_code, 200)
        Element.objects.filter(pk=self.button.pk).update(page='Archived')
        self.assertEqual(self.move(self.link, self.button, 'before').status_code, 200)
        self.assert_order(self.tree()[0]['children'], self.link, self.button)
        self.assertEqual(self.move(self.button, self.link, 'before').status_code, 200)
        self.assert_order(self.tree()[0]['children'], self.button, self.link)
        self.button.refresh_from_db()
        self.assertEqual(self.button.page, 'Archived')
        self.assertEqual(self.move(self.button, self.second).status_code, 200)
        self.assertEqual(self.move(self.link, self.second).status_code, 200)
        tree = self.tree()
        self.assertEqual(len(tree), 2)
        self.assert_order(tree[1]['children'], self.button, self.link)
        self.assertEqual([node['order'] for node in tree], [0, 0])

    def test_reject_cycles_invalid_containers_and_synthetic_source(self):
        self.move(self.button)
        before = self.tree()
        for source, target, position in (
            (self.first, self.first, 'before'), (self.first, self.child, 'inner'),
            (self.first, self.link, 'after'), (self.link, self.button, 'inner'),
            (self.first, 'group:unassigned', 'inner'), ('group:unassigned', self.first, 'inner'),
            (self.first, self.button, 'after'), (self.button, self.first, 'before'),
            (self.link, 'group:unassigned', 'before'), (self.link, None, 'before'),
            (self.link, self.first, 'bad'), ('element:0', self.first, 'inner'),
            (self.link, 'group:' + '9' * 30, 'inner'),
        ):
            with self.subTest(source=source, target=target, position=position):
                self.assertEqual(self.move(source, target, position).status_code, 400)
        self.assertEqual(self.tree(), before)

    def test_project_scope_and_membership(self):
        private = UiProject.objects.create(name='Other', owner=self.other)
        foreign = ElementGroup.objects.create(project=private, name='Other')
        self.assertEqual(self.move(self.button, foreign).status_code, 404)
        self.assertEqual(self.move(foreign, self.first).status_code, 404)
        self.assertEqual(self.move(self.button, project='invalid').status_code, 400)
        self.client.force_authenticate(self.other)
        self.assertEqual(self.move(self.button, self.second).status_code, 404)
        self.project.members.add(self.other)
        self.assertEqual(self.move(self.button, self.second).status_code, 200)
        self.project.is_deleted = True
        self.project.save(update_fields=['is_deleted'])
        self.assertEqual(self.move(self.button, self.first).status_code, 404)
        self.client.force_authenticate(None)
        self.assertEqual(self.move(self.button).status_code, 401)

    def test_duplicate_page_rejected_but_elements_can_move_between_namesakes(self):
        namesake = ElementGroup.objects.create(project=self.project, parent_group=self.second, name=self.child.name)
        before = self.tree()
        self.assertEqual(self.move(self.child, self.second).status_code, 400)
        self.assertEqual(self.tree(), before)
        self.assertEqual(self.move(self.link, namesake).status_code, 200)
        self.link.refresh_from_db()
        self.assertEqual((self.link.group_id, self.link.page), (namesake.pk, namesake.name))

    def test_failed_reorder_rolls_back_parent_and_page(self):
        before = self.tree()
        with patch('apps.ui_automation.element_tree._write_order', side_effect=ValidationError('failed')):
            self.assertEqual(self.move(self.button, self.second).status_code, 400)
        self.assertEqual(self.tree(), before)
