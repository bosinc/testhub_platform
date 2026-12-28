"""UI 浏览器进程及其监督器，浏览器卡死时由父进程记录结果并回收进程。"""

from contextlib import nullcontext
import json
import os
from queue import Empty, Queue
import subprocess
import sys
from threading import Thread
import time
import uuid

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


class SupervisedBrowserSession:
    """监控单用例及批次执行，监控超时后由下一条用例启动新进程。"""

    def __init__(self, *, reuse=True):
        self.reuse = reuse
        self.process = None
        self.incoming = Queue()
        self.outgoing = Queue()

    def __enter__(self):
        return self

    def _start(self):
        from django.conf import settings

        executor = self.executor
        env = {**os.environ, **(executor.browser_env or {})}
        self.marker = env.pop('TESTHUB_UI_RUN', None) or uuid.uuid4().hex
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
        self.writer = Thread(target=self._write_requests,
                             args=(self.process.stdin, self.outgoing, self.incoming), daemon=True)
        self.reader.start()
        self.writer.start()
        self.outgoing.put({
            'engine': executor.engine, 'browser': executor.browser, 'headless': executor.headless,
            'remote_desktop': executor.remote_desktop, 'reuse': self.reuse,
        })

    @staticmethod
    def _write_requests(stream, outgoing, incoming):
        try:
            with stream:
                while (message := outgoing.get()) is not None:
                    _send_message(stream, message)
        except (OSError, ValueError, TypeError):
            incoming.put(None)

    def run_case(self, executor, plan):
        from .case_execution import CaseExecutionStopped
        from .test_executor import BrowserStartupError

        self.executor = executor
        self._check_active()
        if self.process is None:
            self._start()
        self.outgoing.put({
            'plan': plan, 'base_url': executor.project.base_url,
            'storage_state_id': executor.storage_state_id,
            'user_id': getattr(executor.executed_by, 'pk', None),
            # 套件沿用同一变量基线，定时单用例各自传入运行时求值的变量。
            'variable_context': {
                'run': executor.variables.base_values, 'types': executor.variables.types,
                'strict': executor.variables.base_strict,
            },
        })
        budgets = {step['step_number']: step_watchdog_timeout(step, executor.engine) for step in plan['steps']}
        steps = []
        active_step = None
        case_deadline = time.monotonic() + CASE_SETUP_SECONDS + sum(budgets.values()) + CASE_CLEANUP_SECONDS
        phase_deadline = time.monotonic() + CASE_SETUP_SECONDS
        while True:
            try:
                self._check_active()
            except CaseExecutionStopped as exc:
                # 进程已回收，保留停止前返回的步骤结果。
                return {'status': 'aborted', 'error': str(exc), 'steps': steps}
            remaining = min(case_deadline, phase_deadline) - time.monotonic()
            try:
                # 到达截止时间时仍先取已收到的结果，避免把排队中的响应当成卡死。
                message = self.incoming.get(timeout=max(0, min(remaining, 0.5)))
            except Empty:
                if remaining > 0:
                    continue
                self._stop()
                # 回收无响应的进程，保留当前用例已收到的步骤结果。
                if active_step is not None:
                    number = active_step['step_number']
                    error = (f"步骤 {number} ({active_step['action_type']}) 监控超时"
                             f"（{budgets[number]:g} 秒内未返回）")
                    steps.append({**active_step, 'success': False, 'watchdog_timeout': True, 'error': error})
                else:
                    error = '用例监控超时（浏览器准备或用例收尾未按时完成）'
                return {'status': 'failed', 'watchdog_timeout': True, 'error': error, 'steps': steps}
            if message is None:
                self._stop()
                raise BrowserStartupError('浏览器执行进程意外退出')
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
        try:
            if self.executor._cancelled.is_set():
                raise RuntimeError('用户手动终止执行')
            if self.executor.desktop:
                self.executor.desktop.check()
            self.executor._check_case_execution()
        except Exception:
            # 单用例批次会继续执行，先关闭仍可能在处理旧请求的进程。
            self._stop()
            raise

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
        # 旧管道可能还有响应或退出信号，新进程使用独立的队列。
        self.incoming = Queue()
        self.outgoing = Queue()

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

    remote_desktop = options.pop('remote_desktop')
    reuse = options.pop('reuse')
    executor = TestExecutor(project=SimpleNamespace(), **options)
    # 桌面生命周期仍由父进程检查，子进程只需要 Selenium 的窗口配置。
    executor.remote_desktop = remote_desktop
    executor.browser_env = {**os.environ, 'TESTHUB_UI_RUN': os.environ['TESTHUB_UI_WORKER']}

    def send(event, data):
        _send_message(protocol, [event, data])

    executor._step_progress = send
    session = (PlaywrightSession(executor.browser, executor.headless, executor.browser_env)
               if executor.engine == 'playwright' else SeleniumSession())
    # 独立运行把浏览器关闭纳入用例监控，批次保持整批复用。
    case_session = nullcontext() if reuse else session
    with session if reuse else nullcontext():
        while not (request := requests.get()).get('stop'):
            executor.project.base_url = request['base_url']
            executor.storage_state_id = request['storage_state_id']
            user_id = request['user_id']
            executor.executed_by = SimpleNamespace(pk=user_id) if user_id else None
            executor.variables = UiVariableContext(**request['variable_context'])
            executor.run_variables = executor.variables.values
            try:
                with case_session:
                    result = session.run_case(executor, request['plan'])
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
