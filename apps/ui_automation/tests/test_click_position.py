"""坐标点击在执行、校验和录制脚本转换中的一致性回归。"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from playwright.async_api import async_playwright
from rest_framework.test import APIClient

from ..models import Element, LocatorStrategy, TestCase as UiCase, UiProject
from ..playwright_engine import PlaywrightTestEngine, click_position
from ..recording_sync import UnsupportedRecordingCode, generate_code, parse_recording
from ..test_executor import TestExecutor, _run_case_playwright


def coordinate_step(**params):
    return {
        'step_number': 6, 'action_type': 'click', 'wait_time': 25000,
        'description': 'Select Seat 85', 'input_value': '', 'assert_value': '', 'assert_type': '',
        'action_params': {'position': {'x': 700, 'y': 300}, **params},
        'element': {'name': 'seat map', 'locator_strategy': 'css',
                    'locator_value': '.MuiBox-root.katana-1exh755 > div',
                    'locator_options': {'first': True}},
    }


class ClickPositionTests(SimpleTestCase):
    def test_sync_passes_position_and_force_before_and_after_switch_tab(self):
        for switched in (False, True):
            executor = TestExecutor()
            executor.current_page = MagicMock()
            locator = MagicMock()
            step = {**coordinate_step(force=True), '_just_switched_tab': switched}
            with self.subTest(switched=switched), patch(
                    'apps.ui_automation.test_executor.build_playwright_locator', return_value=locator):
                result = executor.execute_step_playwright(step)
                self.assertTrue(result['success'], result.get('error'))
                locator.click.assert_called_once_with(position={'x': 700, 'y': 300}, timeout=25000, force=True)
                self.assertIn('x=700, y=300', result['result'])

    def test_sync_coordinate_click_uses_requested_locator_despite_dropdown_heuristic(self):
        for value in ('select option[value="1"]', '.el-select-dropdown li',
                      '//div[contains(@class,"el-select")]/ancestor::div'):
            executor = TestExecutor()
            executor.current_page = MagicMock()
            locator = MagicMock()
            step = coordinate_step()
            step['element'].update(locator_value=value, locator_options={})
            with self.subTest(value=value), patch(
                    'apps.ui_automation.test_executor.build_playwright_locator', return_value=locator):
                result = executor.execute_step_playwright(step)
                self.assertTrue(result['success'], result.get('error'))
                locator.click.assert_called_once_with(position={'x': 700, 'y': 300}, timeout=25000, force=False)
                locator.select_option.assert_not_called()
                executor.current_page.evaluate.assert_not_called()

    async def test_async_position_keeps_original_locator_and_native_events(self):
        engine = PlaywrightTestEngine()
        engine.page = MagicMock()
        locator = MagicMock(click=AsyncMock())
        step = coordinate_step(force=True, dispatch_click=True)
        step['element'].update(locator_value='.el-select-dropdown li', locator_options={'nth': 1})
        with patch('apps.ui_automation.playwright_engine.build_playwright_locator', return_value=locator) as build:
            success, log, _ = await engine.execute_step(SimpleNamespace(**step), step['element'])
        self.assertTrue(success, log)
        build.assert_called_once_with(engine.page, 'css', '.el-select-dropdown li', {'nth': 1})
        locator.click.assert_awaited_once_with(position={'x': 700, 'y': 300}, timeout=25000, force=True)
        locator.evaluate.assert_not_called()

    def test_zero_and_fractional_coordinates_are_kept(self):
        self.assertEqual(click_position({'position': {'x': 0, 'y': 0.5}}), {'x': 0, 'y': 0.5})
        self.assertIsNone(click_position({}))

    def test_invalid_position_fails_instead_of_clicking_default_location(self):
        invalid = (None, {}, {'x': 1}, [700, 300], {'x': '700', 'y': 300},
                   {'x': True, 'y': 0}, {'x': float('nan'), 'y': 0},
                   {'x': 0, 'y': float('inf')}, {'x': 10 ** 1000, 'y': 0})
        for position in invalid:
            executor = TestExecutor()
            executor.current_page = MagicMock()
            locator = MagicMock()
            with self.subTest(position=position), patch(
                    'apps.ui_automation.test_executor.build_playwright_locator', return_value=locator):
                result = executor.execute_step_playwright(coordinate_step(position=position))
                self.assertFalse(result['success'])
                self.assertIn('position', result['error'])
                locator.click.assert_not_called()

    async def test_async_invalid_position_reports_failure_without_click(self):
        engine = PlaywrightTestEngine()
        engine.page = MagicMock(screenshot=AsyncMock(return_value=b'failure'))
        locator = MagicMock(click=AsyncMock())
        step = coordinate_step(position={'x': '700', 'y': 300})
        with patch('apps.ui_automation.playwright_engine.build_playwright_locator', return_value=locator):
            success, log, _ = await engine.execute_step(SimpleNamespace(**step), step['element'])
        self.assertFalse(success)
        self.assertIn('position', log)
        locator.click.assert_not_awaited()

    def test_optional_and_disabled_clicks_still_skip(self):
        for params in ({'optional': True}, {'skip_if_disabled': True}):
            executor = TestExecutor()
            executor.current_page = MagicMock()
            locator = MagicMock()
            locator.count.return_value = 1
            locator.is_visible.return_value = False
            locator.is_enabled.return_value = False
            with self.subTest(params=params), patch(
                    'apps.ui_automation.test_executor.build_playwright_locator', return_value=locator):
                result = executor.execute_step_playwright(coordinate_step(**params))
                self.assertTrue(result['success'])
                self.assertTrue(result['skipped'])
                locator.click.assert_not_called()

    async def test_async_optional_click_only_checks_visibility_for_one_match(self):
        engine = PlaywrightTestEngine()
        engine.page = MagicMock(screenshot=AsyncMock(return_value=b'failure'))
        step = coordinate_step(optional=True)
        for match_count in (0, 1, 2):
            locator = MagicMock(
                count=AsyncMock(return_value=match_count),
                is_visible=AsyncMock(return_value=False),
                click=AsyncMock(side_effect=RuntimeError('strict mode violation')),
            )
            with self.subTest(match_count=match_count), patch(
                    'apps.ui_automation.playwright_engine.build_playwright_locator', return_value=locator):
                success, log, _ = await engine.execute_step(SimpleNamespace(**step), step['element'])
                # 多个匹配不得判为可选跳过，点击仍应报告定位错误。
                if match_count == 2:
                    self.assertFalse(success)
                    self.assertIn('strict mode violation', log)
                    locator.click.assert_awaited_once()
                else:
                    self.assertTrue(success, log)
                    self.assertIn('已跳过', log)
                    locator.click.assert_not_awaited()
                self.assertEqual(locator.is_visible.await_count, int(match_count == 1))

    def test_recording_roundtrip_preserves_position_force_and_timeout(self):
        code = 'page.locator("canvas").nth(1).click(position={"x": 700, "y": 300}, force=True, timeout=25000)'
        step = parse_recording(code)[0]
        self.assertEqual(step['action_params']['position'], {'x': 700, 'y': 300})
        self.assertEqual(step['wait_time'], 25000)
        restored = parse_recording(generate_code([step]))[0]
        self.assertEqual(restored['action_params'], step['action_params'])
        self.assertEqual(restored['wait_time'], 25000)

    def test_recording_dynamic_position_is_reported_as_unsupported(self):
        with self.assertRaises(UnsupportedRecordingCode):
            parse_recording('page.locator("canvas").click(position=point)')


class ClickPositionApiTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='position-user')
        self.project = UiProject.objects.create(name='position', owner=self.user)
        self.case = UiCase.objects.create(project=self.project, name='seat case', created_by=self.user)
        strategy = LocatorStrategy.objects.create(name='css', description='CSS')
        self.element = Element.objects.create(project=self.project, name='seat map',
                                              locator_strategy=strategy, locator_value='canvas')
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_step_create_and_case_patch_validate_and_preserve_coordinates(self):
        response = self.client.post('/api/ui-automation/test-case-steps/', {
            'test_case': self.case.pk, 'step_number': 1, 'action_type': 'click',
            'element': self.element.pk, 'action_params': {'position': {'x': 700, 'y': 300}},
        }, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        step_id = response.data['id']
        response = self.client.patch(f'/api/ui-automation/test-case-steps/{step_id}/', {
            'action_params': {'position': {'x': 'invalid', 'y': 300}},
        }, format='json')
        self.assertEqual(response.status_code, 400)
        response = self.client.patch(f'/api/ui-automation/test-cases/{self.case.pk}/', {
            'steps': [{'id': step_id, 'action_params': {'position': {'x': 0, 'y': 25.5}}}],
        }, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['steps'][0]['action_params']['position'], {'x': 0, 'y': 25.5})
        response = self.client.patch(f'/api/ui-automation/test-cases/{self.case.pk}/', {
            'steps': [{'id': step_id, 'action_params': {'position': {'x': 700}}}],
        }, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.case.steps.get().action_params['position'], {'x': 0, 'y': 25.5})


CANVAS_HTML = """
<style>canvas { display: block; margin: 30px 0 0 80px; border: 4px solid black; }</style>
<canvas width="1000" height="600"></canvas>
<canvas width="1000" height="600"></canvas>
<script>
window.hits = [];
document.querySelectorAll('canvas').forEach((canvas, index) => {
    ['mousedown', 'mouseup', 'click'].forEach(type => canvas.addEventListener(type, event => {
        const box = canvas.getBoundingClientRect();
        window.hits.push({index, type, trusted: event.isTrusted,
            x: event.clientX - box.left - canvas.clientLeft,
            y: event.clientY - box.top - canvas.clientTop});
    }));
});
</script>
"""


class ClickPositionBrowserTests(SimpleTestCase):
    def check_hits(self, hits):
        self.assertEqual([hit['type'] for hit in hits], ['mousedown', 'mouseup', 'click'])
        for hit in hits:
            self.assertEqual((hit['index'], hit['x'], hit['y'], hit['trusted']), (1, 700, 300, True))

    def test_real_sync_canvas_click_lands_at_element_position_after_scroll(self):
        executor = TestExecutor(project=SimpleNamespace(base_url=''))
        step = {**coordinate_step(), '_just_switched_tab': True}
        step['element'].update(locator_value='canvas', locator_options={'nth': 1})

        def execute(data):
            executor.current_page.set_content(CANVAS_HTML)
            result = executor.execute_step_playwright(step)
            self.assertTrue(result['success'], result.get('error'))
            return executor.current_page.evaluate('window.hits')

        executor.execute_test_case_playwright_no_db = execute
        self.check_hits(_run_case_playwright(executor, {'project_id': 1}))

    def test_real_async_canvas_click_lands_at_element_position(self):
        async def run():
            async with async_playwright() as playwright:
                browser = await playwright.chromium.launch(headless=True)
                try:
                    engine = PlaywrightTestEngine()
                    engine.page = await browser.new_page(viewport={'width': 1280, 'height': 720})
                    await engine.page.set_content(CANVAS_HTML)
                    step = coordinate_step()
                    step['element'].update(locator_value='canvas', locator_options={'nth': 1})
                    success, log, _ = await engine.execute_step(SimpleNamespace(**step), step['element'])
                    self.assertTrue(success, log)
                    return await engine.page.evaluate('window.hits')
                finally:
                    await browser.close()

        self.check_hits(asyncio.run(run()))
