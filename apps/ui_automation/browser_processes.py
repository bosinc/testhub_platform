"""按本次执行的标记或已知父进程回收浏览器子进程。"""

import logging
import time

import psutil

logger = logging.getLogger(__name__)


def process_tree(pid):
    processes = []
    try:
        process = psutil.Process(pid)
        processes.append(process)
        processes.extend(process.children(recursive=True))
    except (psutil.Error, OSError):
        # 枚举权限受限时仍保留已知父进程，不能阻止调用方继续正常关闭。
        logger.warning('无法完整读取 UI 进程树 pid=%s', pid, exc_info=True)
    return processes


def owned_processes(*, environment=None, argument=None):
    """精确匹配每次执行的标记，浏览器脱离父进程后仍可定位。"""
    processes = {}
    try:
        for process in psutil.process_iter():
            try:
                if environment and process.environ().get(environment[0]) != environment[1]:
                    continue
                if argument and argument not in process.cmdline():
                    continue
                if environment or argument:
                    processes[process.pid] = process
                    processes.update((child.pid, child) for child in process.children(recursive=True))
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
    except (psutil.Error, OSError):
        logger.warning('无法完整枚举 UI 执行进程', exc_info=True)
    return list(processes.values())


def terminate_processes(processes):
    """先发送 TERM，再强制终止仍存活的进程，保留原调用方的 wait/reap 权限。"""
    def running(process):
        try:
            return process.is_running() and process.status() != psutil.STATUS_ZOMBIE
        except psutil.NoSuchProcess:
            return False
        except psutil.AccessDenied:
            return True

    for method in ('terminate', 'kill'):
        processes = [process for process in processes if running(process)]
        if not processes:
            return
        for process in processes:
            try:
                getattr(process, method)()
            except psutil.NoSuchProcess:
                pass
            except psutil.AccessDenied:
                logger.warning('无法终止本次 UI 执行进程 pid=%s', process.pid)
        deadline = time.monotonic() + 1
        while processes and time.monotonic() < deadline:
            processes = [process for process in processes if running(process)]
            if processes:
                time.sleep(0.05)
    if processes:
        logger.warning('UI 执行进程终止后仍存活 pids=%s', [process.pid for process in processes])
