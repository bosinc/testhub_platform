"""Database scenario step tests: validation, execution, records and debugging.

Driver access is patched at ``database_service._open``; source resolution stays
real so project permissions are exercised the same way as in production.
"""

from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from ..database_service import DatabaseStepError
from ..models import (
    ApiProject, DatabaseConnection, Environment, ScenarioCase, StepExecution,
)
from ..scenario_executor import FAILED, PASSED, SKIPPED, execute_scenario_tree
from ..scenario_definition import validate_definition
from ..step_registry import StepValidationError, get_step_type
from .test_database_service import FakeDriver, fake_open

User = get_user_model()


def database_node(*, config=None, sql='SELECT 1', step_id=None, parent=None, position=0):
    config = get_step_type('database').validate_config(
        config if config is not None else {'sql': sql})
    return {
        'id': step_id or str(uuid4()), 'parent': parent, 'position': position,
        'type': 'database', 'name': '统计订单', 'enabled': True, 'config': config,
        'source_type': None, 'source_id': None,
    }


def http_node(*, url='/orders', position=0, assertions=None, extractors=None, step_id=None):
    request = {'method': 'GET', 'url': url}
    if assertions:
        request['assertions'] = assertions
    if extractors:
        request['extractors'] = extractors
    return {
        'id': step_id or str(uuid4()), 'parent': None, 'position': position,
        'type': 'http', 'name': '请求', 'enabled': True,
        'config': {'request': request}, 'source_type': None, 'source_id': None,
    }


class DatabaseConfigTests(SimpleTestCase):
    def test_sql_is_required_but_may_be_empty(self):
        self.assertEqual(get_step_type('database').validate_config({'sql': ''}), {'sql': ''})
        with self.assertRaises(StepValidationError):
            get_step_type('database').validate_config({})
        with self.assertRaises(StepValidationError):
            get_step_type('database').validate_config({'sql': 1})

    def test_unknown_keys_are_rejected(self):
        with self.assertRaises(StepValidationError):
            get_step_type('database').validate_config({'sql': '', 'connection': 'x'})

    def test_extractors_keep_their_shape(self):
        extractors = [{'name': 'cnt', 'expression': '$[0].cnt', 'enabled': True}]
        config = get_step_type('database').validate_config(
            {'sql': 'SELECT 1', 'extractors': extractors})
        self.assertEqual(config['extractors'], extractors)
        with self.assertRaises(StepValidationError):
            get_step_type('database').validate_config(
                {'sql': '', 'extractors': [{'name': 'x', 'enabled': 'yes'}]})

    def test_sql_length_is_bounded(self):
        with self.assertRaises(StepValidationError):
            get_step_type('database').validate_config({'sql': 'x' * 20001})

    def test_a_draft_without_a_connection_is_saveable(self):
        node = database_node(sql='')
        ordered = validate_definition([node])
        self.assertIsNone(ordered[0]['source_type'])
        self.assertIsNone(ordered[0]['source_id'])

    def test_a_connection_source_is_accepted(self):
        node = {**database_node(), 'source_type': 'database_connection', 'source_id': '12'}
        ordered = validate_definition([node])
        self.assertEqual(ordered[0]['source_type'], 'database_connection')
        self.assertEqual(ordered[0]['source_id'], '12')


class DatabaseStepFixture(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='step-owner', password='test-secret')
        self.other = User.objects.create_user(username='step-other', password='test-secret')
        self.project = ApiProject.objects.create(
            name='接口项目', project_type='HTTP', status='IN_PROGRESS', owner=self.user)
        self.foreign_project = ApiProject.objects.create(
            name='他人项目', project_type='HTTP', status='IN_PROGRESS', owner=self.other)
        self.environment = Environment.objects.create(
            name='测试环境', scope='LOCAL', project=self.project,
            base_url='https://api.example.com', variables={'tenant': 'acme'},
            created_by=self.user)
        self.scenario = ScenarioCase.objects.create(
            project=self.project, name='下单场景', variables={'user_id': 7},
            created_by=self.user)
        self.connection = DatabaseConnection(
            scope='LOCAL', project=self.project, name='订单库', db_type='mysql',
            host='db.local', port=3306, username='tester', database='orders',
            created_by=self.user)
        self.connection.set_password('db-secret')
        self.connection.save()
        self.global_connection = DatabaseConnection(
            scope='GLOBAL', name='全局库', db_type='mysql', host='db.other', port=3306,
            username='reader', database='analytics', created_by=self.other)
        self.global_connection.set_password('global-secret')
        self.global_connection.save()
        self.foreign_connection = DatabaseConnection(
            scope='LOCAL', project=self.foreign_project, name='他人库', db_type='mysql',
            host='db.foreign', port=3306, created_by=self.other)
        self.foreign_connection.set_password('foreign-secret')
        self.foreign_connection.save()

    def save(self, nodes):
        from ..scenario_service import save_definition

        return save_definition(self.scenario, nodes, user=self.user)

    def run_tree(self, driver, *, nodes=None, **kwargs):
        if nodes is not None:
            self.save(nodes)
        with patch('apps.api_testing.database_service._open', fake_open(driver)):
            return execute_scenario_tree(
                self.scenario, self.environment, self.user, **kwargs)


class SaveValidationTests(DatabaseStepFixture):
    def test_project_connection_must_belong_to_the_scenario_project(self):
        from rest_framework.exceptions import ValidationError

        node = {**database_node(), 'source_type': 'database_connection',
                'source_id': str(self.foreign_connection.pk)}
        with self.assertRaises(ValidationError):
            self.save([node])

    def test_project_member_can_save_and_execute_global_connection(self):
        from ..scenario_service import save_definition

        self.project.members.add(self.other)
        node = {**database_node(), 'source_type': 'database_connection',
                'source_id': str(self.global_connection.pk)}
        saved = save_definition(self.scenario, [node], user=self.other)
        self.assertEqual(saved[0]['source_id'], str(self.global_connection.pk))

        opened = fake_open(FakeDriver(description=[('id',)], rows=[{'id': 1}]))
        with patch('apps.api_testing.database_service._open', opened):
            result = execute_scenario_tree(self.scenario, self.environment, self.other)
        self.assertTrue(result['success'], result['error'])
        self.assertEqual(len(opened.calls), 1)

    def test_global_connection_requires_access_to_the_scenario_project(self):
        from ..scenario_service import resolve_source

        self.assertIsNone(resolve_source(self.scenario, 'database_connection',
                                         self.global_connection.pk, user=self.other))

    def test_missing_connection_is_rejected_on_save(self):
        from rest_framework.exceptions import ValidationError

        node = {**database_node(), 'source_type': 'database_connection', 'source_id': '99999'}
        with self.assertRaises(ValidationError):
            self.save([node])


class DatabaseExecutionTests(DatabaseStepFixture):
    def test_project_member_can_execute_an_owner_configured_connection(self):
        self.project.members.add(self.other)
        self.save([{**database_node(), 'source_type': 'database_connection',
                    'source_id': str(self.connection.pk)}])
        driver = FakeDriver(description=[('id',)], rows=[{'id': 1}])
        with patch('apps.api_testing.database_service._open', fake_open(driver)):
            result = execute_scenario_tree(self.scenario, self.environment, self.other)
        self.assertTrue(result['success'], result['error'])

    def test_select_passes_and_records_rows(self):
        node = {**database_node(),
                'source_type': 'database_connection', 'source_id': str(self.connection.pk)}
        driver = FakeDriver(description=[('cnt',), ('revenue',)],
                            rows=[{'cnt': 3, 'revenue': 1234.5}])
        result = self.run_tree(driver, nodes=[node])
        self.assertTrue(result['success'], result['error'])

        step = StepExecution.objects.get(execution_id=result['execution_id'])
        self.assertEqual(step.type_snapshot, 'database')
        self.assertEqual(step.status, PASSED)
        self.assertEqual(step.request_data['sql'], 'SELECT 1')
        # The record uses the step's chosen name for the connection, never the
        # row's own name from another context, and never credentials.
        self.assertEqual(step.request_data['connection']['id'], str(self.connection.pk))
        self.assertEqual(step.request_data['connection']['db_type'], 'mysql')
        self.assertEqual(step.request_data['connection']['host'], 'db.local')
        self.assertEqual(step.response_data['rows'], [{'cnt': 3, 'revenue': 1234.5}])
        self.assertNotIn('db-secret', str(step.request_data))
        self.assertNotIn('tester', str(step.request_data))
        self.assertEqual(step.output['row_count'], 1)

    def test_database_steps_do_not_count_as_requests(self):
        node = {**database_node(), 'source_type': 'database_connection',
                'source_id': str(self.connection.pk)}
        driver = FakeDriver(description=[('cnt',)], rows=[{'cnt': 1}])
        result = self.run_tree(driver, nodes=[node])
        self.assertEqual(result['total_count'], 0)
        self.assertEqual(result['passed_count'], 0)
        self.assertTrue(result['success'])

    def test_step_without_a_connection_fails_at_run_time(self):
        result = self.run_tree(FakeDriver(), nodes=[database_node()])
        self.assertFalse(result['success'])
        step = StepExecution.objects.get(execution_id=result['execution_id'])
        self.assertIn('未选择数据库连接', step.error)

    def test_a_connection_that_disappears_after_saving_fails_the_step(self):
        node = {**database_node(), 'source_type': 'database_connection',
                'source_id': str(self.connection.pk)}
        self.save([node])
        # Deletion is blocked while a step references the row, so the stale id
        # can only arrive from data that already existed; either way the run
        # resolves the source again and reports it instead of running elsewhere.
        DatabaseConnection.objects.filter(pk=self.connection.pk).delete()
        result = self.run_tree(FakeDriver())
        self.assertFalse(result['success'])
        self.assertIn('不存在或无权限',
                      StepExecution.objects.get(execution_id=result['execution_id']).error)

    def test_variables_render_into_the_statement(self):
        node = {
            **database_node(sql="SELECT * FROM orders WHERE user_id = {{vars.user_id}} "
                                "AND tenant = '{{env.tenant}}'"),
            'source_type': 'database_connection', 'source_id': str(self.connection.pk),
        }
        driver = FakeDriver(description=[('id',)], rows=[{'id': 1}])
        self.run_tree(driver, nodes=[node])
        step = StepExecution.objects.get()
        self.assertEqual(
            step.request_data['sql'],
            "SELECT * FROM orders WHERE user_id = 7 AND tenant = 'acme'")

    def test_a_missing_variable_fails_before_the_driver_is_used(self):
        node = {**database_node(sql='SELECT {{vars.absent}}'),
                'source_type': 'database_connection', 'source_id': str(self.connection.pk)}
        driver = FakeDriver(description=[('id',)], rows=[{'id': 1}])
        opened = fake_open(driver)
        with patch('apps.api_testing.database_service._open', opened):
            self.save([node])
            result = execute_scenario_tree(self.scenario, self.environment, self.user)
        self.assertFalse(result['success'])
        self.assertEqual(opened.calls, [])
        self.assertIn('vars.absent',
                      StepExecution.objects.get(execution_id=result['execution_id']).error)

    def test_more_than_one_statement_is_rejected(self):
        node = {**database_node(sql='SELECT 1; DELETE FROM orders'),
                'source_type': 'database_connection', 'source_id': str(self.connection.pk)}
        result = self.run_tree(FakeDriver(), nodes=[node])
        self.assertFalse(result['success'])
        self.assertIn('一条语句',
                      StepExecution.objects.get(execution_id=result['execution_id']).error)

    def test_extraction_feeds_later_http_assertions(self):
        """The plan's core use case: a count from the database is asserted later."""
        db_step = {
            **database_node(sql='SELECT COUNT(*) AS cnt FROM orders'),
            'source_type': 'database_connection', 'source_id': str(self.connection.pk),
            'config': get_step_type('database').validate_config({
                'sql': 'SELECT COUNT(*) AS cnt FROM orders',
                'extractors': [{'name': 'order_count0', 'expression': '$[0].cnt'}],
            }),
        }
        api_step = http_node(position=1, assertions=[{
            'name': '订单数', 'type': 'json_path', 'json_path': '$.data.order_count',
            'operator': 'equals', 'expected': '{{vars.order_count0}}',
        }])

        class Response:
            status_code = 200
            headers = {'content-type': 'application/json'}
            text = '{"data": {"order_count": 3}}'

            def json(self):
                return {'data': {'order_count': 3}}

        driver = FakeDriver(description=[('cnt',)], rows=[{'cnt': 3}])
        transport_calls = []

        def transport(dto, *, base_url, variables=None, session=None, **kwargs):
            transport_calls.append(dto)
            return {
                'response': Response(), 'response_time': 10.0,
                'request': {'url': base_url + dto['url'], 'method': 'GET',
                            'headers': {}, 'params': {}, 'body': None},
            }

        self.save([db_step, api_step])
        with patch('apps.api_testing.database_service._open', fake_open(driver)), \
                patch('apps.api_testing.request_pipeline.execute_request', transport):
            result = execute_scenario_tree(self.scenario, self.environment, self.user)

        self.assertTrue(result['success'], result['error'])
        self.assertEqual(len(transport_calls), 1)

    def test_failed_extraction_fails_the_step(self):
        config = get_step_type('database').validate_config({
            'sql': 'SELECT 1', 'extractors': [{'name': 'cnt', 'expression': '$[0].missing'}],
        })
        node = {**database_node(config=config), 'source_type': 'database_connection',
                'source_id': str(self.connection.pk)}
        driver = FakeDriver(description=[('id',)], rows=[{'id': 1}])
        result = self.run_tree(driver, nodes=[node])
        self.assertFalse(result['success'])
        step = StepExecution.objects.get(execution_id=result['execution_id'])
        self.assertEqual(step.status, FAILED)
        self.assertIn('变量提取失败', step.error)
        self.assertEqual(step.extraction_results[0]['success'], False)

    def test_failed_extraction_does_not_publish_partial_values_when_continuing(self):
        first = database_node(config={
            'sql': 'SELECT 1',
            'extractors': [{'name': 'user_id', 'expression': '$[0].id'},
                           {'name': 'missing', 'expression': '$[0].missing'}],
        })
        second = database_node(position=1, sql='SELECT {{vars.user_id}}')
        source = {'source_type': 'database_connection', 'source_id': str(self.connection.pk)}
        self.scenario.execution_config = {'on_error': 'continue'}
        self.scenario.save(update_fields=['execution_config'])
        result = self.run_tree(FakeDriver(description=[('id',)], rows=[{'id': 1}]),
                               nodes=[{**first, **source}, {**second, **source}])
        steps = StepExecution.objects.filter(execution_id=result['execution_id']).order_by('id')
        failed, following = steps
        self.assertEqual(failed.status, FAILED)
        self.assertEqual(failed.extraction_results[0]['value'], 1)
        self.assertEqual(failed.output['extracted'], {})
        self.assertEqual(following.status, PASSED)
        self.assertEqual(following.request_data['sql'], 'SELECT 7')

    def test_step_output_is_referenced_by_step_number(self):
        db_step = {**database_node(), 'source_type': 'database_connection',
                   'source_id': str(self.connection.pk)}
        api_step = http_node(position=1, url='/orders/{{ steps.'
                                                + db_step['id'] + '.rows[0].id }}')
        driver = FakeDriver(description=[('id',)], rows=[{'id': 42}])
        transport = []

        class Response:
            status_code = 200
            headers = {'content-type': 'application/json'}
            text = '{}'

            def json(self):
                return {}

        def send(dto, *, base_url, variables=None, session=None, **kwargs):
            transport.append(dto)
            return {'response': Response(), 'response_time': 1.0,
                    'request': {'url': base_url + dto['url'], 'method': 'GET',
                                'headers': {}, 'params': {}, 'body': None}}

        self.save([db_step, api_step])
        with patch('apps.api_testing.database_service._open', fake_open(driver)), \
                patch('apps.api_testing.request_pipeline.execute_request', send):
            result = execute_scenario_tree(self.scenario, self.environment, self.user)

        self.assertTrue(result['success'], result['error'])
        self.assertEqual(transport[0]['url'], '/orders/42')

    def test_loop_failure_policy_applies_to_a_database_step(self):
        loop = {
            'id': str(uuid4()), 'parent': None, 'position': 0, 'type': 'for',
            'name': '循环', 'enabled': True,
            'config': {'count': 2, 'on_error': 'continue', 'max_iterations': 10},
            'source_type': None, 'source_id': None,
        }
        child = {**database_node(sql=''), 'parent': loop['id'],
                 'source_type': 'database_connection', 'source_id': str(self.connection.pk)}
        result = self.run_tree(FakeDriver(), nodes=[loop, child])
        # The loop body fails each round but the loop continues; the run fails.
        self.assertFalse(result['success'])
        failures = StepExecution.objects.filter(status=FAILED)
        self.assertEqual(failures.count(), 2)


class DebugTests(DatabaseStepFixture):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.url = f'/api/api-testing/scenario-cases/{self.scenario.pk}/debug-step/'

    def test_global_connection_debug_requires_superuser(self):
        payload = {'type': 'database', 'source_id': str(self.global_connection.pk),
                   'config': {'sql': 'SELECT 1'}}
        opened = fake_open(FakeDriver(description=[('id',)], rows=[{'id': 1}]))
        with patch('apps.api_testing.database_service._open', opened):
            response = self.client.post(self.url, payload, format='json')
            self.assertEqual(response.status_code, 403)
            self.assertEqual(opened.calls, [])

            self.user.is_superuser = True
            self.user.save(update_fields=['is_superuser'])
            response = self.client.post(self.url, payload, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['rows'], [{'id': 1}])

    def test_debug_runs_the_draft_and_returns_rows(self):
        driver = FakeDriver(description=[('id',)], rows=[{'id': 5}])
        with patch('apps.api_testing.database_service._open', fake_open(driver)):
            response = self.client.post(self.url, {
                'type': 'database',
                'source_id': str(self.connection.pk),
                'config': {'sql': 'SELECT id FROM orders WHERE user_id = {{vars.user_id}}',
                           'extractors': [{'name': 'first_id', 'expression': '$[0].id'}]},
                'environment_id': self.environment.pk,
            }, format='json')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['rows'], [{'id': 5}])
        self.assertEqual(response.data['sql'],
                         'SELECT id FROM orders WHERE user_id = 7')
        self.assertEqual(response.data['extracted_variables'], {'first_id': 5})
        self.assertEqual(response.data['connection']['name'], self.connection.name)

    def test_debug_reports_a_step_error_as_400(self):
        driver = FakeDriver()
        driver.execute = MagicMock(side_effect=DatabaseStepError('syntax error near FROM'))
        with patch('apps.api_testing.database_service._open', fake_open(driver)):
            response = self.client.post(self.url, {
                'type': 'database', 'source_id': str(self.connection.pk),
                'config': {'sql': 'SELEC 1'},
            }, format='json')

        self.assertEqual(response.status_code, 400)
        # The driver text is redacted; only the category reaches the caller.
        self.assertEqual(response.data['errors']['sql'][0], 'SQL 语法错误')

    def test_debug_cannot_use_another_projects_connection(self):
        response = self.client.post(self.url, {
            'type': 'database', 'source_id': str(self.foreign_connection.pk),
            'config': {'sql': 'SELECT 1'},
        }, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertIn('source_id', response.data['errors'])

    def test_debug_without_a_connection_is_rejected(self):
        response = self.client.post(self.url, {
            'type': 'database', 'config': {'sql': 'SELECT 1'},
        }, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertIn('sql', response.data['errors'])

    def test_http_debug_is_unchanged_without_the_type_field(self):
        response = self.client.post(self.url, {
            'request': {'method': 'GET', 'url': '/users'},
        }, format='json')
        # No environment configured for this scenario, so HTTP debugging reports it;
        # the point is that it does not take the database branch.
        self.assertNotIn('rows', response.data)
