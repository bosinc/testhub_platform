"""按执行 ID 启动一次 AI 浏览器任务，退出后释放 Python 模块和模型客户端。"""

import argparse
import os
import signal
import threading


def cleanup_children():
    """回收本次子树及带执行标记的脱离进程，保留当前执行器完成落库。"""
    from ..browser_processes import owned_processes, process_tree, terminate_processes

    processes = {proc.pid: proc for proc in process_tree(os.getpid())}
    marker = os.environ.get('TESTHUB_AI_EXECUTION')
    if marker:
        processes.update((proc.pid, proc) for proc in owned_processes(
            environment=('TESTHUB_AI_EXECUTION', marker)))
    processes.pop(os.getpid(), None)
    terminate_processes(list(processes.values()))


def watch_parent(parent_pid, execution_id, done):
    """队列 worker 被强杀时主动退出，避免长时间保留孤儿浏览器/AI 进程。"""
    while not done.wait(1):
        if os.getppid() == parent_pid:
            continue
        try:
            cleanup_children()
            from .execution import finish_execution

            finish_execution(execution_id, '所属队列进程已退出，AI 任务已中断。')
        finally:
            os._exit(1)


def main():
    parser = argparse.ArgumentParser(description='执行一次隔离的 AI 浏览器任务')
    parser.add_argument('execution_id', type=int)
    parser.add_argument('--parent-pid', type=int, required=True)
    parser.add_argument('--no-gif', action='store_true')
    options = parser.parse_args()
    done = threading.Event()

    def interrupted(signum, frame):
        # Supervisor 的 TERM 也走收尾路径，不能留下 browser-use 创建的子进程。
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, interrupted)
    # 在 Django/SDK 初始化之前监测父进程，启动阶段也不能留下孤儿。
    threading.Thread(target=watch_parent, args=(options.parent_pid, options.execution_id, done), daemon=True).start()
    initialized = False
    try:
        os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'backend.settings')
        import django

        django.setup()
        initialized = True
        from .execution import execute_in_child

        execute_in_child(options.execution_id, enable_gif=not options.no_gif)
    finally:
        done.set()
        cleanup_children()
        if initialized:
            from .execution import finish_execution

            finish_execution(options.execution_id, 'AI 执行进程中断，已回收浏览器资源。')


if __name__ == '__main__':
    main()
