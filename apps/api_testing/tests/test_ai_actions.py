from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from ..models import AIServiceConfig, ApiCollection, ApiProject, ApiRequest


class AIRequestAccessTests(TestCase):
    def test_generation_uses_the_same_request_scope_as_the_request_api(self):
        users = get_user_model().objects
        user = users.create_user(username='request-member')
        owner = users.create_user(username='request-owner')
        project = ApiProject.objects.create(name='shared project', owner=owner)
        collection = ApiCollection.objects.create(name='requests', project=project)
        api_request = ApiRequest.objects.create(name='project request', url='/shared',
                                                collection=collection, created_by=owner)
        standalone = ApiRequest.objects.create(name='private request', url='/private', created_by=owner)
        client = APIClient()
        client.force_authenticate(user=user)

        for action, role, content, expected in (
            ('complete_parameter_descriptions', 'description', '{}', {'descriptions': {}}),
            ('extract_documentation', 'doc_extractor', '# Documentation', {'documentation': '# Documentation'}),
        ):
            with self.subTest(action=action), patch('apps.api_testing.views.requests.post') as post:
                url = f'/api/api-testing/ai-service-configs/{action}/'
                AIServiceConfig.objects.create(name=role, role=role, service_type='openai',
                                               api_key='test', base_url='https://example.test',
                                               model_name='test-model', created_by=user)
                for target in (api_request, standalone):
                    response = client.post(url, {'request_id': target.pk}, format='json')
                    self.assertEqual(response.status_code, 404)
                post.assert_not_called()

                project.members.add(user)
                post.return_value.status_code = 200
                post.return_value.json.return_value = {'choices': [{'message': {'content': content}}]}
                response = client.post(url, {'request_id': api_request.pk}, format='json')
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(response.data, expected)
                post.assert_called_once()
                project.members.remove(user)
