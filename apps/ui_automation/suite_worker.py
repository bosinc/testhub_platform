"""套件浏览器进程及其监督器，浏览器卡死时由父进程记录结果并回收进程。"""

import json
import os
from queue import Empty, Queue
import subprocess
import sys
from threading import Thread
import time

from .browser_processes import owned_processes, process_tree, terminate_processes


CASE_SETUP_SECONDS = 120
CASE_CLEANUP_SECONDS = 20


def step_watchdog_timeout(step, engine):
    """计算步骤迟迟未返回时的监督上限，为引擎超时和重试预留时间。"""
    wait = max((step.get('wait_time') or 0) / 1000, 0)
    action = step['action_type']
    if action == 'wait':
        return wait + 10
    if engine == 'selenium':
        # 点击等操作最多重试三次，导航另有页加载超时。
        return max(wait * 4 + 10, 45 if action in ('navigate', 'click') else 15)
    if action in ('navigate', 'storageState'):
        wait = max(wait, 30) + 5
    elif action == 'switchTab':
        wait = max(wait, 5) + 15
    elif action == 'click':
        wait = max(wait, 10) * 2
    return max(wait, 5) + 10


def _read_messages(stream, messages):
    try:
        for line in stream:
            messages.put(json.loads(line))
    finally:
        messages.put(None)


def _send_message(stream, message):
    stream.write(json.dumps(message, ensure_ascii=False) + '\n')
    stream.flush()


class SupervisedSuiteSession:
    """一个套件共享一个可终止的进程，结果和超时判定均由调用方落库。"""

    def __init__(self, executor):
        self.executor = executor
        self.marker = executor.browser_env['TESTHUB_UI_RUN']
        self.process = None
        self.incoming = Queue()
        self.outgoing = Queue()

    def __enter__(self):
        return self

    def _start(self):
        from django.conf import settings

        executor = self.executor
        env = executor.browser_env.copy()
        env.pop('TESTHUB_UI_RUN')
        env['TESTHUB_UI_WORKER'] = self.marker
        env['DJANGO_SETTINGS_MODULE'] = settings.SETTINGS_MODULE
        env['PYTHONIOENCODING'] = 'utf-8'
        self.process = subprocess.Popen(
            [sys.executable, '-u', '-m', 'apps.ui_automation.suite_worker'],
            cwd=settings.BASE_DIR, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            encoding='utf-8',
        )
        # 管道读写可能阻塞，独立线程负责传输，监督线程始终可以检查截止时间。
        self.reader = Thread(target=_read_messages, args=(self.process.stdout, self.incoming), daemon=True)
        self.writer = Thread(target=self._write_requests, args=(self.process.stdin,), daemon=True)
        self.reader.start()
        self.writer.start()
        self.outgoing.put({
            'engine': executor.engine, 'browser': executor.browser, 'headless': executor.headless,
            'storage_state_id': executor.storage_state_id,
            'base_url': executor.project.base_url, 'variables': executor.project.variables,
            'user_id': getattr(executor.executed_by, 'pk', None),
            'remote_desktop': executor.remote_desktop,
        })

    def _write_requests(self, stream):
        try:
            with stream:
                while (message := self.outgoing.get()) is not None:
                    _send_message(stream, message)
        except (OSError, ValueError, TypeError):
            self.incoming.put(None)

    def run_case(self, executor, plan):
        from .test_executor import BrowserStartupError

        if self.process is None:
            self._start()
        self.outgoing.put(plan)
        self._check_active()
        budgets = {step['step_number']: step_watchdog_timeout(step, executor.engine) for step in plan['steps']}
        steps = []
        active_step = None
        case_deadline = time.monotonic() + CASE_SETUP_SECONDS + sum(budgets.values()) + CASE_CLEANUP_SECONDS
        phase_deadline = time.monotonic() + CASE_SETUP_SECONDS
        while True:
            self._check_active()
            remaining = min(case_deadline, phase_deadline) - time.monotonic()
            try:
                # 到达截止时间时仍先取已收到的结果，避免把排队中的响应当成卡死。
                message = self.incoming.get(timeout=max(0, min(remaining, 0.5)))
            except Empty:
                if remaining > 0:
                    continue
                self._stop()
                # 只有监督端等不到步骤或用例响应，才请求终止整个套件。
                if active_step is not None:
                    number = active_step['step_number']
                    error = (f"步骤 {number} ({active_step['action_type']}) 监控超时"
                             f"（{budgets[number]:g} 秒内未返回）")
                    steps.append({**active_step, 'success': False, 'watchdog_timeout': True, 'error': error})
                else:
                    error = '用例监控超时（浏览器准备或用例收尾未按时完成）'
                return {'status': 'failed', 'watchdog_timeout': True, 'error': error, 'steps': steps}
            if message is None:
                raise BrowserStartupError('套件浏览器进程意外退出')
            event, data = message
            if event == 'step_start':
                active_step = data
                phase_deadline = time.monotonic() + budgets[data['step_number']]
            elif event == 'step_finish':
                steps.append(data)
                active_step = None
                phase_deadline = time.monotonic() + CASE_CLEANUP_SECONDS
            elif event == 'result':
                if active_step and data.get('timed_out'):
                    data['steps'].append({
                        **active_step, 'success': False, 'timed_out': True, 'error': data['error'],
                    })
                return data
            elif event == 'startup_error':
                raise BrowserStartupError(data)
            else:
                return {'status': 'failed', 'error': data, 'steps': steps}

    def _check_active(self):
        if self.executor._cancelled.is_set():
            raise RuntimeError('用户手动终止执行')
        if self.executor.desktop:
            self.executor.desktop.check()

    def _stop(self):
        if self.process is None:
            return
        process = self.process
        self.outgoing.put(None)
        # 同时覆盖仍挂在父进程下的驱动和已经脱离的浏览器进程。
        processes = process_tree(process.pid) if process.poll() is None else []
        processes.extend(owned_processes(environment=('TESTHUB_UI_WORKER', self.marker)))
        terminate_processes(list({item.pid: item for item in processes}.values()))
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)
        self.reader.join(timeout=2)
        self.writer.join(timeout=2)
        if not self.reader.is_alive():
            process.stdout.close()
        self.process = None

    def __exit__(self, exc_type, exc, traceback):
        if self.process is None:
            return
        try:
            if exc_type is None and not self.executor._cancelled.is_set():
                self.outgoing.put({'stop': True})
                try:
                    self.process.wait(timeout=CASE_CLEANUP_SECONDS)
                except subprocess.TimeoutExpired:
                    pass
        finally:
            self._stop()


def main():
    from types import SimpleNamespace

    # 保留原 stdout 作为协议通道，驱动和业务日志继续进入容器日志。
    protocol = os.fdopen(os.dup(sys.stdout.fileno()), 'w', encoding='utf-8')
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    requests = Queue()

    def receive():
        _read_messages(sys.stdin, requests)
        # 父进程退出时，即使主线程卡在浏览器调用里也可以结束整个进程树。
        descendants = owned_processes(environment=('TESTHUB_UI_WORKER', os.environ['TESTHUB_UI_WORKER']))
        terminate_processes([item for item in descendants if item.pid != os.getpid()])
        os._exit(0)

    Thread(target=receive, daemon=True).start()
    options = requests.get()
    import django
    django.setup()

    from .test_executor import (
        BrowserStartupError, PlaywrightSession, SeleniumSession, TestExecutor, is_execution_timeout,
    )
    from .variable_context import UiVariableContext

    project = SimpleNamespace(base_url=options.pop('base_url'), variables=options.pop('variables'))
    user_id = options.pop('user_id')
    remote_desktop = options.pop('remote_desktop')
    executor = TestExecutor(project=project, executed_by=SimpleNamespace(pk=user_id) if user_id else None, **options)
    # 桌面生命周期仍由父进程检查，子进程只需要 Selenium 的窗口配置。
    executor.remote_desktop = remote_desktop
    executor.browser_env = {**os.environ, 'TESTHUB_UI_RUN': os.environ['TESTHUB_UI_WORKER']}
    executor.variables = UiVariableContext(project.variables, run=executor.run_variables)

    def send(event, data):
        _send_message(protocol, [event, data])

    executor._step_progress = send
    session = (PlaywrightSession(executor.browser, executor.headless, executor.browser_env)
               if executor.engine == 'playwright' else SeleniumSession())
    with session:
        while not (plan := requests.get()).get('stop'):
            try:
                result = session.run_case(executor, plan)
            except Exception as exc:
                if is_execution_timeout(exc):
                    send('result', {'status': 'failed', 'timed_out': True, 'error': str(exc), 'steps': []})
                else:
                    send('startup_error' if isinstance(exc, BrowserStartupError) else 'case_error', str(exc))
            else:
                send('result', result)
            finally:
                executor.variables.clear_temporary()
    # 进程结束前关闭应用的协议输出，接收线程仍可处理退出前的父进程失联。
    protocol.close()
    os._exit(0)


if __name__ == '__main__':
    main()
