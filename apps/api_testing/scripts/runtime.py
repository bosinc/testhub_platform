"""Process host runner; returns bounded JSON without applying business changes.

Django authorization and atomic scope replay live in scripting.
"""

try:
    import fcntl
except ImportError:  # Keep HTTP-only installations importable on other hosts.
    fcntl = None
import json
import logging
import os
from pathlib import Path
import selectors
import shutil
import subprocess
import sys
import threading
import time
from uuid import uuid4

from .contract import INPUT_LIMIT, RESULT_LIMIT, decode, encode, failure
from .processes import identity, private_directory, recover_invocation, save_identity

LINUX_SCRIPT_ROOT = '/opt/testhub-script-root'

logger = logging.getLogger(__name__)


def _check_isolated_root(root):
    info = root.stat()
    if (root == Path('/') or info.st_uid != 0 or info.st_mode & 0o222
            or not all((root / 'worker' / name).is_file()
                       for name in ('worker.py', 'context.py', 'contract.py', 'script-seccomp.so'))
            or not os.access(root / 'usr/local/bin/python3', os.X_OK)):
        raise ValueError('Isolated script filesystem is incomplete or writable')


class ScriptProcessRuntime:
    def __init__(self, state_dir, *, concurrency=4, executable=sys.executable,
                 rss_limit=256 * 1024 * 1024, isolated_root=None,
                 stage_timeout=3, queue_timeout=2):
        if isolated_root is not None:
            if sys.platform != 'linux' or os.geteuid() != 0:
                raise ValueError('Isolated scripts require the Linux TestHub image')
            root = Path(isolated_root).resolve(strict=True)
            _check_isolated_root(root)
            isolated_root = str(root)
        elif fcntl is None or os.name != 'posix' or os.geteuid() == 0:
            raise ValueError('Python runtime requires a non-root POSIX service identity')
        if type(concurrency) is not int or not 1 <= concurrency <= 32:
            raise ValueError('Invalid concurrency')
        self.state_dir = private_directory(state_dir)
        self.concurrency = concurrency
        self.executable = str(Path(executable).absolute())
        self.rss_limit = rss_limit
        self.isolated_root = isolated_root
        self.stage_timeout = stage_timeout
        self.queue_timeout = queue_timeout
        # Hosts sharing a state directory must agree on the slot count and the
        # isolation boundary. The interpreter is deliberately not recorded: each
        # host may use its own virtualenv without invalidating the shared budget.
        with open(self.state_dir / 'config.lock', 'a+b') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            config = self.state_dir / 'config.json'
            expected = {'concurrency': concurrency}
            if isolated_root is not None:
                expected['isolated_root'] = isolated_root
            try:
                actual = json.loads(config.read_text(encoding='utf-8'))
            except (OSError, ValueError, UnicodeError):
                actual = None
            if actual != expected:
                # A changed slot count only affects throughput, not correctness:
                # slot files are created on demand and never contain state. Rewrite
                # instead of making every scripted request fail until a manual fix.
                if actual is not None:
                    logger.warning('脚本运行器共享配置已更新 (pid=%s): %s -> %s',
                                   os.getpid(), actual, expected)
                pending = config.with_suffix('.tmp')
                pending.write_text(json.dumps(expected), encoding='utf-8')
                pending.replace(config)

    def check_available(self):
        """Recheck deployment files for a cached runtime before a request can send."""
        private_directory(self.state_dir, create=False)
        if not os.access(self.executable, os.X_OK):
            raise ValueError('Script runtime interpreter is unavailable')
        if self.isolated_root is not None:
            _check_isolated_root(Path(self.isolated_root))

    def recover(self):
        return sum(recover_invocation(path) for path in self.state_dir.glob('run-*')
                   if path.is_dir())

    def run(self, source, *, stage='script', variables=None, environment=None,
            inputs=None, request=None, response=None, timeout=None, queue_timeout=None,
            deadline=None, cancel_check=None, authorize=None, metadata=None,
            scope_snapshot=None, reserved_names=()):
        timeout = self.stage_timeout if timeout is None else timeout
        queue_timeout = self.queue_timeout if queue_timeout is None else queue_timeout
        started = time.monotonic()
        deadline = min(deadline or float('inf'), started + timeout)
        if not source.strip():
            return {'status': 'SKIPPED', 'journal': [], 'request_mutations': [], 'logs': []}
        if authorize:
            authorize()
        if cancel_check and cancel_check():
            return failure('SCRIPT_CANCELLED', 'Cancelled before launch', status='CANCELLED')
        if time.monotonic() >= deadline:
            return failure('SCRIPT_TIMEOUT', 'Deadline exceeded before launch')
        # Reuse the initialized runtime, but still verify the state directory before each launch.
        try:
            state_dir = private_directory(self.state_dir, create=False)
        except (OSError, ValueError):
            return failure('SCRIPT_RUNTIME_UNAVAILABLE', 'Script runtime state directory is unavailable')
        key = uuid4().hex
        directory = private_directory(state_dir / f'run-{key}')
        save_identity(directory, identity(os.getpid()), 'owner.json')
        payload = {
            'protocol_version': 1, 'execution_key': key, 'source': source,
            'stage': stage, 'variables': variables or {}, 'environment': environment or {},
            'inputs': inputs or {}, 'request': request, 'response': response,
            'metadata': metadata or {}, 'scope_snapshot': scope_snapshot or {},
            'reserved_names': list(reserved_names),
            '_runtime': {'deadline': deadline, 'concurrency': self.concurrency,
                         'queue_timeout': queue_timeout, 'executable': self.executable,
                         'rss_limit': self.rss_limit, 'isolated_root': self.isolated_root},
        }
        try:
            encoding_started = time.monotonic()
            data = encode(payload, INPUT_LIMIT) + b'\n'
            input_encoding_ms = (time.monotonic() - encoding_started) * 1000
        except ValueError:
            (directory / 'owner.json').unlink()
            directory.rmdir()
            return failure('SCRIPT_CONTEXT_TOO_LARGE', 'Invalid or oversized input')
        try:
            guardian = subprocess.Popen(
                [self.executable, '-I', str(Path(__file__).with_name('guardian.py')), str(directory)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                cwd=directory, env={'LANG': 'C.UTF-8', 'PYTHONIOENCODING': 'utf-8'},
                start_new_session=True,
            )
        except OSError as exc:
            shutil.rmtree(directory)
            return failure('SCRIPT_RUNTIME_UNAVAILABLE', str(exc))
        writing = threading.Event()

        def feed():
            try:
                guardian.stdin.write(data)
                guardian.stdin.flush()
            except (BrokenPipeError, OSError):
                pass
            finally:
                writing.set()

        writer = threading.Thread(target=feed, daemon=True)
        writer.start()
        selector = selectors.DefaultSelector()
        selector.register(guardian.stdout, selectors.EVENT_READ, 'result')
        selector.register(guardian.stderr, selectors.EVENT_READ, 'diagnostic')
        output = bytearray()
        error_output = bytearray()
        result = None
        interruption = None
        disconnected = False
        ready = False
        try:
            while selector.get_map():
                now = time.monotonic()
                if interruption is None:
                    if cancel_check and cancel_check():
                        interruption = failure('SCRIPT_CANCELLED', 'Cancelled', status='CANCELLED')
                    elif now >= deadline:
                        interruption = failure('SCRIPT_TIMEOUT', 'Stage deadline exceeded')
                if interruption and writing.is_set() and not disconnected:
                    guardian.stdin.close()
                    disconnected = True
                # A failed guardian must not leave its recorded worker behind.
                if now > deadline + 2 and guardian.poll() is None:
                    guardian.kill()
                for selected, _ in selector.select(timeout=0.02):
                    part = os.read(selected.fd, 8192)
                    if not part:
                        selector.unregister(selected.fileobj)
                    elif selected.data == 'result':
                        output.extend(part)
                        if not ready and b'\n' in output:
                            line, _, remainder = output.partition(b'\n')
                            if line != b'{"ready":true}':
                                raise ValueError('Invalid guardian ready handshake')
                            output = bytearray(remainder)
                            ready = True
                            if authorize:
                                authorize()
                            if interruption is None:
                                guardian.stdin.write(b'1')
                                guardian.stdin.flush()
                        if len(output) > RESULT_LIMIT:
                            interruption = failure('SCRIPT_PROTOCOL_ERROR', 'Oversized guardian result')
                            guardian.kill()
                    else:
                        error_output.extend(part[:max(0, 4096 - len(error_output))])
            guardian.wait(timeout=5)
            writer.join(timeout=1)
            if interruption is None and time.monotonic() >= deadline:
                interruption = failure('SCRIPT_TIMEOUT', 'Stage deadline exceeded during cleanup')
            if interruption:
                result = interruption
            elif guardian.returncode:
                result = failure('SCRIPT_RUNTIME_UNAVAILABLE', error_output.decode('utf-8', 'replace'))
            else:
                try:
                    result = decode(output, RESULT_LIMIT)
                except ValueError as exc:
                    result = failure('SCRIPT_PROTOCOL_ERROR', str(exc))
                if not isinstance(result, dict) or result.get('execution_key') != key or result.get('protocol_version') != 1:
                    result = failure('SCRIPT_PROTOCOL_ERROR', 'Result identity mismatch')
            return result
        finally:
            selector.close()
            if guardian.poll() is None:
                guardian.kill()
            guardian.wait(timeout=5)
            writer.join(timeout=1)
            for stream in (guardian.stdin, guardian.stdout, guardian.stderr):
                stream.close()
            if not recover_invocation(directory):
                # This private directory contains only this invocation's files.
                if directory.exists() and not (directory / 'identity.json').exists():
                    shutil.rmtree(directory, ignore_errors=False)
            if result is not None:
                # Preserve the worker's context/compile/execute timing before
                # replacing duration_ms with the full host stage duration.
                script_execution_ms = result.get('duration_ms')
                # Include cleanup in the measured stage duration, and never
                # return a late success after a slow recovery checkpoint.
                if time.monotonic() >= deadline and result.get('status') == 'PASSED':
                    result.clear()
                    result.update(failure('SCRIPT_TIMEOUT', 'Stage deadline exceeded during recovery'))
                elif script_execution_ms is not None:
                    result['script_execution_ms'] = script_execution_ms
                    result['input_encoding_ms'] = input_encoding_ms
                result['duration_ms'] = (time.monotonic() - started) * 1000
