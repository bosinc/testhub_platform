"""P0 real-process/loopback tests; no database or external service is involved."""

from concurrent.futures import ThreadPoolExecutor
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zlib

import psutil
import requests

from apps.api_testing.scripts.contract import (
    BODY_LIMIT, ProtocolError, decode, encode, pack_body, unpack_body,
)
from apps.api_testing.request_transport import (
    BodyDecoder, Budget, ControlledSession, HTTPPolicyError, freeze_body,
    request_snapshot, send,
)
from apps.api_testing.scripts.processes import (
    identity, matching_process, recover_invocation,
)
from apps.api_testing.scripts.runtime import LINUX_SCRIPT_ROOT, ScriptProcessRuntime

ROOT = Path(__file__).resolve().parents[3]


def eventually(predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.01)
    raise AssertionError('Condition did not become true before deadline')


def registered_workers(directory):
    records = []
    for path in Path(directory).glob('run-*/identity.json'):
        try:
            record = json.loads(path.read_text())
            if record.get('worker'):
                records.append((path, record))
        except FileNotFoundError:
            pass
    return records


def process_exited(record):
    """Poll exit without racing macOS cmdline access during zombie transition."""
    try:
        process = psutil.Process(record['pid'])
        return process.create_time() != record['created'] or process.status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return True


class ContractTests(unittest.TestCase):
    def test_binary_and_strict_values(self):
        self.assertEqual(unpack_body(pack_body('中文🙂'.encode())), '中文🙂'.encode())
        for value in ({1: 'x'}, {'bad': float('nan')}, 2 ** 53, {'x': b'x'}):
            with self.subTest(value=value), self.assertRaises(ProtocolError):
                encode(value)
        with self.assertRaises(ProtocolError):
            decode(b'{"a":1,"a":2}')
        for envelope in ({'encoding': 'base64', 'byte_length': 3, 'data': 'YQ=='},
                         {'encoding': 'base64', 'byte_length': 0, 'data': '?'},
                         {'encoding': 'base64', 'byte_length': True, 'data': 'YQ=='}):
            with self.assertRaises(ProtocolError):
                unpack_body(envelope)

    def test_encoded_body_expansion_and_user_values_keep_protocol_boundaries(self):
        body = pack_body(b'x' * BODY_LIMIT)
        self.assertEqual(unpack_body(body), b'x' * BODY_LIMIT)
        # A valid binary snapshot can still exceed the enclosing JSON budget
        # after Base64 expansion. Both boundaries must be enforced independently.
        with self.assertRaises(ProtocolError):
            encode({'body': body}, BODY_LIMIT)
        with self.assertRaises(ProtocolError):
            unpack_body({**body, 'data': body['data'] + 'AAAA'})
        user_value = {'encoding': 'base64', 'byte_length': 3, 'data': 'YWJj'}
        self.assertEqual(decode(encode({'variables': {'user': user_value}}))['variables']['user'], user_value)
        recursive = []
        recursive.append(recursive)
        with self.assertRaises(ProtocolError):
            encode(recursive)

    def test_compressed_streams_and_truncation(self):
        for encoding, compressed, expected in (
            ('gzip', gzip.compress(b'a') + gzip.compress(b'b'), b'ab'),
            ('deflate', zlib.compress(b'wrapped'), b'wrapped'),
            ('deflate', zlib.compress(b'raw')[2:-4], b'raw'),
        ):
            decoder = BodyDecoder(encoding)
            parts = []
            for byte in compressed:
                parts.extend(decoder.chunks(bytes([byte]), lambda: 2))
            decoder.finish()
            self.assertEqual(b''.join(parts), expected)
        decoder = BodyDecoder('gzip')
        list(decoder.chunks(gzip.compress(b'truncated')[:-4], lambda: 2))
        with self.assertRaises(HTTPPolicyError):
            decoder.finish()
        with self.assertRaises(HTTPPolicyError) as caught:
            BodyDecoder('br')
        self.assertEqual(caught.exception.code, 'HTTP_CONTENT_ENCODING_UNSUPPORTED')


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.runtime = ScriptProcessRuntime(self.temporary.name, concurrency=2)

    def test_assert_and_exception_preserve_only_completed_changes(self):
        for statement, status in (("assert False, 'failed'", 'FAILED'),
                                  ("raise ValueError('bad')", 'ERROR'),
                                  ('raise SystemExit(9)', 'ERROR')):
            with self.subTest(statement=statement):
                result = self.runtime.run("ctx.variables.set('before', 1)\nprint('before')\n"
                                          + statement + "\nctx.variables.set('after', 1)")
                self.assertEqual(result['status'], status)
                self.assertEqual(result['journal'], [
                    {'target': 'variables', 'op': 'set', 'name': 'before', 'value': 1}])
                self.assertEqual(result['error']['line'], 3)
                self.assertIsInstance(result['error']['column'], int)
                self.assertEqual(result['error']['traceback'][-1]['line'], 3)
                self.assertEqual(result['logs'], ['before'])

    def test_traceback_is_bounded_and_omits_source(self):
        result = self.runtime.run("def recurse(n):\n    if n: return recurse(n-1)\n    raise ValueError('stop')\nrecurse(20)")
        self.assertEqual(result['status'], 'ERROR')
        self.assertEqual(len(result['error']['traceback']), 8)
        self.assertEqual(result['error']['line'], 3)
        self.assertTrue(all(set(frame) == {'filename', 'line', 'column', 'name'}
                            for frame in result['error']['traceback']))

    def test_replace_in_matches_full_variable_scope_fallback(self):
        from apps.api_testing.scenario_variables import VariableScope
        variables = {'nested': {'local': '运行值'}, 'items': [True, None]}
        environment = {'nested': {'fallback': '环境值'}}
        scope = VariableScope(variables=variables, environment=environment)
        scope.record_output('first', {'body': {'id': 3}})
        loop = {'index': 2, 'item': 'loop-value'}
        scope.loop_stack.append(loop)
        templates = ['{{vars.nested.local}} / {{nested.fallback}}', '{{items[0]}}/{{items[1]}}',
                     '{{nested}}', r'\{{nested.local}}', '{{steps.first.body.id}} / {{loop.index}}']
        expected = [scope.render_text(template) for template in templates]
        result = self.runtime.run("ctx.variables.set('rendered', [ctx.variables.replace_in(t) for t in ctx.inputs['templates']])",
            variables=variables, environment=environment, inputs={'templates': templates},
            scope_snapshot={'steps': scope.outputs, 'loop': loop})
        self.assertEqual(result['status'], 'PASSED', result)
        self.assertEqual(result['journal'][0]['value'], expected)

    def test_copied_variables_and_fresh_globals(self):
        result = self.runtime.run("item=ctx.variables.get('a'); item['x']=2\n"
                                  "assert ctx.variables.get('a')['x']==1\n"
                                  "ctx.variables.set('a', item)", variables={'a': {'x': 1}})
        self.assertEqual(result['status'], 'PASSED')
        self.assertEqual(result['journal'][0]['value'], {'x': 2})
        self.assertEqual(self.runtime.run("assert 'item' not in globals()")['status'], 'PASSED')

    def test_timeout_cancel_crash_and_output_flood_recover(self):
        result = self.runtime.run("ctx.variables.set('lost', 1)\nwhile True: pass", timeout=0.3)
        self.assertEqual(result['error']['code'], 'SCRIPT_TIMEOUT')
        self.assertEqual(result['journal'], [])
        started = time.monotonic()
        result = self.runtime.run('while True: pass', cancel_check=lambda: time.monotonic() - started > 0.2)
        self.assertEqual(result['status'], 'CANCELLED')
        # Reflection deliberately bypasses the API import list to exercise a
        # trusted-script crash; the list is not claimed to be an OS sandbox.
        result = self.runtime.run("import uuid\nuuid.os._exit(7)")
        self.assertEqual(result['status'], 'ERROR')
        self.assertTrue(result['partial_result_lost'])
        result = self.runtime.run("for i in range(10000): print('x'*100)")
        self.assertEqual(result['status'], 'PASSED')
        self.assertTrue(result['truncated'])
        self.assertLessEqual(len(result['logs']), 200)
        self.assertEqual(self.runtime.run('assert True')['status'], 'PASSED')
        self.assertEqual(list(Path(self.temporary.name).glob('run-*')), [])

    def test_optimized_worker_is_rejected(self):
        from apps.api_testing.scripts import worker
        read_fd, write_fd = os.pipe()
        with open(Path(self.temporary.name) / 'test.lock', 'a+b') as lock:
            child = subprocess.Popen(
                [sys.executable, '-I', '-O', worker.__file__, str(write_fd), str(lock.fileno())],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                pass_fds=(write_fd, lock.fileno()),
            )
            os.close(write_fd)
            child.communicate(encode({'source': 'assert False', 'stage': 'script', 'execution_key': 'test'}), timeout=5)
            result = decode(os.read(read_fd, 8192))
            os.close(read_fd)
        self.assertEqual(result['error']['code'], 'SCRIPT_RUNTIME_UNAVAILABLE')

    def test_queue_capacity_and_queue_cancellation(self):
        source = 'sum(i*i for i in range(12000000))'
        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs = [pool.submit(self.runtime.run, source, timeout=5) for _ in range(2)]
            eventually(lambda: len(registered_workers(self.temporary.name)) == 2)
            result = self.runtime.run('pass', timeout=3, queue_timeout=0.05)
            self.assertEqual(result['error']['code'], 'SCRIPT_QUEUE_TIMEOUT')
            start = time.monotonic()
            result = self.runtime.run('pass', cancel_check=lambda: time.monotonic() - start > 0.1)
            self.assertEqual(result['status'], 'CANCELLED')
            for job in jobs:
                self.assertEqual(job.result()['status'], 'PASSED')

    def test_rss_limit_and_bad_directory(self):
        runtime = ScriptProcessRuntime(self.temporary.name, concurrency=2, rss_limit=48 * 1024 * 1024)
        result = runtime.run("data=bytearray(80*1024*1024)\nwhile True: pass")
        self.assertEqual(result['error']['code'], 'SCRIPT_MEMORY_LIMIT')
        os.chmod(self.temporary.name, 0o755)
        try:
            self.assertEqual(runtime.run('pass')['error']['code'], 'SCRIPT_RUNTIME_UNAVAILABLE')
            with self.assertRaises(ValueError):
                ScriptProcessRuntime(self.temporary.name, concurrency=2)
        finally:
            os.chmod(self.temporary.name, 0o700)

    def test_host_death_and_guardian_death(self):
        code = (
            'from apps.api_testing.scripts.runtime import ScriptProcessRuntime; '
            'import sys; ScriptProcessRuntime(sys.argv[1], concurrency=2).run("while True: pass", timeout=20)'
        )
        for kill_guardian in (False, True):
            with self.subTest(kill_guardian=kill_guardian):
                host = subprocess.Popen([sys.executable, '-c', code, self.temporary.name], cwd=ROOT)
                try:
                    path, record = eventually(lambda: next(iter(registered_workers(self.temporary.name)), None))
                    if kill_guardian:
                        guardian = matching_process(record['guardian'])
                        self.assertIsNotNone(guardian)
                        guardian.kill()
                    host.kill()
                    host.wait(timeout=5)
                    if not kill_guardian:
                        eventually(lambda: process_exited(record['worker']))
                        eventually(lambda: process_exited(record['guardian']))
                    else:
                        eventually(lambda: process_exited(record['guardian']))
                    self.assertTrue(recover_invocation(path.parent))
                    self.assertIsNone(matching_process(record['worker']))
                    self.assertEqual(self.runtime.run('pass')['status'], 'PASSED')
                finally:
                    if host.poll() is None:
                        host.kill()
                    host.wait(timeout=5)

    def test_pid_identity_mismatch_does_not_match_current_process(self):
        record = identity(os.getpid())
        record['created'] -= 1
        self.assertIsNone(matching_process(record))

    def test_six_hosts_share_two_slots(self):
        code = (
            'from apps.api_testing.scripts.runtime import ScriptProcessRuntime; '
            'import json,sys; print(json.dumps(ScriptProcessRuntime(sys.argv[1], concurrency=2).run('
            '"sum(i*i for i in range(6000000))", timeout=10, queue_timeout=8)))'
        )
        hosts = [subprocess.Popen([sys.executable, '-c', code, self.temporary.name],
                                  cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(6)]
        results = []
        try:
            for host in hosts:
                output, error = host.communicate(timeout=15)
                self.assertEqual(host.returncode, 0, error)
                results.append(json.loads(output))
        finally:
            for host in hosts:
                if host.poll() is None:
                    host.kill()
                host.wait(timeout=5)
                host.stdout.close()
                host.stderr.close()
        events = []
        for result in results:
            self.assertEqual(result['status'], 'PASSED', result)
            events.extend([(result['worker_started_at'], 1), (result['worker_finished_at'], -1)])
        active = peak = 0
        for _, change in sorted(events):
            active += change
            peak = max(active, peak)
        self.assertEqual(peak, 2)
        self.assertEqual(active, 0)

    def test_guardian_death_keeps_slot_until_worker_exit(self):
        with tempfile.TemporaryDirectory() as state:
            runtime = ScriptProcessRuntime(state, concurrency=1)
            code = (
                'from apps.api_testing.scripts.runtime import ScriptProcessRuntime; '
                'import sys; ScriptProcessRuntime(sys.argv[1], concurrency=1).run("while True: pass", timeout=20)'
            )
            host = subprocess.Popen([sys.executable, '-c', code, state], cwd=ROOT)
            record = None
            try:
                path, record = eventually(lambda: next(iter(registered_workers(state)), None))
                eventually(lambda: sum(psutil.Process(record['worker']['pid']).cpu_times()[:2]) > 0.15)
                # Stop the host before killing the guardian, preventing the
                # host's normal finally/recovery from racing this observation.
                os.kill(host.pid, signal.SIGSTOP)
                matching_process(record['guardian']).kill()
                eventually(lambda: process_exited(record['guardian']))
                self.assertIsNotNone(matching_process(record['worker']))
                result = runtime.run('pass', queue_timeout=0.1)
                self.assertEqual(result['error']['code'], 'SCRIPT_QUEUE_TIMEOUT')
                host.kill()
                host.wait(timeout=5)
                self.assertTrue(recover_invocation(path.parent))
                self.assertEqual(runtime.run('pass')['status'], 'PASSED')
            finally:
                if host.poll() is None:
                    host.kill()
                host.wait(timeout=5)
                if record and matching_process(record['worker']):
                    matching_process(record['worker']).kill()

    def test_host_death_during_startup_and_missing_interpreter(self):
        code = (
            'from apps.api_testing.scripts.runtime import ScriptProcessRuntime; '
            'import sys; ScriptProcessRuntime(sys.argv[1], concurrency=2).run("while True: pass", timeout=.5)'
        )
        for _ in range(3):
            host = subprocess.Popen([sys.executable, '-c', code, self.temporary.name], cwd=ROOT)
            try:
                eventually(lambda: list(Path(self.temporary.name).glob('run-*/owner.json')))
                host.kill()
                host.wait(timeout=5)
                # Give an already-spawned guardian its bounded chance to reap.
                def clean():
                    self.runtime.recover()
                    return not list(Path(self.temporary.name).glob('run-*'))
                eventually(clean)
            finally:
                if host.poll() is None:
                    host.kill()
                host.wait(timeout=5)
        with tempfile.TemporaryDirectory() as state:
            runtime = ScriptProcessRuntime(state, executable='/nonexistent/testhub-python')
            self.assertEqual(runtime.run('pass')['error']['code'], 'SCRIPT_RUNTIME_UNAVAILABLE')
            self.assertEqual(list(Path(state).glob('run-*')), [])


@unittest.skipUnless(sys.platform == 'linux' and os.geteuid() == 0 and Path(LINUX_SCRIPT_ROOT).is_dir(),
                     'Requires the isolated Linux TestHub image')
class IsolatedRuntimeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.runtime = ScriptProcessRuntime(temporary.name, concurrency=1, isolated_root=LINUX_SCRIPT_ROOT)

    def test_rss_includes_memory_held_by_the_script_child(self):
        # Hold touched pages across several guardian samples. The launcher never allocates this buffer.
        result = self.runtime.run(
            'import datetime\n'
            'buffer = b"x" * (48 * 1024 * 1024)\n'
            'until = datetime.datetime.now() + datetime.timedelta(milliseconds=350)\n'
            'while datetime.datetime.now() < until: pass\n'
            'assert len(buffer) == 48 * 1024 * 1024', timeout=5)
        self.assertEqual(result['status'], 'PASSED', result)
        self.assertGreaterEqual(result['worker_peak_rss'], 48 * 1024 * 1024)

    def test_cancellation_releases_the_shared_slot(self):
        cancel = threading.Event()
        with ThreadPoolExecutor(max_workers=1) as pool:
            active = pool.submit(self.runtime.run, 'while True: pass', timeout=10, cancel_check=cancel.is_set)
            try:
                eventually(lambda: registered_workers(self.runtime.state_dir))
                queued = self.runtime.run('pass', queue_timeout=0.1)
                self.assertEqual(queued['error']['code'], 'SCRIPT_QUEUE_TIMEOUT')
            finally:
                cancel.set()
            self.assertEqual(active.result(timeout=5)['status'], 'CANCELLED')
        self.assertEqual(self.runtime.run('pass')['status'], 'PASSED')
        self.assertEqual(list(self.runtime.state_dir.glob('run-*')), [])

    def test_host_exit_reaps_launcher_and_script(self):
        code = (
            'from apps.api_testing.scripts.runtime import LINUX_SCRIPT_ROOT, ScriptProcessRuntime; '
            'import sys; ScriptProcessRuntime(sys.argv[1], concurrency=1, isolated_root=LINUX_SCRIPT_ROOT)'
            '.run("while True: pass", timeout=20)'
        )
        with subprocess.Popen([sys.executable, '-c', code, self.runtime.state_dir], cwd=ROOT) as host:
            try:
                path, record = eventually(lambda: next(iter(registered_workers(self.runtime.state_dir)), None))
                script = psutil.Process(record['worker']['script_pid'])
                script_record = {'pid': script.pid, 'created': script.create_time()}
                # Wait for the script to be running before killing its application host.
                eventually(lambda: sum(script.cpu_times()[:2]) > 0.1)
                host.kill()
                host.wait(timeout=5)
                for identity_record in (script_record, record['worker'], record['guardian']):
                    eventually(lambda: process_exited(identity_record))
                self.assertTrue(recover_invocation(path.parent))
                self.assertEqual(self.runtime.run('pass')['status'], 'PASSED')
            finally:
                if host.poll() is None:
                    host.kill()
                host.wait(timeout=5)


class FixtureHandler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def do_POST(self):
        self.do_GET()

    def do_HEAD(self):
        self.send_response(200)
        self.send_header('Content-Length', '999999999')
        self.end_headers()

    def do_GET(self):
        with self.server.lock:
            self.server.paths.append(self.path)
        request_body = self.rfile.read(int(self.headers.get('Content-Length', '0')))
        path = self.path.split('?')[0]
        redirect = path.startswith('/redirect')
        self.send_response((307 if path == '/redirect307' else 302) if redirect else 200)
        if redirect:
            self.send_header('Location', '/echo' if path in ('/redirect307', '/redirect302') else '/target')
            self.send_header('Set-Cookie', 'session=fixture; Path=/')
        if path.endswith('gzip'):
            body = gzip.compress(b'x' * (2 * 1024 * 1024))
            self.send_header('Content-Encoding', 'gzip')
        elif path.endswith('raw-deflate'):
            body = zlib.compress(b'raw deflate')[2:-4]
            self.send_header('Content-Encoding', 'deflate')
        elif path.endswith('deflate'):
            body = zlib.compress(b'normal deflate')
            self.send_header('Content-Encoding', 'deflate')
        elif path.endswith('large'):
            body = b'x' * 65536
        elif path.endswith('drip'):
            body = b'x' * 100
        elif path == '/echo':
            body = json.dumps({'body_hex': request_body.hex(), 'path': self.path,
                               'headers': dict(self.headers), 'method': self.command}).encode()
        else:
            body = json.dumps({'cookie': self.headers.get('Cookie')}).encode()
        # Deliberately use connection-close framing for limit tests, so a
        # Content-Length preflight cannot substitute for actual byte counting.
        if path.endswith(('large', 'gzip', 'drip')):
            self.send_header('Connection', 'close')
            self.close_connection = True
        else:
            self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        try:
            if path.endswith('drip'):
                for byte in body:
                    self.wfile.write(bytes([byte]))
                    self.wfile.flush()
                    time.sleep(0.02)
            else:
                self.wfile.write(body)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass


class HTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), FixtureHandler)
        cls.server.daemon_threads = True
        cls.server.paths = []
        cls.server.lock = threading.Lock()
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def setUp(self):
        self.session = ControlledSession()
        self.session.trust_env = False
        self.addCleanup(self.session.close)
        with self.server.lock:
            self.server.paths.clear()

    def request(self, path, **kwargs):
        return freeze_body(self.session.prepare_request(requests.Request('GET', self.base + path, **kwargs)))

    def test_post_request_snapshot_matches_real_bytes_and_content_length(self):
        with tempfile.TemporaryDirectory() as state:
            runtime = ScriptProcessRuntime(state)
            variants = [({'data': '中文🙂'}, 'raw'), ({'json': {'中文': '🙂'}}, 'json'),
                        ({'data': ''}, 'raw'), ({'files': {'file': ('x.txt', b'file-data')}}, 'form-data')]
            for kwargs, kind in variants:
                with self.subTest(kind=kind, kwargs=kwargs):
                    prepared = freeze_body(self.session.prepare_request(requests.Request(
                        'POST', self.base + '/echo', params=[('q', '中文'), ('q', '🙂')], **kwargs)))
                    actual = send(self.session, prepared, budget=Budget(time.monotonic() + 3))['response'].json()
                    source = (
                        "assert ctx.request.body_bytes.hex() == ctx.inputs['body_hex']\n"
                        "assert ctx.request.headers.get('content-length') == ctx.inputs['headers']['Content-Length']\n"
                        "assert int(ctx.request.headers.get('content-length')) == len(ctx.request.body_bytes)"
                    )
                    result = runtime.run(source, stage='post_request', request=request_snapshot(prepared, kind), inputs=actual)
                    self.assertEqual(result['status'], 'PASSED', result)
                    self.assertEqual(actual['path'], prepared.path_url)

    def test_redirect_body_limits_for_both_follow_modes(self):
        for follow in (False, True):
            for path in ('/large', '/gzip', '/redirect-large', '/redirect-gzip'):
                with self.subTest(follow=follow, path=path):
                    budget = Budget(time.monotonic() + 3, wire_limit=16384, decoded_limit=16384)
                    with self.assertRaises(HTTPPolicyError) as caught:
                        send(self.session, self.request(path), budget=budget, follow_redirects=follow)
                    self.assertEqual(caught.exception.code, 'HTTP_RESPONSE_TOO_LARGE')
                    self.assertLessEqual(caught.exception.decoded_bytes, 16385)
                    self.assertNotIn('/target', self.server.paths)
        self.assertEqual(send(self.session, self.request('/target'), budget=Budget(time.monotonic() + 3))['response'].status_code, 200)

    def test_drip_deadline_and_cancel_for_both_follow_modes(self):
        for follow in (False, True):
            for path in ('/drip', '/redirect-drip'):
                with self.subTest(follow=follow, path=path):
                    started = time.monotonic()
                    with self.assertRaises(HTTPPolicyError) as caught:
                        send(self.session, self.request(path), budget=Budget(started + 0.2),
                             follow_redirects=follow, timeout=(1, 1))
                    self.assertEqual(caught.exception.code, 'EXECUTION_TIMEOUT')
                    self.assertLess(time.monotonic() - started, 0.8)
                    self.assertNotIn('/target', self.server.paths)
        started = time.monotonic()
        with self.assertRaises(HTTPPolicyError) as caught:
            send(self.session, self.request('/drip'), budget=Budget(
                started + 3, cancel_check=lambda: time.monotonic() - started > 0.1))
        self.assertEqual(caught.exception.code, 'EXECUTION_CANCELLED')

    def test_redirect_cookie_cumulative_limit_and_no_follow(self):
        result = send(self.session, self.request('/redirect'), budget=Budget(time.monotonic() + 3))
        self.assertEqual(result['response'].json()['cookie'], 'session=fixture')
        self.assertEqual(len(result['response'].history), 1)
        self.assertEqual(result['first_request'].url, self.base + '/redirect')
        with self.server.lock:
            self.server.paths.clear()
        result = send(self.session, self.request('/redirect'), budget=Budget(time.monotonic() + 3), follow_redirects=False)
        self.assertEqual(result['response'].status_code, 302)
        self.assertNotIn('/target', self.server.paths)
        with self.assertRaises(HTTPPolicyError) as caught:
            send(self.session, self.request('/redirect'), budget=Budget(time.monotonic() + 3, decoded_limit=30))
        self.assertEqual(caught.exception.code, 'HTTP_RESPONSE_TOO_LARGE')

    def test_normal_deflate_and_head(self):
        for path in ('/deflate', '/raw-deflate'):
            response = send(self.session, self.request(path), budget=Budget(time.monotonic() + 3))['response']
            self.assertIn(b'deflate', response.content)
        prepared = self.session.prepare_request(requests.Request('HEAD', self.base + '/head'))
        response = send(self.session, prepared, budget=Budget(time.monotonic() + 3))['response']
        self.assertEqual(response.content, b'')

    def test_redirect_methods_and_prepared_body(self):
        for path, method, data in (('/redirect302', 'GET', b''), ('/redirect307', 'POST', '中文🙂'.encode())):
            prepared = freeze_body(self.session.prepare_request(requests.Request(
                'POST', self.base + path, data='中文🙂')))
            original = prepared.body
            result = send(self.session, prepared, budget=Budget(time.monotonic() + 3))
            echo = result['response'].json()
            self.assertEqual(echo['method'], method)
            self.assertEqual(echo['body_hex'], data.hex())
            self.assertEqual(result['first_request'].body, original)

    def test_connection_retries_stop_at_budget_and_do_not_retry_post(self):
        class CountingSession(ControlledSession):
            def __init__(self):
                super().__init__()
                self.attempts = 0
                self.trust_env = False

            def send(self, *args, **kwargs):
                self.attempts += 1
                return super().send(*args, **kwargs)

        # A bound, non-listening socket reserves a local port. macOS can time
        # out instead of refusing immediately, so bound each connect attempt.
        with socket.socket() as port:
            port.bind(('127.0.0.1', 0))
            url = f'http://127.0.0.1:{port.getsockname()[1]}/'
            for method, budget_seconds, attempts, error in (
                ('GET', 3, 3, requests.ConnectionError),
                ('POST', 3, 1, requests.ConnectionError),
                ('GET', .1, 2, HTTPPolicyError),
            ):
                with self.subTest(method=method, budget=budget_seconds), CountingSession() as session:
                    prepared = session.prepare_request(requests.Request(method, url))
                    with self.assertRaises(error):
                        send(session, prepared, budget=Budget(time.monotonic() + budget_seconds),
                             timeout=(.02, .02))
                    self.assertEqual(session.attempts, attempts)


if __name__ == '__main__':
    unittest.main()
