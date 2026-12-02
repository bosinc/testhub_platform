"""A23: real MySQL row locks and API writes in independent connections."""

from concurrent.futures import ThreadPoolExecutor
import threading
from uuid import uuid4

from django.contrib.admin import AdminSite
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import close_old_connections, connection, transaction
from django.test import RequestFactory, TransactionTestCase, tag
from rest_framework.test import APIClient

from ..admin import ApiRequestAdmin
from ..models import ApiProject, ApiCollection, ApiRequest, ScenarioCase, ScenarioStep


@tag('mysql_concurrency')
class ScriptAuthorizationConcurrencyTests(TransactionTestCase):
    def setUp(self):
        if connection.vendor != 'mysql' or not connection.features.has_select_for_update:
            self.fail('A23 requires the explicit MySQL test configuration; SQLite cannot verify row locks')
        self.user = get_user_model().objects.create_user(username='mysql-python-author')
        self.project = ApiProject.objects.create(name='source', owner=self.user, project_type='HTTP')
        self.target = ApiProject.objects.create(name='target', owner=self.user, project_type='HTTP')
        self.collection = ApiCollection.objects.create(name='moving', project=self.project)
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        with connection.cursor() as cursor:
            cursor.execute('SELECT VERSION(), @@transaction_isolation')
            self.database_info = cursor.fetchone()

    def _write(self, entered, finished, *, move=False):
        close_old_connections()
        try:
            user = get_user_model().objects.get(pk=self.user.pk)
            client = APIClient()
            client.force_authenticate(user)
            entered.set()
            if move:
                response = client.patch(f'/api/api-testing/collections/{self.collection.pk}/',
                    {'project': self.target.pk}, format='json')
            else:
                response = client.post('/api/api-testing/requests/',
                    {'name': 'script', 'url': '/x', 'collection': self.collection.pk,
                     'script_language': 'python', 'scripts': {'pre_request': 'assert True'}}, format='json')
            return response.status_code, response.data
        finally:
            finished.set()
            close_old_connections()

    def test_move_commits_before_waiting_script_write_rechecks_project(self):
        entered, finished = threading.Event(), threading.Event()
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                ApiProject.objects.select_for_update().get(pk=self.project.pk)
                future = pool.submit(self._write, entered, finished)
                self.assertTrue(entered.wait(3))
                self.assertFalse(finished.wait(.15), 'writer must wait for project row lock')
                response = self.client.patch(f'/api/api-testing/collections/{self.collection.pk}/',
                    {'project': self.target.pk}, format='json')
                self.assertEqual(response.status_code, 200, response.data)
            status, data = future.result(timeout=5)
        self.assertEqual(status, 400, data)
        self.assertFalse(ApiRequest.objects.filter(collection=self.collection).exists())
        self.collection.refresh_from_db()
        self.assertEqual(self.collection.project_id, self.target.pk)

    def test_move_commits_before_waiting_admin_save_rechecks_collection(self):
        entered, finished = threading.Event(), threading.Event()

        def save_in_admin():
            close_old_connections()
            try:
                user = get_user_model().objects.get(pk=self.user.pk)
                collection = ApiCollection.objects.get(pk=self.collection.pk)
                request = RequestFactory().post('/admin/api_testing/apirequest/add/')
                request.user = user
                obj = ApiRequest(name='admin request', url='/x', collection=collection)
                entered.set()
                ApiRequestAdmin(ApiRequest, AdminSite()).save_model(request, obj, form=None, change=False)
            finally:
                finished.set()
                close_old_connections()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                ApiProject.objects.select_for_update().get(pk=self.project.pk)
                future = pool.submit(save_in_admin)
                self.assertTrue(entered.wait(3))
                self.assertFalse(finished.wait(.15), 'admin save must wait for project row lock')
                moved = self.client.patch(f'/api/api-testing/collections/{self.collection.pk}/',
                                          {'project': self.target.pk}, format='json')
                self.assertEqual(moved.status_code, 200, moved.data)
            with self.assertRaisesMessage(PermissionDenied, '集合归属已变化'):
                future.result(timeout=5)
        self.assertFalse(ApiRequest.objects.filter(collection=self.collection).exists())

    def test_request_commits_before_waiting_move_checks_for_children(self):
        entered, finished = threading.Event(), threading.Event()
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                ApiProject.objects.select_for_update().get(pk=self.project.pk)
                future = pool.submit(self._write, entered, finished, move=True)
                self.assertTrue(entered.wait(3))
                self.assertFalse(finished.wait(.15), 'move must wait for project row lock')
                response = self.client.post('/api/api-testing/requests/',
                    {'name': 'script', 'url': '/x', 'collection': self.collection.pk,
                     'script_language': 'python', 'scripts': {'pre_request': 'assert True'}}, format='json')
                self.assertEqual(response.status_code, 201, response.data)
            status, data = future.result(timeout=5)
        self.assertEqual(status, 400, data)
        self.collection.refresh_from_db()
        self.assertEqual(self.collection.project_id, self.project.pk)
        self.assertEqual(self.collection.requests.count(), 1)

    def test_rollback_exposes_only_committed_ownership_and_releases_lock(self):
        entered, finished = threading.Event(), threading.Event()
        with ThreadPoolExecutor(max_workers=1) as pool:
            try:
                with transaction.atomic():
                    ApiProject.objects.select_for_update().get(pk=self.project.pk)
                    response = self.client.patch(f'/api/api-testing/collections/{self.collection.pk}/',
                        {'project': self.target.pk}, format='json')
                    self.assertEqual(response.status_code, 200)
                    future = pool.submit(self._write, entered, finished)
                    self.assertTrue(entered.wait(3))
                    self.assertFalse(finished.wait(.15))
                    raise RuntimeError('inject transaction failure after API save')
            except RuntimeError:
                pass
            status, data = future.result(timeout=5)
        self.assertEqual(status, 201, data)
        self.collection.refresh_from_db()
        self.assertEqual(self.collection.project_id, self.project.pk)
        self.assertEqual(self.collection.requests.count(), 1)

    def test_scenario_move_and_disabled_script_write_share_project_lock(self):
        for kind in ('script', 'http'):
            with self.subTest(kind=kind):
                scenario = ScenarioCase.objects.create(name=kind, project=self.project, created_by=self.user)
                entered, finished = threading.Event(), threading.Event()
                config = {'language': 'python', 'code': 'pass', 'inputs': {}} if kind == 'script' else {
                    'request': {'url': '/x', 'script_language': 'python', 'scripts': {'pre_request': 'pass'}}}
                node = {'id': str(uuid4()), 'parent': None, 'position': 0, 'type': kind, 'name': kind,
                        'enabled': False, 'config': config, 'source_type': None, 'source_id': None}

                def write_definition():
                    close_old_connections()
                    try:
                        client = APIClient()
                        client.force_authenticate(get_user_model().objects.get(pk=self.user.pk))
                        entered.set()
                        response = client.put(f'/api/api-testing/scenario-cases/{scenario.pk}/definition/',
                                              {'steps': [node]}, format='json')
                        return response.status_code
                    finally:
                        finished.set()
                        close_old_connections()

                with ThreadPoolExecutor(max_workers=1) as pool:
                    with transaction.atomic():
                        ApiProject.objects.select_for_update().get(pk=self.project.pk)
                        future = pool.submit(write_definition)
                        self.assertTrue(entered.wait(3))
                        self.assertFalse(finished.wait(.15))
                        moved = self.client.patch(f'/api/api-testing/scenario-cases/{scenario.pk}/',
                            {'project': self.target.pk}, format='json')
                        self.assertEqual(moved.status_code, 200, moved.data)
                    self.assertEqual(future.result(timeout=5), 400)
                self.assertFalse(scenario.steps.exists())

    def test_parent_move_checks_children_and_scenario_move_allows_scripts(self):
        child = ApiCollection.objects.create(name='child', parent=self.collection, project=self.project)
        ApiRequest.objects.create(name='nested', url='/x', collection=child, created_by=self.user,
                                  script_language='python', scripts={'pre_request': 'pass', 'post_request': ''})
        moved = self.client.patch(f'/api/api-testing/collections/{self.collection.pk}/',
                                 {'project': self.target.pk}, format='json')
        self.assertEqual(moved.status_code, 400)
        scenario = ScenarioCase.objects.create(name='disabled', project=self.project, created_by=self.user)
        ScenarioStep.objects.create(scenario_case=scenario, reference_id=1, type='script', name='disabled',
            enabled=False, config={'language': 'python', 'code': 'pass', 'inputs': {}})
        moved = self.client.patch(f'/api/api-testing/scenario-cases/{scenario.pk}/',
                                 {'project': self.target.pk}, format='json')
        self.assertEqual(moved.status_code, 200, moved.data)
        scenario.refresh_from_db()
        self.assertEqual(scenario.project_id, self.target.pk)

    def test_waiting_parent_change_rechecks_tree_after_inverse_move(self):
        sibling = ApiCollection.objects.create(name='sibling', project=self.project)
        entered, finished = threading.Event(), threading.Event()

        def move_sibling():
            close_old_connections()
            try:
                client = APIClient()
                client.force_authenticate(get_user_model().objects.get(pk=self.user.pk))
                entered.set()
                response = client.patch(f'/api/api-testing/collections/{sibling.pk}/',
                    {'parent': self.collection.pk}, format='json')
                return response.status_code, response.data
            finally:
                finished.set()
                close_old_connections()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                ApiProject.objects.select_for_update().get(pk=self.project.pk)
                future = pool.submit(move_sibling)
                self.assertTrue(entered.wait(3))
                self.assertFalse(finished.wait(.15))
                response = self.client.patch(f'/api/api-testing/collections/{self.collection.pk}/',
                    {'parent': sibling.pk}, format='json')
                self.assertEqual(response.status_code, 200, response.data)
            status, data = future.result(timeout=5)
        self.assertEqual(status, 400, data)
        sibling.refresh_from_db()
        self.collection.refresh_from_db()
        self.assertIsNone(sibling.parent_id)
        self.assertEqual(self.collection.parent_id, sibling.pk)

    def test_disabled_definition_commits_before_waiting_scenario_move(self):
        for kind in ('script', 'http'):
            with self.subTest(kind=kind):
                scenario = ScenarioCase.objects.create(name=kind, project=self.project, created_by=self.user)
                entered, finished = threading.Event(), threading.Event()
                config = {'language': 'python', 'code': 'pass', 'inputs': {}} if kind == 'script' else {
                    'request': {'url': '/x', 'script_language': 'python', 'scripts': {'pre_request': 'pass'}}}
                node = {'id': str(uuid4()), 'parent': None, 'position': 0, 'type': kind, 'name': kind,
                        'enabled': False, 'config': config, 'source_type': None, 'source_id': None}

                def move_scenario():
                    close_old_connections()
                    try:
                        client = APIClient()
                        client.force_authenticate(get_user_model().objects.get(pk=self.user.pk))
                        entered.set()
                        response = client.patch(f'/api/api-testing/scenario-cases/{scenario.pk}/',
                            {'project': self.target.pk}, format='json')
                        return response.status_code, response.data
                    finally:
                        finished.set()
                        close_old_connections()

                with ThreadPoolExecutor(max_workers=1) as pool:
                    with transaction.atomic():
                        ApiProject.objects.select_for_update().get(pk=self.project.pk)
                        future = pool.submit(move_scenario)
                        self.assertTrue(entered.wait(3))
                        self.assertFalse(finished.wait(.15))
                        saved = self.client.put(f'/api/api-testing/scenario-cases/{scenario.pk}/definition/',
                            {'steps': [node]}, format='json')
                        self.assertEqual(saved.status_code, 200, saved.data)
                    status, data = future.result(timeout=5)
                self.assertEqual(status, 200, data)
                scenario.refresh_from_db()
                self.assertEqual(scenario.project_id, self.target.pk)
                self.assertEqual(scenario.steps.count(), 1)
