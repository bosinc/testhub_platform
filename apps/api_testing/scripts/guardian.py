"""Independent POSIX guardian: owns the slot until the worker has exited."""

import fcntl
import json
import os
from pathlib import Path
import selectors
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from contract import (  # noqa: E402
    INPUT_LIMIT, LOG_LIMIT, RESULT_LIMIT, decode, encode, failure,
)
from processes import identity, private_directory, save_identity  # noqa: E402
import psutil  # noqa: E402


class Stopped(Exception):
    def __init__(self, result):
        self.result = result


def main():
    # Recovery may remove a startup directory after its host dies. A late
    # guardian must never recreate it and leave an unowned empty directory.
    directory = private_directory(sys.argv[1], create=False)
    payload = decode(sys.stdin.buffer.readline(INPUT_LIMIT + 2).rstrip(b'\n'))
    config = payload.pop('_runtime')
    started = time.monotonic()
    deadline = config['deadline']
    slot = None
    worker = None
    result_read = None
    result_write = None
    selector = selectors.DefaultSelector()
    selector.register(sys.stdin.fileno(), selectors.EVENT_READ, 'host')
    result = None
    peak_rss = 0
    worker_started = None
    worker_ready = None
    worker_finished = None
    output = bytearray()
    protocol = bytearray()
    truncated = False

    def startup_check():
        if selector.select(timeout=0):
            raise Stopped(failure('SCRIPT_CANCELLED', 'Host disconnected', status='CANCELLED'))
        if time.monotonic() >= deadline:
            raise Stopped(failure('SCRIPT_TIMEOUT', 'Stage deadline exceeded'))

    try:
        while slot is None:
            if selector.select(timeout=0):
                result = failure('SCRIPT_CANCELLED', 'Host disconnected', status='CANCELLED')
                break
            now = time.monotonic()
            if now >= deadline:
                result = failure('SCRIPT_TIMEOUT', 'Stage deadline exceeded')
                break
            if now - started >= config['queue_timeout']:
                result = failure('SCRIPT_QUEUE_TIMEOUT', 'No worker slot available')
                break
            for index in range(config['concurrency']):
                candidate = open(directory.parent / f'slot-{index}.lock', 'a+b')
                try:
                    fcntl.flock(candidate, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    slot = candidate
                    break
                except BlockingIOError:
                    candidate.close()
            if slot is None:
                time.sleep(0.02)
        if slot is not None:
            startup_check()
            # The host rechecks current authorization after queueing, before
            # the worker can receive source or execute any user instruction.
            sys.stdout.buffer.write(b'{"ready":true}\n')
            sys.stdout.buffer.flush()
            while not selector.select(timeout=0.02):
                if time.monotonic() >= deadline:
                    raise Stopped(failure('SCRIPT_TIMEOUT', 'Authorization handshake timed out'))
            if os.read(sys.stdin.fileno(), 1) != b'1':
                raise Stopped(failure('SCRIPT_CANCELLED', 'Host disconnected', status='CANCELLED'))
            # Publish the guardian before starting a worker, so recovery cannot
            # mistake an in-flight startup for an abandoned empty directory.
            with open(directory.parent / 'recovery.lock', 'a+b') as recovery_lock:
                fcntl.flock(recovery_lock, fcntl.LOCK_EX)
                startup_check()
                private_directory(directory, create=False)
                save_identity(directory, {'guardian': identity(os.getpid()), 'worker': None})
            result_read, result_write = os.pipe()
            worker_started = time.monotonic()
            worker_args = [str(result_write), str(slot.fileno()), str(directory)]
            entry = 'worker.py'
            if config.get('isolated_root'):
                entry = 'isolate.py'
                worker_args.extend((config['isolated_root'], str(config['rss_limit']), str(os.getpid())))
            worker = subprocess.Popen(
                [config['executable'], '-I', str(Path(__file__).with_name(entry)), *worker_args],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                pass_fds=(result_write, slot.fileno()), cwd=directory,
                env={'LANG': 'C.UTF-8', 'PYTHONIOENCODING': 'utf-8'},
            )
            os.close(result_write)
            result_write = None
            # Input is withheld until identity is durable. If we die earlier,
            # stdin EOF makes the new worker exit without running user code.
            registration = directory / 'worker.json'
            while not registration.exists():
                startup_check()
                if worker.poll() is not None:
                    raise Stopped(failure('SCRIPT_RUNTIME_UNAVAILABLE', 'Worker failed before registration'))
                time.sleep(0.005)
            worker_record = json.loads(registration.read_text(encoding='utf-8'))
            save_identity(directory, {'guardian': identity(os.getpid()), 'worker': worker_record})
            script_pid = worker_record['script_pid'] if config.get('isolated_root') else worker.pid
            try:
                script_process = psutil.Process(script_pid)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                script_process = None
            worker_ready = time.monotonic()
            startup_check()
            worker.stdin.write(encode(payload))
            startup_check()
            worker.stdin.close()
            selector.register(result_read, selectors.EVENT_READ, 'result')
            selector.register(worker.stdout, selectors.EVENT_READ, 'output')
            while True:
                now = time.monotonic()
                if now >= deadline:
                    result = failure('SCRIPT_TIMEOUT', 'Stage deadline exceeded')
                    break
                if script_process is not None:
                    try:
                        if script_process.is_running():
                            peak_rss = max(peak_rss, script_process.memory_info().rss)
                        else:
                            script_process = None
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        # The script can exit between the liveness check and the sample.
                        script_process = None
                if peak_rss > config['rss_limit']:
                    result = failure('SCRIPT_MEMORY_LIMIT', 'Worker RSS limit exceeded')
                    break
                for selected, _ in selector.select(timeout=0.02):
                    if selected.data == 'host':
                        result = failure('SCRIPT_CANCELLED', 'Host disconnected', status='CANCELLED')
                        break
                    data = os.read(selected.fd, 8192)
                    if not data:
                        selector.unregister(selected.fileobj)
                    elif selected.data == 'result':
                        protocol.extend(data)
                        if len(protocol) > RESULT_LIMIT:
                            result = failure('SCRIPT_RESULT_TOO_LARGE', 'Worker result exceeds limit')
                            break
                    else:
                        available = max(0, LOG_LIMIT - len(output))
                        output.extend(data[:available])
                        truncated |= len(data) > available
                if result is not None:
                    break
                if worker.poll() is not None and len(selector.get_map()) == 1:
                    if config.get('isolated_root') and worker.returncode == 78:
                        result = failure('SCRIPT_RUNTIME_UNAVAILABLE', 'Cannot start an isolated script worker')
                    elif worker.returncode != 0 or not protocol:
                        result = failure('SCRIPT_RUNTIME_ERROR', 'Worker exited without a complete result')
                    else:
                        try:
                            result = decode(protocol, RESULT_LIMIT)
                        except ValueError as exc:
                            result = failure('SCRIPT_PROTOCOL_ERROR', str(exc))
                    break
    except Stopped as exc:
        result = exc.result
    finally:
        if worker is not None:
            if worker.poll() is None:
                worker.kill()
            worker.wait(timeout=5)
            worker_finished = time.monotonic()
            worker.stdout.close()
            if not worker.stdin.closed:
                worker.stdin.close()
        for descriptor in (result_read, result_write):
            if descriptor is not None:
                os.close(descriptor)
        selector.close()
        # Do not LOCK_UN: inherited descriptors must retain the lock if a
        # guardian crashes. Closing after wait also releases it on success.
        if slot is not None:
            slot.close()
    result['execution_key'] = payload['execution_key']
    lines = output.decode('utf-8', errors='replace').splitlines()
    result['logs'] = lines[:200]
    result['truncated'] = truncated or len(lines) > 200
    result['worker_peak_rss'] = peak_rss
    result['worker_started_at'] = worker_started
    result['worker_finished_at'] = worker_finished
    if worker_ready is not None:
        # Registration marks the point at which the guardian can send input.
        result['worker_startup_ms'] = (worker_ready - worker_started) * 1000
    result['guardian_duration_ms'] = (time.monotonic() - started) * 1000
    try:
        data = encode(result, RESULT_LIMIT)
    except ValueError:
        result = failure('SCRIPT_RESULT_TOO_LARGE', 'Result with logs exceeds limit')
        result['execution_key'] = payload['execution_key']
        data = encode(result, RESULT_LIMIT)
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()


if __name__ == '__main__':
    main()
