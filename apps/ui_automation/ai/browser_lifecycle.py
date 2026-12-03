"""补齐 browser-use 启动与收尾异常时的浏览器回收。"""

import asyncio
import functools
import logging
import inspect
from contextlib import suppress

from ..browser_processes import owned_processes, process_tree, terminate_processes

logger = logging.getLogger(__name__)


def browser_processes(profile, watchdog=None):
    # browser-use 每次运行生成独立的 user_data_dir，启动未返回句柄时也可定位。
    directories = {str(profile.user_data_dir)}
    if watchdog is not None:
        directories.update(str(path) for path in watchdog._temp_dirs_to_cleanup)
    processes = {}
    for directory in directories:
        processes.update((process.pid, process) for process in owned_processes(
            argument=f'--user-data-dir={directory}'))
    process = getattr(watchdog, '_subprocess', None)
    if process is not None:
        processes.update((item.pid, item) for item in process_tree(process.pid))
    return list(processes.values())


def install_launch_cleanup(watchdog_class):
    """保留依赖库的启动实现，只在失败时回收其已创建的进程。"""
    original = watchdog_class._launch_browser
    if getattr(original, '_testhub_cleanup', False):
        return

    @functools.wraps(original)
    async def launch(self, *args, **kwargs):
        try:
            return await original(self, *args, **kwargs)
        except BaseException:
            # 包含启动被取消的情况，此时 _subprocess 可能尚未赋值。
            processes = await asyncio.to_thread(
                browser_processes, self.browser_session.browser_profile, self)
            await asyncio.to_thread(terminate_processes, processes)
            raise

    launch._testhub_cleanup = True
    watchdog_class._launch_browser = launch


async def run_agent(agent, should_stop=None, **kwargs):
    """SDK 收尾（例如 GIF 保存）失败时仍关闭浏览器，并回收残留进程。"""
    session = agent.browser_session
    profile = session.browser_profile
    cancel_requested = False
    stop_error = None

    async def watch_stop(task):
        nonlocal cancel_requested, stop_error
        try:
            while not task.done():
                requested = should_stop()
                if inspect.isawaitable(requested):
                    requested = await requested
                if requested:
                    cancel_requested = True
                    task.cancel()
                    return
                await asyncio.sleep(0.5)
        except Exception as exc:
            stop_error = exc
            task.cancel()

    task = asyncio.create_task(agent.run(**kwargs))
    watcher = asyncio.create_task(watch_stop(task)) if should_stop else None
    try:
        try:
            return await task
        except asyncio.CancelledError:
            if stop_error is not None:
                raise stop_error
            if cancel_requested:
                return agent.history
            raise
    finally:
        if watcher is not None:
            watcher.cancel()
            with suppress(asyncio.CancelledError):
                await watcher
        watchdog = getattr(session, '_local_browser_watchdog', None)
        processes = await asyncio.to_thread(browser_processes, profile, watchdog)
        try:
            await asyncio.wait_for(agent.close(), timeout=10)
        except Exception:
            logger.warning('AI 浏览器正常关闭失败，回收本次执行进程', exc_info=True)
        finally:
            # close() 可能清空 session 内部句柄，使用关闭前保留的进程身份。
            await asyncio.to_thread(terminate_processes, processes)
