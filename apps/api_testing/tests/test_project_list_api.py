"""Project list visibility, payload and query-count tests."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from ..models import ApiProject

User = get_user_model()

LIST_URL = '/api/api-testing/projects/'


class ProjectListApiTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='project-viewer', password='password')
        self.other_user = User.objects.create_user(username='project-other', password='password')
        self.owned = self.add_project('自己负责的项目', self.user, members=[self.other_user])
        self.joined = self.add_project('参与的项目', self.other_user, members=[self.user])
        self.foreign = self.add_project('无关项目', self.other_user)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def add_project(self, name, owner, members=(), project_type='HTTP'):
        project = ApiProject.objects.create(
            name=name, project_type=project_type, status='IN_PROGRESS', owner=owner)
        project.members.add(*members)
        return project

    def add_projects(self, count):
        # 负责人和成员各不相同，才能暴露逐个项目查询负责人、成员的问题。
        for index in range(count):
            owner = User.objects.create(username=f'project-owner-{index}')
            members = [
                User.objects.create(username=f'project-member-{index}-{number}')
                for number in range(3)
            ]
            self.add_project(f'批量项目{index}', owner, members=[self.user, *members])

    def listed_ids(self, params=None):
        response = self.client.get(LIST_URL, params or {})
        self.assertEqual(response.status_code, 200)
        return [row['id'] for row in response.data['results']]

    def test_lists_owned_and_joined_projects_only(self):
        response = self.client.get(LIST_URL)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 2)
        self.assertEqual(
            {row['id'] for row in response.data['results']}, {self.owned.id, self.joined.id})

    def test_project_is_listed_once_for_an_owner_who_is_also_a_member(self):
        self.owned.members.add(self.user, *[
            User.objects.create(username=f'project-extra-{number}') for number in range(4)
        ])

        response = self.client.get(LIST_URL)

        self.assertEqual(response.data['count'], 2)
        self.assertEqual(
            sorted(row['id'] for row in response.data['results']),
            sorted([self.owned.id, self.joined.id]))

    def test_soft_deleted_projects_are_hidden(self):
        ApiProject.all_objects.filter(pk=self.joined.pk).update(is_deleted=True)

        self.assertEqual(self.listed_ids(), [self.owned.id])

    def test_project_type_filter_keeps_only_that_type(self):
        self.add_project('WebSocket项目', self.user, project_type='WEBSOCKET')

        self.assertEqual(
            set(self.listed_ids({'project_type': 'HTTP'})), {self.owned.id, self.joined.id})

    def test_newest_project_is_listed_first(self):
        ApiProject.objects.filter(pk=self.owned.pk).update(
            created_at=timezone.now() - timedelta(days=1))

        self.assertEqual(self.listed_ids(), [self.joined.id, self.owned.id])

    def test_rows_keep_owner_and_members(self):
        response = self.client.get(LIST_URL)

        rows = {row['id']: row for row in response.data['results']}
        self.assertEqual(dict(rows[self.owned.id]['owner']), {
            'id': self.user.id, 'username': 'project-viewer', 'email': '',
            'first_name': '', 'last_name': '',
        })
        self.assertEqual(
            [member['username'] for member in rows[self.owned.id]['members']], ['project-other'])
        self.assertEqual(rows[self.joined.id]['owner']['username'], 'project-other')
        self.assertEqual(
            [member['id'] for member in rows[self.joined.id]['members']], [self.user.id])

    def test_query_count_does_not_grow_with_projects_or_members(self):
        with CaptureQueriesContext(connection) as baseline:
            self.client.get(LIST_URL, {'project_type': 'HTTP'})
        self.add_projects(15)

        with CaptureQueriesContext(connection) as grown:
            response = self.client.get(LIST_URL, {'project_type': 'HTTP'})

        self.assertEqual(len(response.data['results']), 17)
        self.assertEqual(len(grown), len(baseline))

    def test_updating_members_returns_the_new_members(self):
        newcomer = User.objects.create(username='project-newcomer')

        response = self.client.patch(
            f'{LIST_URL}{self.owned.id}/', {'member_ids': [newcomer.id]}, format='json')

        self.assertEqual(response.status_code, 200)
        self.assertEqual([member['id'] for member in response.data['members']], [newcomer.id])

    def test_detail_of_unrelated_project_is_not_found(self):
        response = self.client.get(f'{LIST_URL}{self.foreign.id}/')

        self.assertEqual(response.status_code, 404)

    def test_requires_authentication(self):
        response = APIClient().get(LIST_URL)

        self.assertIn(response.status_code, (401, 403))
