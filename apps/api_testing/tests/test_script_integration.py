"""API and project permission tests with trusted fixtures and local HTTP."""

import base64
import json
from pathlib import Path
import tempfile
import time
from unittest.mock import patch
from types import SimpleNamespace
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.test import APIClient

from ..models import ApiProject, ApiCollection, ApiRequest, Environment, ScenarioCase, RequestHistory
from ..request_spec import request_from_model
from ..request_pipeline import run_request_pipeline
from ..scenario_service import save_definition
from ..scenario_executor import execute_scenario_tree
from .test_script_prototype import HTTPTests


class ScriptRuntimeReuseTests(SimpleTestCase):
    def test_isolated_root_switches_the_runner_without_a_debug_flag(self):
        from ..scripting import _cached_python_runtime, _python_runtime

        _cached_python_runtime.cache_clear()
        self.addCleanup(_cached_python_runtime.cache_clear)
        runtime = SimpleNamespace(check_available=lambda: None)
        with tempfile.TemporaryDirectory() as directory, override_settings(BASE_DIR=Path(directory)), \
                patch('apps.api_testing.scripting.os.geteuid', return_value=501, create=True), \
                patch('apps.api_testing.scripts.runtime.ScriptProcessRuntime', return_value=runtime) as initialize:
            # Without an isolated root the current interpreter runs the script;
            # DEBUG must not change which runner is selected.
            for debug in (True, False):
                with override_settings(DEBUG=debug, SCRIPT_ISOLATED_ROOT=''):
                    self.assertIs(_python_runtime(), runtime)
                    self.assertEqual(initialize.call_args.args, (Path(directory) / 'scripts',))
                    self.assertIsNone(initialize.call_args.kwargs['isolated_root'])
            self.assertEqual(initialize.call_count, 1)
            # Configuring an isolated root switches to the container runtime and
            # must not reuse the already-cached local worker.
            with override_settings(SCRIPT_ISOLATED_ROOT='/opt/testhub-script-root'):
                self.assertIs(_python_runtime(), runtime)
                self.assertEqual(initialize.call_args.kwargs['isolated_root'], '/opt/testhub-script-root')
                self.assertEqual(initialize.call_count, 2)

    def test_runtime_is_reused_after_successful_initialization(self):
        from ..scripting import _python_runtime

        runtime = SimpleNamespace(check_available=lambda: None)
        with tempfile.TemporaryDirectory() as directory, override_settings(BASE_DIR=Path(directory)), \
                patch('apps.api_testing.scripts.runtime.ScriptProcessRuntime',
                      side_effect=[FileNotFoundError, runtime]) as initialize:
            # A failed startup must be retried when the isolated runtime becomes available.
            with self.assertRaises(FileNotFoundError):
                _python_runtime()
            self.assertIs(_python_runtime(), runtime)
            self.assertIs(_python_runtime(), runtime)
            self.assertEqual(initialize.call_count, 2)


class ScriptIntegrationTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        HTTPTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        HTTPTests.tearDownClass()
        super().tearDownClass()

    def setUp(self):
        self.user = get_user_model().objects.create_user(username='python-author')
        self.other = get_user_model().objects.create_user(username='python-other')
        self.project = ApiProject.objects.create(name='Python', owner=self.user, project_type='HTTP')
        self.collection = ApiCollection.objects.create(name='APIs', project=self.project)
        self.request = ApiRequest.objects.create(name='Echo', url='/echo', method='POST',
            collection=self.collection, created_by=self.user, script_language='python',
            body={'type': 'raw', 'data': '{{vars.payload}}'},
            scripts={
                'pre_request': "ctx.variables.set('payload', '中文🙂')\nctx.request.headers.upsert('X-Stage', 'pre')",
                'post_request': "assert ctx.response.status_code == 200\n"
                                "assert ctx.response.json()['body_hex'] == '中文🙂'.encode().hex()\n"
                                "assert ctx.response.json()['headers']['X-Stage'] == 'pre'",
            })
        self.environment = Environment.objects.create(name='Local', project=self.project, scope='LOCAL',
            base_url=HTTPTests.base, created_by=self.user)
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        # API fixtures run on macOS too. The Linux deployment probe covers the sandbox.
        from ..scripting import SCRIPT_LANGUAGES, ScriptLanguage
        from ..scripts.runtime import ScriptProcessRuntime
        python = SCRIPT_LANGUAGES['python']
        runtime = ScriptProcessRuntime(self.temporary.name, concurrency=2)
        adapters = patch.dict(SCRIPT_LANGUAGES, {'python': ScriptLanguage(python.label, python.validate, lambda: runtime)})
        adapters.start()
        self.addCleanup(adapters.stop)
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    @override_settings(DEBUG=True)
    def test_page_debug_scheduled_and_scenario_use_same_pipeline(self):
        from ..scripting import SCRIPT_LANGUAGES, ScriptLanguage, _python_runtime
        from ..utils import execute_api_request

        # Exercise the normal factory on local debug entry points without a fixture runtime.
        python = SCRIPT_LANGUAGES['python']
        adapter = ScriptLanguage(python.label, python.validate, _python_runtime)
        settings_override = override_settings(BASE_DIR=Path(self.temporary.name))
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        adapters = patch.dict(SCRIPT_LANGUAGES, {'python': adapter})
        adapters.start()
        self.addCleanup(adapters.stop)
        response = self.client.post(f'/api/api-testing/requests/{self.request.pk}/execute/',
                                    {'environment_id': self.environment.pk}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['execution_details']['status'], 'PASSED', response.data)
        self.assertEqual([stage['stage'] for stage in response.data['execution_details']['stages']],
                         ['pre_request', 'post_request'])
        scheduled = execute_api_request(self.request, self.environment, self.user)
        self.assertTrue(scheduled['success'], scheduled)
        scenario = ScenarioCase.objects.create(name='script request', project=self.project, created_by=self.user)
        node = {'id': str(uuid4()), 'type': 'http', 'parent': None, 'position': 0, 'name': 'Echo', 'enabled': True,
                'source_type': None, 'source_id': None, 'config': {'request': request_from_model(self.request)}}
        save_definition(scenario, [node], user=self.user)
        result = execute_scenario_tree(scenario, self.environment, self.user)
        self.assertTrue(result['success'], result)
        debug = self.client.post(f'/api/api-testing/scenario-cases/{scenario.pk}/debug-step/',
            {'request': request_from_model(self.request), 'environment_id': self.environment.pk}, format='json')
        self.assertEqual(debug.status_code, 200, debug.data)
        self.assertEqual(debug.data['execution_details']['status'], 'PASSED')

    def test_removed_script_stage_is_rejected_in_request_dto(self):
        path = f'/api/api-testing/requests/{self.request.pk}/'
        response = self.client.get(path)
        self.assertEqual(set(response.data['scripts']), {'pre_request', 'post_request'})
        self.assertNotIn('pre_request_script', response.data)
        self.assertNotIn('post_request_script', response.data)

        response = self.client.patch(path, {'scripts': {'pre_send': 'pass'}}, format='json')
        self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(response.data['code'], ['INVALID_SCRIPT_VALUE'])

    def test_assertion_before_send_and_timeout_preserve_failure_history(self):
        for code, expected in (("assert False, 'stop'", 'FAILED'), ('while True: pass', 'ERROR')):
            with self.subTest(code=code):
                response = self.client.post(f'/api/api-testing/requests/{self.request.pk}/execute/',
                    {'environment_id': self.environment.pk, 'scripts': {'pre_request': code}}, format='json')
                details = response.data['execution_details']
                self.assertEqual(details['status'], expected)
                if expected == 'ERROR':
                    self.assertEqual(details['error']['code'], 'SCRIPT_TIMEOUT')
                self.assertFalse(details['request_attempted'])
                self.assertIsNone(response.data['status_code'])
        self.assertEqual(RequestHistory.objects.count(), 2)

    def test_script_only_scenario_and_debug_without_base_url(self):
        self.environment.base_url = ''
        self.environment.save()
        scenario = ScenarioCase.objects.create(name='pure', project=self.project, created_by=self.user)
        config = {'language': 'python', 'code': "ctx.variables.set('count', len(ctx.inputs['items']))", 'inputs': {'items': [1, 2]}}
        save_definition(scenario, [{'id': str(uuid4()), 'type': 'script', 'parent': None, 'position': 0,
            'name': 'count', 'enabled': True, 'config': config, 'source_type': None, 'source_id': None}], user=self.user)
        result = execute_scenario_tree(scenario, self.environment, self.user)
        self.assertTrue(result['success'], result)
        self.assertEqual(result['total_count'], 0)
        self.assertEqual(result['results'][0]['output']['output']['variables']['count'], 2)

    def test_script_debug_reports_unavailable_inputs_and_rejects_reserved_names(self):
        self.environment.extra_base_urls = [{'name': 'backup_url', 'url': HTTPTests.base}]
        self.environment.save(update_fields=['extra_base_urls'])
        scenario = ScenarioCase.objects.create(name='debug scope', project=self.project, created_by=self.user)
        path = f'/api/api-testing/scenario-cases/{scenario.pk}/debug-step/'
        for config, expected in (
            ({'code': 'pass', 'inputs': {'item': '{{steps.1.response.body}}'}}, 'INVALID_SCRIPT_VALUE'),
            ({'code': "ctx.variables.set('backup_url', 'other')"}, 'SCRIPT_RUNTIME_ERROR'),
        ):
            with self.subTest(config=config):
                response = self.client.post(path, {'type': 'script', 'environment_id': self.environment.pk,
                    'config': {'language': 'python', **config}}, format='json')
                self.assertEqual(response.status_code, 400, response.data)
                self.assertEqual(response.data['execution_details']['error']['code'], expected)

    def test_script_debug_returns_validation_errors_without_starting_runtime(self):
        scenario = ScenarioCase.objects.create(name='invalid script', project=self.project, created_by=self.user)
        path = f'/api/api-testing/scenario-cases/{scenario.pk}/debug-step/'
        cases = (
            ({'language': 'python', 'code': 'if :'}, 'scripts', 'SCRIPT_SYNTAX_ERROR'),
            ({'language': 'python', 'code': '#' + 'a' * (64 * 1024)}, 'scripts', 'SCRIPT_CONTEXT_TOO_LARGE'),
            ({'language': 'python', 'code': 'pass', 'inputs': []}, 'config', None),
            ({'language': 'python'}, 'config', None),
        )
        with patch('apps.api_testing.scripting.run_script_step') as run:
            for config, field, code in cases:
                with self.subTest(config=str(config)[:80]):
                    response = self.client.post(path, {'type': 'script', 'environment_id': self.environment.pk,
                        'config': config}, format='json')
                    self.assertEqual(response.status_code, 400, response.data)
                    self.assertIn(field, response.data['errors'])
                    if code:
                        self.assertEqual(response.data['code'], code)
                    if code == 'SCRIPT_SYNTAX_ERROR':
                        self.assertIn('行 1', response.data['errors']['scripts'][0])
            run.assert_not_called()

    def test_variable_helper_expressions_work_in_script_debug_and_http_hooks(self):
        import hashlib

        scenario = ScenarioCase.objects.create(name='helper script', project=self.project, created_by=self.user)
        source = ('value = ${random_int(123, 123, 1)}\n'
                  'assert value == 123\n'
                  'assert "number=${random_int(123, 123, 1)}" == "number=123"\n'
                  'assert len("${random_uuid(4, 1)}") == 36\n'
                  'assert ${timestamp()} > 0\n'
                  'assert ${timestamp_sec()} > 0\n'
                  'assert "${date(%Y)}".isdigit()\n'
                  'assert "${time(%H)}".isdigit()\n'
                  'assert "${datetime(%Y)}".isdigit()\n'
                  'assert "${date_offset(1, 0, 0, %Y)}".isdigit()\n'
                  'ctx.variables.set("helper_value", value)')
        response = self.client.post(f'/api/api-testing/scenario-cases/{scenario.pk}/debug-step/', {
            'type': 'script', 'environment_id': self.environment.pk,
            'config': {'language': 'python', 'code': source},
        }, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['execution_details']['status'], 'PASSED', response.data)
        self.assertEqual(response.data['output']['variables']['helper_value'], 123)
        self.assertEqual(response.data['execution_details']['source_hash'], hashlib.sha256(source.encode()).hexdigest())

        # 保存模板时不生成随机值，也不调用数据工厂。
        with patch('apps.core.variable_resolver.VariableResolver.resolve') as resolve:
            save_definition(scenario, [{'id': str(uuid4()), 'type': 'script', 'parent': None, 'position': 0,
                'name': 'helper', 'enabled': True, 'config': {'language': 'python', 'code': source},
                'source_type': None, 'source_id': None}], user=self.user)
            resolve.assert_not_called()
        self.assertEqual(scenario.steps.get().config['code'], source)
        execution = execute_scenario_tree(scenario, self.environment, self.user)
        self.assertTrue(execution['success'], execution)

        response = self.client.post(f'/api/api-testing/requests/{self.request.pk}/execute/', {
            'environment_id': self.environment.pk, 'body': {'type': 'none'},
            'scripts': {'pre_request': source, 'post_request': 'assert ctx.variables.get("helper_value") == ${random_int(123, 123, 1)}'},
        }, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['execution_details']['status'], 'PASSED', response.data)

    def test_script_step_record_keeps_the_executed_source(self):
        from ..models import StepExecution

        scenario = ScenarioCase.objects.create(name='script record', project=self.project, created_by=self.user)
        source = 'count = ${random_int(123, 123, 1)}\nctx.variables.set("count", count)'
        config = {'language': 'python', 'code': source, 'inputs': {'items': [1, 2]}}
        save_definition(scenario, [{'id': str(uuid4()), 'type': 'script', 'parent': None, 'position': 0,
            'name': '记录', 'enabled': True, 'config': config,
            'source_type': None, 'source_id': None}], user=self.user)
        execution = execute_scenario_tree(scenario, self.environment, self.user)
        self.assertTrue(execution['success'], execution)

        step = StepExecution.objects.get(execution_id=execution['execution_id'])
        # 脚本步骤同样计入步骤统计（HTTP 请求数才只统计 HTTP 步骤）。
        self.assertEqual(step.execution.results['total_steps'], 1)
        self.assertEqual(step.execution.results['passed_steps'], 1)
        # 与数据库步骤一致：记录实际执行的脚本，而不是保存时的模板。
        self.assertEqual(step.request_data['language'], 'python')
        self.assertEqual(step.request_data['inputs'], {'items': [1, 2]})
        self.assertTrue(step.request_data['resolved'])
        self.assertIn('count = 123', step.request_data['code'])
        self.assertNotIn('${', step.request_data['code'])
        # 脚本正文只落在请求数据里，执行输出不重复保存。
        self.assertNotIn('code', step.output)

    def test_http_step_record_keeps_pre_request_script_for_result_details(self):
        from ..models import StepExecution

        scenario = ScenarioCase.objects.create(name='HTTP 前置脚本详情', project=self.project, created_by=self.user)
        node = {
            'id': str(uuid4()), 'type': 'http', 'parent': None, 'position': 0, 'name': '请求', 'enabled': True,
            'source_type': None, 'source_id': None, 'config': {'request': request_from_model(self.request)},
        }
        save_definition(scenario, [node], user=self.user)
        execution = execute_scenario_tree(scenario, self.environment, self.user)
        self.assertTrue(execution['success'], execution)

        step = StepExecution.objects.get(execution_id=execution['execution_id'])
        pre_request = next(item for item in step.output['stages'] if item['stage'] == 'pre_request')
        self.assertEqual(pre_request['executed_script']['language'], 'python')
        self.assertIn("ctx.variables.set('payload'", pre_request['executed_script']['code'])
        self.assertTrue(pre_request['request_mutations'])

    def test_script_debug_returns_the_executed_source(self):
        scenario = ScenarioCase.objects.create(name='script debug record', project=self.project,
                                              created_by=self.user)
        source = 'assert ${random_int(123, 123, 1)} == 123'
        response = self.client.post(f'/api/api-testing/scenario-cases/{scenario.pk}/debug-step/', {
            'type': 'script', 'environment_id': self.environment.pk,
            'config': {'language': 'python', 'code': source},
        }, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        executed = response.data['execution_details']['executed_script']
        self.assertEqual(executed['language'], 'python')
        self.assertTrue(executed['resolved'])
        self.assertEqual(executed['code'], 'assert 123 == 123')

    def test_step_save_records_only_a_summary(self):
        from ..models import OperationLog

        scenario = ScenarioCase.objects.create(name='script logs', project=self.project, created_by=self.user)
        step_id = str(uuid4())
        save_definition(scenario, [{'id': step_id, 'type': 'script', 'parent': None, 'position': 0,
            'name': '校验变量', 'enabled': True, 'config': {'language': 'python', 'code': 'pass'},
            'source_type': None, 'source_id': None}], user=self.user)
        response = self.client.put(f'/api/api-testing/scenario-cases/{scenario.pk}/steps/{step_id}/', {
            'config': {'language': 'python', 'code': 'assert True'},
        }, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        logs = OperationLog.objects.filter(resource_type='scenario_case', resource_id=scenario.pk)
        self.assertEqual(list(logs.values_list('description', flat=True)), ['保存步骤「校验变量」'])

        response = self.client.get('/api/api-testing/operation-logs/', {'page_size': 20})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['results'][0]['description'], '保存步骤「校验变量」')

    def test_request_save_records_only_a_summary_with_scripts(self):
        from ..models import OperationLog

        response = self.client.post('/api/api-testing/requests/', {
            'name': '脚本请求', 'collection': self.collection.pk, 'url': '/echo',
            'script_language': 'python',
            'scripts': {'pre_request': 'pass', 'post_request': 'assert True'},
        }, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        request_id = response.data['id']
        logs = OperationLog.objects.filter(resource_type='request', resource_id=request_id)
        self.assertEqual(list(logs.values_list('description', flat=True)), ['新增请求「脚本请求」'])

        # Both script stages, clearing scripts and unrelated edits log one summary each.
        for changes in (
            {'scripts': {'pre_request': 'assert True'}},
            {'scripts': {'post_request': 'pass'}},
            {'description': '只修改描述'},
            {'scripts': {'pre_request': '', 'post_request': ''}},
        ):
            with self.subTest(changes=changes):
                previous_count = logs.count()
                response = self.client.patch(f'/api/api-testing/requests/{request_id}/', changes, format='json')
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(logs.count(), previous_count + 1)
                self.assertEqual(logs.first().description, '编辑请求「脚本请求」')

    def test_project_members_can_edit_scripts_and_other_users_cannot(self):
        self.client.force_authenticate(self.other)
        response = self.client.patch(f'/api/api-testing/requests/{self.request.pk}/',
            {'scripts': {'pre_request': 'pass'}}, format='json')
        self.assertEqual(response.status_code, 404, response.data)
        self.project.members.add(self.other)
        response = self.client.patch(f'/api/api-testing/requests/{self.request.pk}/',
            {'scripts': {'pre_request': ''}}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['scripts']['post_request'], self.request.scripts['post_request'])
        self.client.force_authenticate(self.user)
        foreign = ApiProject.objects.create(name='foreign', owner=self.other, project_type='HTTP')
        response = self.client.post('/api/api-testing/collections/', {'name': 'bad', 'project': foreign.pk}, format='json')
        self.assertEqual(response.status_code, 403)

    def test_registered_language_uses_shared_capabilities_validation_and_execution(self):
        import hashlib
        from ..scripting import SCRIPT_LANGUAGES, ScriptLanguage

        source = 'let result = 5;'
        runtime = SimpleNamespace()

        def validate(code):
            if not code.endswith(';'):
                raise SyntaxError('Expected semicolon')

        def run(code, *, authorize, **_options):
            authorize()
            return {'status': 'FAILED', 'error': {'code': 'SCRIPT_ASSERTION_FAILED', 'message': 'Fixture failure'},
                    'source_hash': hashlib.sha256(code.encode()).hexdigest(), 'journal': [], 'request_mutations': []}

        runtime.run = run
        fixture = ScriptLanguage('Fixture language', validate, lambda: runtime)
        path = f'/api/api-testing/requests/{self.request.pk}/'
        with patch.dict(SCRIPT_LANGUAGES, {'fixture': fixture}):
            capability = self.client.get(path + 'script-capabilities/').data
            self.assertIn({'id': 'fixture', 'label': 'Fixture language', 'executable': True}, capability['languages'])
            self.assertEqual(capability['stages'], ['pre_request', 'post_request'])
            payload = {'script_language': 'fixture', 'scripts': {'pre_request': source, 'post_request': ''}}
            self.project.members.add(self.other)
            self.client.force_authenticate(self.other)
            invalid = self.client.patch(path, {**payload, 'scripts': {'pre_request': 'missing semicolon'}}, format='json')
            self.assertEqual(invalid.data['code'], ['SCRIPT_SYNTAX_ERROR'])
            self.assertEqual(self.client.patch(path, payload, format='json').status_code, 200)
            response = self.client.post(path + 'execute/', {'environment_id': self.environment.pk}, format='json')
            self.assertEqual(response.data['execution_details']['error']['code'], 'SCRIPT_ASSERTION_FAILED')
            self.assertFalse(response.data['execution_details']['request_attempted'])
            self.assertEqual(response.data['assertions_results'][0]['source'], 'script')

    def test_openapi_roundtrip_preserves_scripts_and_checks_project_access(self):
        javascript = ApiRequest.objects.create(name='Imported JS', url='/echo', collection=self.collection,
            created_by=self.user, script_language='javascript',
            scripts={'pre_request': '', 'post_request': 'pm.test("status");'})
        ruby = ApiRequest.objects.create(name='Imported Ruby', url='/echo', method='PUT', collection=self.collection,
            created_by=self.user, script_language='ruby',
            scripts={'pre_request': '', 'post_request': 'puts "ok"'})
        response = self.client.get(f'/api/api-testing/collections/{self.collection.pk}/export/')
        self.assertEqual(response.status_code, 200)
        document = response.json()
        self.assertEqual(document['paths']['/echo']['post']['x-testhub-scripts']['language'], 'python')
        self.assertEqual(document['paths']['/echo']['get']['x-testhub-scripts']['language'], 'javascript')
        self.assertEqual(document['paths']['/echo']['put']['x-testhub-scripts']['language'], 'ruby')

        def upload(route, **data):
            return self.client.post(f'/api/api-testing/requests/{route}/',
                {'file': SimpleUploadedFile('collection.openapi.json', response.content), **data}, format='multipart')

        preview = upload('import-preview')
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview.data['format'], 'openapi')
        self.assertEqual(preview.data['total'], 3)

        self.client.force_authenticate(self.other)
        result = upload('import-batch', project=self.project.pk, selected_ids=['0', '1', '2'])
        self.assertIn(result.status_code, (403, 404), result.data)
        self.assertEqual(ApiCollection.objects.filter(project=self.project).count(), 1)
        self.assertFalse(ApiRequest.objects.exclude(collection=self.collection).exists())

        self.project.members.add(self.other)
        result = upload('import-batch', project=self.project.pk, selected_ids=['0', '1', '2'])
        self.assertEqual(result.status_code, 201, result.data)
        self.assertEqual(result.data['imported'], 3)
        copies = ApiRequest.objects.exclude(collection=self.collection)
        copied_scripts = {item.name: (item.script_language, request_from_model(item)['scripts']) for item in copies}
        expected = {item.name: (item.script_language, request_from_model(item)['scripts'])
                    for item in (self.request, javascript, ruby)}
        self.assertEqual(copied_scripts, expected)
        self.assertEqual(copies.get(name=self.request.name).body, self.request.body)
        imported_ruby = copies.get(name=ruby.name)
        with patch('apps.api_testing.request_pipeline.execute_request') as send:
            response = self.client.post(f'/api/api-testing/requests/{imported_ruby.pk}/execute/',
                {'environment_id': self.environment.pk}, format='json')
            self.assertEqual(response.status_code, 400, response.data)
            self.assertEqual(response.data['code'], 'SCRIPT_LANGUAGE_UNSUPPORTED')
            self.assertIn('ruby', response.data['detail'])
            send.assert_not_called()

    def test_postman_import_persists_javascript_and_blocks_http_across_entrypoints(self):
        from ..models import OperationLog
        from ..utils import execute_api_request

        self.project.members.add(self.other)
        self.client.force_authenticate(self.other)
        source = 'pm.test("private-source");'
        document = {'info': {'name': 'Imported'}, 'item': [{
            'name': 'Postman JS', 'request': {'method': 'POST', 'url': 'https://example.com/echo'},
            'event': [{'listen': 'test', 'script': {'exec': [source]}}]}]}
        response = self.client.post('/api/api-testing/requests/import-batch/', {
            'file': SimpleUploadedFile('postman.json', json.dumps(document).encode()),
            'project': self.project.pk, 'selected_ids': ['0']}, format='multipart')
        self.assertEqual(response.status_code, 201, response.data)
        imported = ApiRequest.objects.get(name='Postman JS')
        self.assertEqual(imported.script_language, 'javascript')
        self.assertEqual(imported.scripts['post_request'], source)
        # Importing scripts persists their contents without an extra script-update log.
        self.assertFalse(OperationLog.objects.filter(resource_type='request', resource_id=imported.pk).exists())

        scenario = ScenarioCase.objects.create(name='Imported HTTP', project=self.project, created_by=self.user)
        request_dto = request_from_model(imported)
        save_definition(scenario, [{'id': str(uuid4()), 'type': 'http', 'parent': None, 'position': 0,
            'name': 'Echo', 'enabled': True, 'source_type': None, 'source_id': None,
            'config': {'request': request_dto}}], user=self.other)
        unsupported = 'SCRIPT_LANGUAGE_UNSUPPORTED'
        with patch('apps.api_testing.request_pipeline.execute_request') as send:
            response = self.client.post(f'/api/api-testing/requests/{imported.pk}/execute/',
                {'environment_id': self.environment.pk}, format='json')
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.data['code'], unsupported)
            self.assertIn('JavaScript', response.data['detail'])

            response = self.client.post(f'/api/api-testing/scenario-cases/{scenario.pk}/debug-step/',
                {'request': request_dto, 'environment_id': self.environment.pk}, format='json')
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.data['code'], unsupported)

            scheduled = execute_api_request(imported, self.environment, self.other)
            self.assertFalse(scheduled['execution_details']['request_attempted'])
            self.assertEqual(scheduled['execution_details']['error']['code'], unsupported)
            scenario_result = execute_scenario_tree(scenario, self.environment, self.other)
            self.assertEqual(scenario_result['total_count'], 0)
            self.assertEqual(scenario_result['results'][0]['output']['error']['code'], unsupported)
            send.assert_not_called()

        request_url = f'/api/api-testing/requests/{imported.pk}/'
        response = self.client.patch(request_url, {'scripts': {'post_request': ''}}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        response = self.client.post(request_url + 'execute/', {'environment_id': self.environment.pk}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.data['execution_details']['request_attempted'])

    def test_project_member_can_replace_javascript_with_python(self):
        self.request.script_language = 'javascript'
        self.request.scripts = {'pre_request': '', 'post_request': 'const status = pm.response.code;'}
        self.request.body = {'type': 'none'}
        self.request.save()
        path = f'/api/api-testing/requests/{self.request.pk}/'
        response = self.client.patch(path, {'script_language': 'python'}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['code'], ['SCRIPT_SYNTAX_ERROR'])

        payload = {'script_language': 'python', 'scripts': {'post_request': 'assert ctx.response.status_code == 200'}}
        self.project.members.add(self.other)
        self.client.force_authenticate(self.other)
        response = self.client.patch(path, payload, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['script_language'], 'python')
        response = self.client.post(path + 'execute/', {'environment_id': self.environment.pk}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['execution_details']['stages'][-1]['status'], 'PASSED')

    def test_post_script_runs_by_default_and_plain_http_needs_no_script_runtime(self):
        path = f'/api/api-testing/requests/{self.request.pk}/execute/'
        response = self.client.post(path, {
            'environment_id': self.environment.pk, 'body': {'type': 'none'},
            'scripts': {'pre_request': '', 'post_request': 'assert ctx.response.status_code == 200'},
        }, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['execution_details']['stages'][-1]['status'], 'PASSED')
        # HTTP requests without scripts must also work on hosts without a script runtime.
        with patch('apps.api_testing.request_pipeline.get_script_runtime') as runtime:
            plain = self.client.post(path, {
                'environment_id': self.environment.pk, 'scripts': {'pre_request': '', 'post_request': ''},
                'body': {'type': 'none'},
            }, format='json')
        self.assertEqual(plain.data['execution_details']['status'], 'PASSED')
        runtime.assert_not_called()

    def test_history_summarizes_uploaded_bytes_without_changing_the_request(self):
        file_bytes = b'private-fixture\x00\xff'
        file = {'filename': 'fixture.bin', 'content_type': 'application/octet-stream',
                'content_base64': base64.b64encode(file_bytes).decode('ascii')}
        path = f'/api/api-testing/requests/{self.request.pk}/execute/'
        scripts = {'pre_request': '', 'post_request': ''}
        for kind, data, label in (
            ('binary', file, 'binary'),
            ('form-data', [{'key': 'file', 'type': 'file', 'value': file}], 'multipart'),
        ):
            with self.subTest(kind=kind):
                response = self.client.post(path, {'environment_id': self.environment.pk,
                    'scripts': scripts, 'body': {'type': kind, 'data': data}}, format='json')
                self.assertEqual(response.status_code, 200, response.data)
                wire = bytes.fromhex(response.data['response_data']['json']['body_hex'])
                self.assertIn(file_bytes, wire)
                self.assertEqual(response.data['request_data']['body'], f'[{label} {len(wire)} bytes]')
                self.assertEqual(RequestHistory.objects.get(pk=response.data['id']).request_data['body'],
                                 f'[{label} {len(wire)} bytes]')

    @override_settings(DEBUG=False)
    def test_python_does_not_fall_back_when_isolated_filesystem_is_unavailable(self):
        from ..scripting import SCRIPT_LANGUAGES, ScriptLanguage, _python_runtime
        from ..scripts.runtime import ScriptProcessRuntime

        python = SCRIPT_LANGUAGES['python']
        with patch.dict(SCRIPT_LANGUAGES, {'python': ScriptLanguage(python.label, python.validate, _python_runtime)}), \
                override_settings(BASE_DIR=Path(self.temporary.name),
                                  SCRIPT_ISOLATED_ROOT='/opt/testhub-script-root'), \
                patch.object(ScriptProcessRuntime, '__init__', side_effect=FileNotFoundError) as prepare, \
                patch('apps.api_testing.request_pipeline.execute_request') as sender:
            response = self.client.post(f'/api/api-testing/requests/{self.request.pk}/execute/',
                {'environment_id': self.environment.pk, 'body': {'type': 'none'},
                 'scripts': {'pre_request': ''}}, format='json')
            sender.assert_not_called()
        execution = response.data['execution_details']
        self.assertEqual(execution['error']['code'], 'SCRIPT_RUNTIME_UNAVAILABLE')
        self.assertFalse(execution['request_attempted'])
        self.assertEqual(prepare.call_count, 1)
        self.assertEqual(prepare.call_args.kwargs['isolated_root'], '/opt/testhub-script-root')

    def test_post_runs_after_failed_configuration_assertion_and_logs_redact_unset_secret(self):
        response = self.client.post(f'/api/api-testing/requests/{self.request.pk}/execute/',
            {'environment_id': self.environment.pk,
             'assertions': [{'name': 'must fail', 'type': 'status_code', 'expected': 201}],
             'scripts': {'post_request': "ctx.variables.set('token', 'unique-private-token')\nprint(ctx.variables.get('token'))\nctx.variables.unset('token')\nprint('post-finished')"}}, format='json')
        self.assertEqual(response.data['execution_details']['status'], 'FAILED')
        text = json.dumps(response.data)
        self.assertNotIn('unique-private-token', text)
        self.assertIn('post-finished', text)

    def test_reserved_variable_and_invalid_protocol_do_not_partially_replay(self):
        from ..scripting import replay_journal
        from ..scripts.contract import ProtocolError
        from ..scenario_variables import VariableScope
        scope = VariableScope(variables={'keep': 1})
        with self.assertRaises(ProtocolError):
            replay_journal(scope, [{'target': 'variables', 'op': 'set', 'name': 'first', 'value': 2},
                                  {'target': 'variables', 'op': 'set', 'name': 'base_url', 'value': 'bad'}])
        self.assertEqual(scope.variables, {'keep': 1})

    def test_authorization_is_rechecked_after_queue_before_worker_launch(self):
        from rest_framework.exceptions import PermissionDenied
        from ..scripting import run_script
        from ..scenario_variables import VariableScope
        calls = []
        def authorize():
            calls.append(1)
            if len(calls) == 2:
                raise PermissionDenied('revoked while queued')
        result = run_script(language='python', source="ctx.variables.set('should_not_run', True)", stage='script',
            scope=VariableScope(), authorize_script=authorize, deadline=time.monotonic() + 3)
        self.assertEqual(len(calls), 2)
        self.assertEqual(result['error']['code'], 'SCRIPT_PERMISSION_DENIED')
        self.assertEqual(result['journal'], [])

    def test_manual_scheduled_execution_never_borrows_creator_identity(self):
        from ..models import ScheduledTask
        from ..scheduled_tasks import execute_scheduled_task
        self.project.members.add(self.other)
        task = ScheduledTask.objects.create(name='identity', task_type='API_REQUEST', environment=self.environment,
            api_requests=[self.request.pk], created_by=self.user)
        result = execute_scheduled_task(task, self.other)
        self.assertTrue(result['success'], result)
        history = RequestHistory.objects.get()
        self.assertEqual(history.executed_by_id, self.other.pk)
        self.assertEqual(history.execution_details['status'], 'PASSED')
        self.project.members.remove(self.other)
        result = execute_scheduled_task(task, self.other)
        self.assertFalse(result['success'])
        self.assertEqual(RequestHistory.objects.count(), 1)

    def test_automatic_schedule_carries_creator_and_rechecks_disabled_user(self):
        from apps.core.management.commands.run_all_scheduled_tasks import Command
        from ..models import ScheduledTask, TaskExecutionLog
        from ..scheduled_tasks import execute_scheduled_task
        task = ScheduledTask.objects.create(name='automatic identity', task_type='API_REQUEST',
            environment=self.environment, api_requests=[self.request.pk], created_by=self.user, status='ACTIVE')
        with patch.object(ScheduledTask, 'should_run_now', return_value=True), \
                patch('apps.api_testing.scheduled_tasks.start_scheduled_task') as dispatch, \
                patch('apps.core.management.commands.run_all_scheduled_tasks.close_old_connections'):
            # TestCase owns an outer transaction, so this scheduling test leaves its connection open.
            with self.captureOnCommitCallbacks(execute=True):
                self.assertEqual(Command().schedule_api_tasks(), 1)
        queued_task, log = dispatch.call_args.args
        self.assertEqual(log.executed_by_id, self.user.pk)
        self.assertEqual(TaskExecutionLog.objects.get(pk=log.pk).executed_by_id, self.user.pk)
        # The task has been queued already. Revoke its creator before the real
        # handler executes to verify current authorization, including audit actor.
        self.user.is_active = False
        self.user.save(update_fields=['is_active'])
        result = execute_scheduled_task(queued_task, log.executed_by)
        self.assertFalse(result['success'])
        history = RequestHistory.objects.get()
        self.assertEqual(history.executed_by_id, task.created_by_id)
        self.assertEqual(history.execution_details['error']['code'], 'SCRIPT_PERMISSION_DENIED')

    def test_response_limits_apply_without_scripts_and_skip_postprocessing(self):
        for path, expected in (('/redirect-gzip', 'HTTP_RESPONSE_TOO_LARGE'), ('/redirect-drip', 'EXECUTION_TIMEOUT')):
            with self.subTest(path=path), \
                    patch('apps.api_testing.request_transport.DEFAULT_RESPONSE_LIMIT_BYTES', 16384), \
                    patch('apps.api_testing.request_pipeline.DEFAULT_REQUEST_TIMEOUT_SECONDS', 0.2):
                response = self.client.post(f'/api/api-testing/requests/{self.request.pk}/execute/',
                    {'environment_id': self.environment.pk, 'method': 'GET', 'url': path, 'body': {'type': 'none'},
                     'scripts': {'pre_request': '', 'post_request': ''}}, format='json')
                details = response.data['execution_details']
                self.assertEqual(details['error']['code'], expected)
                self.assertFalse(details['response_complete'])
                self.assertTrue(details['body_truncated'])
                self.assertEqual(details['response_headers']['Location'], '/target')
                self.assertFalse(any(item['stage'] == 'post_request' for item in details['stages']))

    def test_mcp_create_read_and_import_preserve_all_request_fields(self):
        from apps.mcp.actions import create_api_request_action, validate_api_request_preview
        data = {**request_from_model(self.request), 'name': 'MCP Python', 'collection_id': self.collection.pk,
                'path_params': [], 'settings': {'timeout': 9, 'connect_timeout': 2, 'verify_ssl': True, 'follow_redirects': False}}
        arguments = {'project_id': self.project.pk, 'data': data}
        validate_api_request_preview(arguments, self.user)
        result = create_api_request_action(arguments, self.user)
        created = ApiRequest.objects.get(pk=result['request_id'])
        dto = request_from_model(created)
        self.assertEqual(dto['scripts'], data['scripts'])
        self.assertEqual(dto['settings'], data['settings'])
        self.assertEqual(dto['script_language'], 'python')

    def test_mcp_and_scheduled_suites_execute_real_python_and_keep_actor(self):
        from apps.mcp.actions import run_api_scenario_action, run_api_suite_action
        from ..models import ApiSuiteExecution, ScheduledTask, TestExecution, TestSuite, TestSuiteItem
        from ..scheduled_tasks import execute_scheduled_task
        scenario = ScenarioCase.objects.create(name='entrypoints', project=self.project,
            environment=self.environment, created_by=self.user)
        save_definition(scenario, [{'id': str(uuid4()), 'type': 'http', 'parent': None, 'position': 0,
            'name': 'echo', 'enabled': True, 'source_type': None, 'source_id': None,
            'config': {'request': request_from_model(self.request)}}], user=self.user)
        suite = TestSuite.objects.create(name='Python suite', project=self.project,
            environment=self.environment, created_by=self.user)
        TestSuiteItem.objects.create(test_suite=suite, scenario_case=scenario)
        with patch('apps.api_testing.tasks.enqueue_task') as enqueue:
            with self.captureOnCommitCallbacks(execute=True):
                scenario_run = run_api_scenario_action({'scenario_case_id': scenario.pk}, self.user)
        self.assertEqual(scenario_run['status'], 'PENDING')
        worker, *worker_args = enqueue.call_args.args
        worker(*worker_args)
        execution = TestExecution.objects.get(pk=scenario_run['execution_id'])
        self.assertEqual(execution.status, 'COMPLETED', execution.results)
        self.assertEqual(execution.executed_by_id, self.user.pk)

        # Keep the suite worker on the test connection while exercising the real pipeline.
        with patch('apps.api_testing.mcp_runner.threading.Thread') as thread:
            suite_run = run_api_suite_action({'suite_id': suite.pk}, self.user)
            worker = thread.call_args.kwargs
        with patch('apps.api_testing.mcp_runner.connection.close'):
            worker['target'](*worker['args'])
        execution = ApiSuiteExecution.objects.get(pk=suite_run['execution_id'])
        self.assertEqual(execution.status, 'COMPLETED', execution.results)
        self.assertEqual(execution.executed_by_id, self.user.pk)
        for kind in ('SCENARIO_CASE', 'TEST_SUITE'):
            task = ScheduledTask.objects.create(name=kind, task_type=kind, environment=self.environment,
                scenario_cases=[scenario.pk], test_suite=suite, created_by=self.other)
            result = execute_scheduled_task(task, self.user)
            self.assertTrue(result['success'], result)
        self.assertTrue(all(actor == self.user.pk for actor in TestExecution.objects.values_list('executed_by_id', flat=True)))

    def test_loop_and_child_scopes_do_not_leak_mutable_outputs_or_reset_deadline(self):
        from ..scenario_variables import VariableScope
        parent = VariableScope(environment={'nested': {'v': 1}}, variables={'shared': {'v': 1}})
        parent.record_output('old', {'response': {'body': [1]}})
        child = parent.spawn('call', variables={'local': {'v': 1}})
        child.environment['nested']['v'] = 2
        child.outputs['old']['response']['body'].append(2)
        self.assertEqual(parent.environment['nested']['v'], 1)
        self.assertEqual(parent.outputs['old']['response']['body'], [1])
        parent.clear_outputs(['old'])
        self.assertEqual(parent.outputs, {})
        from ..scenario_executor import ScenarioExecutor
        deadline = time.monotonic() + .05
        executor = ScenarioExecutor(nodes=[], environment={}, deadline=deadline,
                                    execution_config={'total_timeout_ms': 60000})
        self.assertEqual(executor.deadline, deadline)
        executor.session.close()
