"""接口环境前置 URL 导入压测场景的回归测试。"""
from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.api_testing.models import ApiCollection, ApiProject, ApiRequest, Environment
from apps.perf_testing.models import PerfProject, PerfScenario
from apps.perf_testing.views import PerfScenarioViewSet


class ImportApiBaseUrlsTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='import-user')
        self.project = ApiProject.objects.create(name='API', owner=self.user, project_type='HTTP')
        self.collection = ApiCollection.objects.create(name='collection', project=self.project)
        perf_project = PerfProject.objects.create(name='Perf', owner=self.user)
        self.scenario = PerfScenario.objects.create(name='scenario', project=perf_project, created_by=self.user)
        self.environment = Environment.objects.create(
            name='test', scope='LOCAL', project=self.project, created_by=self.user,
            base_url='https://api.example.com/v1',
            extra_base_urls=[{'name': 'pay_host', 'url': 'https://pay.example.com/api'}])
        self.factory = APIRequestFactory()

    def make_request(self, url):
        return ApiRequest.objects.create(collection=self.collection, name=url, url=url, created_by=self.user)

    def import_requests(self, requests, **options):
        data = {'request_ids': [item.pk for item in requests], **options}
        request = self.factory.post('/import/', data, format='json')
        force_authenticate(request, self.user)
        return PerfScenarioViewSet.as_view({'post': 'import_from_api'})(request, pk=self.scenario.pk)

    def test_named_and_default_prefixes(self):
        named = self.make_request('/{{env.pay_host}}/orders')
        default = self.make_request('{{vars.base_url}}/users')
        response = self.import_requests([named, default], environment_id=self.environment.pk,
                                        base_url='https://load.example.com', base_url_mode='keep')
        self.assertEqual(response.status_code, 201)
        urls = set(self.scenario.steps.values_list('url', flat=True))
        self.assertEqual(urls, {'https://pay.example.com/api/orders', '{{base_url}}/users'})
        self.scenario.refresh_from_db()
        self.assertEqual(self.scenario.env_config['base_url'], 'https://load.example.com')

    def test_unknown_prefix_rejects_entire_import(self):
        response = self.import_requests([self.make_request('/ok'), self.make_request('{{missing}}/path')],
                                        environment_id=self.environment.pk)
        self.assertEqual(response.status_code, 400)
        self.assertFalse(self.scenario.steps.exists())

    def test_named_prefix_requires_environment(self):
        response = self.import_requests([self.make_request('{{pay_host}}/orders')])
        self.assertEqual(response.status_code, 400)
        self.assertFalse(self.scenario.steps.exists())

    def test_environment_must_belong_to_project(self):
        other = ApiProject.objects.create(name='Other', owner=self.user, project_type='HTTP')
        self.environment.project = other
        self.environment.save()
        response = self.import_requests([self.make_request('{{pay_host}}/orders')], environment_id=self.environment.pk)
        self.assertEqual(response.status_code, 403)
        self.assertFalse(self.scenario.steps.exists())

    def test_defined_scenario_variable_is_preserved(self):
        self.scenario.variables = [{'name': 'prefix', 'type': 'CONSTANT', 'value': 'v1'}]
        self.scenario.save(update_fields=['variables'])
        response = self.import_requests([self.make_request('{{vars.prefix}}/users')])
        self.assertEqual(response.status_code, 201)
        self.assertEqual(self.scenario.steps.get().url, '{{prefix}}/users')

    def test_import_appends_after_order_zero(self):
        self.import_requests([self.make_request('/first')])
        self.import_requests([self.make_request('/second')])
        self.assertEqual(list(self.scenario.steps.order_by('order').values_list('order', flat=True)), [0, 1])
