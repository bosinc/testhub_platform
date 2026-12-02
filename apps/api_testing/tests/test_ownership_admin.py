from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from ..models import ApiCollection, ApiProject, ApiRequest, Environment, ScenarioCase


class ProjectOwnershipAdminTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.staff = users.create_superuser(username='ownership-admin')
        cls.other = users.create_user(username='other-project-owner')
        project = ApiProject.objects.create(name='staff project', owner=cls.staff)
        foreign = ApiProject.objects.create(name='other project', owner=cls.other)
        cls.collection = ApiCollection.objects.create(name='staff collection', project=project)
        cls.foreign_collection = ApiCollection.objects.create(name='other collection', project=foreign)

    def setUp(self):
        self.client.force_login(self.staff)

    def _post_request(self, *, instance=None, collection=None, **fields):
        url = (reverse('admin:api_testing_apirequest_change', args=[instance.pk]) if instance
               else reverse('admin:api_testing_apirequest_add'))
        return self.client.post(url, {
            'name': 'edited request',
            'url': 'https://example.test/resource',
            'collection': collection.pk if collection else '',
            'request_type': 'HTTP',
            'method': 'GET',
            'headers': '[{"key": "Accept", "value": "application/json"}]',
            'params': '[{"key": "a", "value": "b"}]',
            'path_params': '[{"key": "id", "value": "1"}]',
            'settings': '{"timeout": 5}',
            'body': '{"type": "none"}',
            'auth': '{"type": "none"}',
            'assertions': '[{"type": "status_code", "expected": 200}]',
            'extractors': '[{"name": "value", "path": "$.value"}]',
            'script_language': 'python',
            'order': 0,
            **fields,
        })

    def test_rejects_request_move_if_either_project_is_inaccessible(self):
        for source, target in ((self.collection, self.foreign_collection),
                               (self.foreign_collection, self.collection)):
            with self.subTest(source=source.pk, target=target.pk):
                api_request = ApiRequest.objects.create(name='existing', url='/x',
                                                        collection=source, created_by=self.staff)
                response = self._post_request(instance=api_request, collection=target)
                self.assertEqual(response.status_code, 403)
                api_request.refresh_from_db()
                self.assertEqual(api_request.collection_id, source.pk)

    def test_rejects_editing_another_users_standalone_request(self):
        api_request = ApiRequest.objects.create(name='private request', url='/x', created_by=self.other)
        response = self._post_request(instance=api_request, collection=self.collection)
        self.assertEqual(response.status_code, 403)
        api_request.refresh_from_db()
        self.assertIsNone(api_request.collection_id)
        self.assertEqual(api_request.name, 'private request')

    def test_creates_and_updates_request_without_changing_creator(self):
        response = self._post_request(created_by=self.other.pk)
        self.assertEqual(response.status_code, 302)
        api_request = ApiRequest.objects.get(name='edited request')
        self.assertEqual(api_request.created_by_id, self.staff.pk)
        response = self._post_request(instance=api_request, collection=self.collection, created_by=self.other.pk)
        self.assertEqual(response.status_code, 302)
        api_request.refresh_from_db()
        self.assertEqual(api_request.collection_id, self.collection.pk)
        self.assertEqual(api_request.created_by_id, self.staff.pk)

    def test_rejects_moving_collection_under_its_descendant(self):
        child = ApiCollection.objects.create(name='child', project=self.collection.project, parent=self.collection)
        response = self.client.post(reverse('admin:api_testing_apicollection_change', args=[self.collection.pk]), {
            'name': self.collection.name, 'project': self.collection.project_id, 'parent': child.pk, 'order': 0,
        })
        self.assertEqual(response.status_code, 403)
        self.collection.refresh_from_db()
        self.assertIsNone(self.collection.parent_id)

    def test_rejects_other_projects_local_environment_on_scenario(self):
        scenario = ScenarioCase.objects.create(name='scenario', project=self.collection.project,
                                               created_by=self.staff)
        environment = Environment.objects.create(name='other environment', scope='LOCAL',
                                                 project=self.foreign_collection.project, created_by=self.other)
        response = self.client.post(reverse('admin:api_testing_scenariocase_change', args=[scenario.pk]), {
            'name': scenario.name, 'project': scenario.project_id, 'environment': environment.pk,
            'variables': '{"a": 1}', 'execution_config': '{"timeout": 5}', 'created_by': self.staff.pk,
        })
        self.assertEqual(response.status_code, 403)
        scenario.refresh_from_db()
        self.assertIsNone(scenario.environment_id)
