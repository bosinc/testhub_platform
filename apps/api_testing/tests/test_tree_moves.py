"""通过页面使用的 API 验证混合排序、项目根目录归属和非法落点回滚。"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from ..models import ApiCollection, ApiProject, ApiRequest, ScenarioCase, ScenarioCaseFolder


class ApiTreeMoveTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user(username='tree-owner')
        self.member = get_user_model().objects.create_user(username='tree-member')
        self.project = ApiProject.objects.create(name='项目', owner=self.owner)
        self.project.members.add(self.member)
        self.other = ApiProject.objects.create(name='其他项目', owner=self.member)
        self.client = APIClient()
        self.client.force_authenticate(self.member)

    def move(self, tree, source, target, position):
        return self.client.post(f'/api/api-testing/projects/{self.project.pk}/{tree}-tree/move/',
                                {'source': source, 'target': target, 'position': position}, format='json')

    def test_request_mixed_order_and_shared_root_survive_reload(self):
        folder = ApiCollection.objects.create(project=self.project, name='目录')
        item = ApiRequest.objects.create(collection=folder, name='接口', created_by=self.owner)
        child = ApiCollection.objects.create(project=self.project, parent=folder, name='子目录')
        key = f'request:{item.pk}'

        moved = self.move('interface', key, f'folder:{child.pk}', 'before')
        self.assertEqual(moved.status_code, 200, moved.data)
        item.refresh_from_db()
        child.refresh_from_db()
        self.assertEqual((item.order, child.order), (0, 1))

        # 移到项目根目录：不挂目录，但仍归属当前项目并按项目树展示。
        moved = self.move('interface', key, None, 'inner')
        self.assertEqual(moved.status_code, 200, moved.data)
        item.refresh_from_db()
        child.refresh_from_db()
        self.assertEqual((item.collection_id, item.project_id, item.order, child.order),
                         (None, self.project.pk, 1, 0))
        url = '/api/api-testing/requests/'
        for user in (self.owner, self.member):
            self.client.force_authenticate(user)
            rows = self.client.get(url, {'project': self.project.pk, 'tree': 1}).data['results']
            self.assertEqual([row['id'] for row in rows], [item.pk])
            self.assertFalse(self.client.get(url, {'project': self.other.pk, 'tree': 1}).data['results'])
        # 根目录接口可再通过项目树挂回目录。
        self.assertEqual(self.move('interface', key, f'folder:{folder.pk}', 'inner').status_code, 200)
        item.refresh_from_db()
        self.assertEqual((item.collection_id, item.project_id), (folder.pk, self.project.pk))

    def test_new_project_root_request_is_not_private_or_visible_across_projects(self):
        url = '/api/api-testing/requests/'
        created = self.client.post(url, {'name': '根目录接口', 'url': '/path', 'project': self.project.pk}, format='json')
        self.assertEqual(created.status_code, 201, created.data)
        item = ApiRequest.objects.get(pk=created.data['id'])
        self.assertEqual((item.collection_id, item.project_id), (None, self.project.pk))
        self.client.force_authenticate(self.owner)
        self.assertEqual(self.client.get(f"{url}{created.data['id']}/").status_code, 200)
        denied = self.client.post(url, {'name': '根目录接口', 'url': '/path', 'project': self.other.pk}, format='json')
        self.assertEqual(denied.status_code, 403)

    def test_scenario_folder_sorts_after_case_and_rejects_cycles_and_foreign_targets(self):
        root = ScenarioCaseFolder.objects.create(project=self.project, name='根')
        child = ScenarioCaseFolder.objects.create(project=self.project, parent=root, name='子')
        case = ScenarioCase.objects.create(project=self.project, folder=root, name='用例', created_by=self.owner)
        foreign = ScenarioCaseFolder.objects.create(project=self.other, name='其他')
        source = f'folder:{child.pk}'
        result = self.move('scenario', source, f'scenarioCase:{case.pk}', 'after')
        self.assertEqual(result.status_code, 200, result.data)
        tree = self.client.get('/api/api-testing/scenario-cases/tree/', {'project': self.project.pk}).data
        self.assertEqual(next(row['order'] for row in tree['folders'] if row['id'] == child.pk), 1)
        self.assertEqual(tree['scenario_cases'][0]['order'], 0)
        for target, position, expected in [(source, 'after', 400), (f'folder:{foreign.pk}', 'inner', 404),
                                           (f'scenarioCase:{case.pk}', 'inner', 400)]:
            rejected = self.move('scenario', f'folder:{root.pk}', target, position)
            self.assertEqual(rejected.status_code, expected)
        child.refresh_from_db()
        root.refresh_from_db()
        self.assertEqual((child.parent_id, child.order, root.parent_id), (root.pk, 1, None))
