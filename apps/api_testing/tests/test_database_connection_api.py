"""Database connection API tests: visibility, the write rules, and delete guards.

The driver is never reached: ``test`` calls are patched at the connection
boundary, so these tests cover permissions and payload shaping only.
"""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase
from rest_framework.test import APIClient

from ..models import ApiProject, DatabaseConnection, Environment, ScenarioCase, ScenarioStep

User = get_user_model()

LIST_URL = '/api/api-testing/database-connections/'
TEST_URL = '/api/api-testing/database-connections/test/'


def connection_url(pk):
    return f'{LIST_URL}{pk}/'


class DatabaseConnectionFixture(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser(username='db-owner', password='password')
        self.member = User.objects.create_user(username='db-member', password='password')
        self.other = User.objects.create_user(username='db-other', password='password')
        self.project = ApiProject.objects.create(
            name='接口项目', project_type='HTTP', status='IN_PROGRESS', owner=self.user)
        self.project.members.add(self.member)
        self.foreign_project = ApiProject.objects.create(
            name='他人项目', project_type='HTTP', status='IN_PROGRESS', owner=self.other)

        self.global_connection = DatabaseConnection(
            scope='GLOBAL', name='全局库', db_type='mysql', host='db.local', port=3306,
            username='tester', database='orders', created_by=self.user)
        self.global_connection.set_password('global-secret')
        self.global_connection.save()
        self.local_connection = DatabaseConnection(
            scope='LOCAL', project=self.project, name='项目库', db_type='postgresql',
            host='pg.local', port=5432, username='tester', database='orders',
            created_by=self.user)
        self.local_connection.set_password('local-secret')
        self.local_connection.save()

        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def payload(self, **overrides):
        values = {
            'scope': 'LOCAL', 'project': self.project.id, 'name': '新连接',
            'db_type': 'mysql', 'host': 'db.new', 'port': 3306, 'username': 'u',
            'password': 'p', 'database': 'shop',
        }
        values.update(overrides)
        return values


class VisibilityTests(DatabaseConnectionFixture):
    def test_non_admin_can_read_but_cannot_manage_global_connections(self):
        self.client.force_authenticate(user=self.other)

        response = self.client.get(LIST_URL)

        self.assertEqual(response.status_code, 200)
        self.assertEqual([row['id'] for row in response.data['results']],
                         [self.global_connection.pk])
        url = connection_url(self.global_connection.id)
        detail = self.client.get(url)
        self.assertEqual(detail.status_code, 200)
        self.assertNotIn('password', detail.data)
        self.assertEqual(self.client.patch(url, {'name': 'x'}, format='json').status_code, 403)
        self.assertEqual(self.client.delete(url).status_code, 403)
        self.assertEqual(self.client.post(
            LIST_URL, self.payload(scope='GLOBAL', project=None), format='json').status_code, 403)

    def test_member_sees_global_and_project_rows(self):
        self.client.force_authenticate(user=self.member)

        response = self.client.get(LIST_URL, {'for_project': self.project.id})

        self.assertEqual({item['id'] for item in response.data['results']},
                         {self.global_connection.id, self.local_connection.id})

    def test_for_project_returns_global_plus_that_project(self):
        response = self.client.get(LIST_URL, {'for_project': self.project.id})

        self.assertEqual({item['id'] for item in response.data['results']},
                         {self.global_connection.id, self.local_connection.id})

    def test_for_project_never_includes_another_projects_rows(self):
        # A member of the foreign project sees its own row, but never this
        # project's row: the filter is per project, not "everything visible".
        self.foreign_project.members.add(self.user)

        response = self.client.get(LIST_URL, {'for_project': self.foreign_project.id})

        self.assertEqual(response.status_code, 200)
        self.assertEqual({item['id'] for item in response.data['results']},
                         {self.global_connection.id})

    def test_for_project_requires_access_to_that_project(self):
        # Answering "what may I use here" for a project the caller cannot see
        # would imply a permission they do not have.
        response = self.client.get(LIST_URL, {'for_project': self.foreign_project.id})

        self.assertEqual(response.status_code, 403)

    def test_other_project_row_is_not_readable_or_writable(self):
        self.client.force_authenticate(user=self.other)

        self.assertEqual(self.client.get(connection_url(self.local_connection.id)).status_code, 404)
        self.assertEqual(
            self.client.patch(connection_url(self.local_connection.id),
                              {'name': 'x'}, format='json').status_code, 404)
        self.assertEqual(self.client.delete(connection_url(self.local_connection.id)).status_code, 404)

    def test_requires_authentication(self):
        response = APIClient().get(LIST_URL)

        self.assertIn(response.status_code, (401, 403))


class WriteRuleTests(DatabaseConnectionFixture):
    def test_project_owner_can_configure_local_connection_without_superuser(self):
        self.client.force_authenticate(user=self.other)
        response = self.client.post(
            LIST_URL, self.payload(project=self.foreign_project.pk), format='json')
        self.assertEqual(response.status_code, 201, response.data)
        url = connection_url(response.data['id'])
        response = self.client.patch(url, {'name': '修改后的连接'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)

        with patch('apps.api_testing.database_views.test_connection',
                   return_value={'success': True}) as probe:
            response = self.client.post(TEST_URL, {
                'id': response.data['id'], 'project': self.foreign_project.pk,
                'db_type': 'mysql', 'host': 'db.new', 'username': 'u',
            }, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(probe.call_args.args[0].credential, 'p')
        self.assertEqual(self.client.delete(url).status_code, 204)

    def test_member_cannot_configure_local_connections(self):
        self.client.force_authenticate(user=self.member)
        url = connection_url(self.local_connection.pk)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.post(LIST_URL, self.payload(), format='json').status_code, 403)
        self.assertEqual(self.client.patch(url, {'name': 'x'}, format='json').status_code, 403)
        self.assertEqual(self.client.delete(url).status_code, 403)

    def test_response_never_contains_the_stored_secret(self):
        response = self.client.get(connection_url(self.global_connection.id))

        self.assertEqual(response.status_code, 200)
        self.assertNotIn('password', response.data)
        self.assertNotIn('global-secret', str(response.data))
        self.assertTrue(response.data['has_password'])

    def test_created_value_is_stored_encrypted(self):
        response = self.client.post(LIST_URL, self.payload(), format='json')

        self.assertEqual(response.status_code, 201, response.data)
        stored = DatabaseConnection.objects.get(pk=response.data['id'])
        self.assertFalse(stored.encrypted_password.startswith('p'))
        self.assertTrue(stored.encrypted_password.startswith('gAAAAA'))
        self.assertEqual(stored.decrypt_password(), 'p')

    def test_update_without_the_field_keeps_the_stored_secret(self):
        response = self.client.patch(
            connection_url(self.global_connection.id),
            {'name': '改个名字', 'password': None}, format='json')

        self.assertEqual(response.status_code, 200, response.data)
        self.global_connection.refresh_from_db()
        self.assertEqual(self.global_connection.decrypt_password(), 'global-secret')

    def test_changing_the_address_requires_the_secret_again(self):
        for field, value in (('host', 'other.local'), ('port', 3307),
                             ('username', 'other'), ('db_type', 'postgresql')):
            with self.subTest(field=field):
                response = self.client.patch(
                    connection_url(self.global_connection.id),
                    {field: value}, format='json')
                self.assertEqual(response.status_code, 400)
                self.assertIn('password', response.data['errors'])

        response = self.client.patch(
            connection_url(self.global_connection.id),
            {'host': 'other.local', 'password': 'again'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.global_connection.refresh_from_db()
        self.assertEqual(self.global_connection.host, 'other.local')
        self.assertEqual(self.global_connection.decrypt_password(), 'again')

    def test_empty_secret_replaces_the_stored_one(self):
        response = self.client.patch(
            connection_url(self.global_connection.id),
            {'password': ''}, format='json')

        self.assertEqual(response.status_code, 200, response.data)
        self.global_connection.refresh_from_db()
        self.assertFalse(self.global_connection.has_password)

    def test_scope_and_project_cannot_change(self):
        response = self.client.patch(
            connection_url(self.local_connection.id),
            {'scope': 'GLOBAL', 'project': None}, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertIn('errors', response.data)

    def test_name_is_unique_within_its_scope_only(self):
        response = self.client.post(
            LIST_URL, self.payload(name=self.local_connection.name), format='json')
        self.assertEqual(response.status_code, 400)

        # The same name is fine in another scope or another project.
        response = self.client.post(
            LIST_URL, self.payload(scope='GLOBAL', project=None,
                                   name=self.local_connection.name), format='json')
        self.assertEqual(response.status_code, 201, response.data)

    def test_project_ownership_is_required_for_creating_a_project_row(self):
        self.foreign_project.members.add(self.user)
        response = self.client.post(
            LIST_URL, self.payload(project=self.foreign_project.id,
                                   name='他人的库'), format='json')

        self.assertEqual(response.status_code, 403)

    def test_global_rows_have_no_project(self):
        response = self.client.post(
            LIST_URL, self.payload(scope='GLOBAL', project=None, name='全局新库'),
            format='json')

        self.assertEqual(response.status_code, 201, response.data)
        self.assertIsNone(response.data['project'])

    def test_database_enforces_global_name_uniqueness_without_serializer(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            DatabaseConnection.objects.create(
                scope='GLOBAL', name=self.global_connection.name, db_type='mysql',
                host='db.local', port=3306, created_by=self.user)

    def test_duplicate_discovered_during_save_returns_name_error(self):
        # Simulate a competing insert becoming visible after validation.
        with patch('apps.api_testing.database_views.DatabaseConnectionSerializer.validate_name',
                   return_value=self.global_connection.name):
            response = self.client.post(
                LIST_URL, self.payload(scope='GLOBAL', project=None,
                                       name=self.global_connection.name), format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('name', response.data['errors'])

    def test_port_defaults_to_the_engine_value(self):
        payload = self.payload()
        payload.pop('port')
        response = self.client.post(LIST_URL, payload, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['port'], 3306)

        payload = self.payload(name='另一个', db_type='postgresql')
        payload.pop('port')
        response = self.client.post(LIST_URL, payload, format='json')
        self.assertEqual(response.data['port'], 5432)


class DeleteGuardTests(DatabaseConnectionFixture):
    def make_step(self, connection, *, project=None):
        scenario = ScenarioCase.objects.create(
            project=project or self.project, name=f'场景-{connection.name}',
            created_by=self.user)
        return ScenarioStep.objects.create(
            scenario_case=scenario, reference_id=1, position=0, type='database',
            name='统计', config={'sql': 'SELECT 1'},
            source_type='database_connection', source_id=str(connection.pk))

    def test_a_referenced_connection_is_not_deleted(self):
        self.make_step(self.local_connection)

        response = self.client.delete(connection_url(self.local_connection.id))

        self.assertEqual(response.status_code, 400)
        self.assertIn('场景-项目库', str(response.data))
        self.assertTrue(DatabaseConnection.objects.filter(pk=self.local_connection.pk).exists())

    def test_references_from_invisible_projects_are_only_counted(self):
        # A global connection can be referenced from a project this user cannot see.
        hidden = ScenarioCase.objects.create(
            project=self.foreign_project, name='他人场景', created_by=self.other)
        ScenarioStep.objects.create(
            scenario_case=hidden, reference_id=1, position=0, type='database', name='统计',
            config={'sql': 'SELECT 1'}, source_type='database_connection',
            source_id=str(self.global_connection.pk))

        response = self.client.delete(connection_url(self.global_connection.id))

        self.assertEqual(response.status_code, 400)
        message = str(response.data)
        self.assertIn('不可见', message)
        self.assertNotIn('他人场景', message)

    def test_an_unreferenced_connection_is_deleted(self):
        response = self.client.delete(connection_url(self.local_connection.id))

        self.assertEqual(response.status_code, 204)
        self.assertFalse(DatabaseConnection.objects.filter(pk=self.local_connection.pk).exists())


class TestConnectionTests(DatabaseConnectionFixture):
    def test_regular_member_cannot_probe_global_connection(self):
        self.client.force_authenticate(user=self.member)
        draft = {'id': self.global_connection.id, 'db_type': 'mysql', 'host': 'db.local'}
        with patch('apps.api_testing.database_views.test_connection') as probe:
            self.assertEqual(self.client.post(TEST_URL, draft, format='json').status_code, 403)
            probe.assert_not_called()

    def test_project_owner_cannot_probe_global_connection_through_local_scope(self):
        self.client.force_authenticate(user=self.other)
        with patch('apps.api_testing.database_views.test_connection') as probe:
            response = self.client.post(TEST_URL, {
                'id': self.global_connection.pk, 'project': self.foreign_project.pk,
                'db_type': 'mysql', 'host': 'db.local', 'password': 'x',
            }, format='json')
        self.assertEqual(response.status_code, 400)
        probe.assert_not_called()

    def test_member_cannot_test_a_saved_or_draft_local_connection(self):
        self.client.force_authenticate(user=self.member)
        draft = {'project': self.project.pk, 'db_type': 'postgresql',
                 'host': self.local_connection.host}
        with patch('apps.api_testing.database_views.test_connection') as probe:
            for data in (draft, {**draft, 'id': self.local_connection.pk}):
                with self.subTest(data=data):
                    self.assertEqual(self.client.post(TEST_URL, data, format='json').status_code, 403)
        probe.assert_not_called()

    def test_success_and_failure_both_return_200(self):
        with patch('apps.api_testing.database_views.test_connection',
                   return_value={'success': True, 'server_version': '8.0.36',
                                 'elapsed_ms': 1.2}) as probe:
            response = self.client.post(
                TEST_URL, {'db_type': 'mysql', 'host': 'db.local', 'password': 'p'},
                format='json')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        self.assertEqual(probe.call_args.args[0].host, 'db.local')

        with patch('apps.api_testing.database_views.test_connection',
                   return_value={'success': False, 'message': 'Access denied'}):
            response = self.client.post(
                TEST_URL, {'db_type': 'mysql', 'host': 'db.local'}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data['success'])
        self.assertIn('Access denied', response.data['message'])

    def test_variables_require_an_environment(self):
        response = self.client.post(
            TEST_URL, {'db_type': 'mysql', 'host': '{{env.db_host}}', 'project': self.project.id},
            format='json')

        self.assertEqual(response.status_code, 400)
        self.assertIn('environment_id', response.data['errors'])

    def test_environment_renders_the_draft(self):
        environment = Environment.objects.create(
            name='测试环境', scope='GLOBAL', base_url='https://api.example.com',
            variables={'db_host': {'initialValue': 'db.env', 'currentValue': 'db.env'}},
            created_by=self.user)
        with patch('apps.api_testing.database_views.test_connection',
                   return_value={'success': True}) as probe:
            response = self.client.post(TEST_URL, {
                'db_type': 'mysql', 'host': '{{env.db_host}}',
                'project': self.project.id,
                'environment_id': environment.id,
            }, format='json')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(probe.call_args.args[0].host, 'db.env')

    def test_saved_secret_is_reused_only_for_the_same_target(self):
        saved = self.global_connection
        with patch('apps.api_testing.database_views.test_connection',
                   return_value={'success': True}) as probe:
            response = self.client.post(TEST_URL, {
                'id': saved.id, 'db_type': 'mysql', 'host': 'db.local', 'port': 3306,
                'username': 'tester',
            }, format='json')
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(probe.call_args.args[0].credential, 'global-secret')

            response = self.client.post(TEST_URL, {
                'id': saved.id, 'db_type': 'mysql', 'host': 'elsewhere.local',
            }, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('password', response.data['errors'])

    def test_invalid_port_is_a_request_error(self):
        response = self.client.post(
            TEST_URL, {'db_type': 'mysql', 'host': 'h', 'port': 70000}, format='json')

        self.assertEqual(response.status_code, 400)
