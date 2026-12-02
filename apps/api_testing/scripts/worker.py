"""Fixed CPython entry: no Django, no business database, one source per process."""

import builtins
import hashlib
import json
import os
from pathlib import Path
import sys
import time
import traceback
from types import SimpleNamespace

# -I removes the script directory from sys.path. Add only this fixed code path,
# never the working directory or a path supplied in the script context.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from contract import (  # noqa: E402
    INPUT_LIMIT, MAX_CHANGES, PROTOCOL_VERSION, RESULT_LIMIT,
    SOURCE_LIMIT, ProtocolError, clone, decode, encode, failure, unpack_body,
)
from context import Entries, TemplateRequest, readonly, render_text  # noqa: E402

ALLOWED_IMPORTS = frozenset({
    'json', 'datetime', 'uuid', 'math', 'random', 're', 'base64', 'hashlib', 'hmac',
})


class Variables:
    def __init__(self, data, journal, target, *, fallback=None, reserved=()):
        self.data = clone(data)
        self.fallback = fallback
        self.journal = journal
        self.target = target
        self.reserved = set(reserved) | {'base_url'}

    def get(self, name, default=None):
        fallback = self.fallback.get(name, default) if self.fallback else default
        return clone(self.data.get(name, fallback))

    def has(self, name):
        return name in self.data or bool(self.fallback and self.fallback.has(name))

    def to_dict(self):
        result = self.fallback.to_dict() if self.fallback else {}
        result.update(clone(self.data))
        return result

    def _change(self, name, operation, value=None):
        if not isinstance(name, str) or not name or name in self.reserved:
            raise ProtocolError('Invalid or reserved variable name')
        if len(self.journal) >= MAX_CHANGES:
            raise ProtocolError('Too many variable changes')
        item = {'target': self.target, 'op': operation, 'name': name}
        candidate = clone(self.data)
        if operation == 'set':
            item['value'] = clone(value)
            candidate[name] = item['value']
        else:
            candidate.pop(name, None)
        # Reject the mutation before adding an entry that cannot be returned.
        encode(candidate)
        encode(self.journal + [item], RESULT_LIMIT)
        self.data = candidate
        self.journal.append(item)

    def set(self, name, value):
        self._change(name, 'set', value)

    def unset(self, name):
        self._change(name, 'unset')


class Headers:
    """Read-only headers from sent requests and received responses."""

    def __init__(self, values):
        self.values = readonly(values)

    def get(self, name, default=None):
        return next((value for key, value in self.values.items()
                     if key.lower() == name.lower()), default)

    def to_dict(self):
        return dict(self.values)

    def has(self, name):
        return any(key.lower() == name.lower() for key in self.values)


class PreparedView:
    def __init__(self, data):
        self._body = unpack_body(data['body'])
        self._data = data
        self.headers = Headers(data.get('headers', {}))
        self.query = Entries(data.get('query', []))

    @property
    def body(self):
        return self._body

    @property
    def method(self):
        return self._data['method']

    @property
    def url(self):
        return self._data['url']

    @property
    def body_bytes(self):
        return self._body


class ResponseView:
    def __init__(self, data):
        self._data = data
        self.content = unpack_body(data['body'])
        self.headers = Headers(data.get('headers', {}))

    @property
    def reason(self):
        return self._data.get('reason', '')

    @property
    def size_bytes(self):
        return len(self.content)

    @property
    def elapsed_ms(self):
        return self._data.get('elapsed_ms', 0)

    @property
    def status_code(self):
        return self._data['status_code']

    @property
    def text(self):
        return self.content.decode(self._data.get('encoding') or 'utf-8', errors='replace')

    def json(self):
        return json.loads(self.text)


def allowed_import(name, globals=None, locals=None, fromlist=(), level=0):
    # This is an API compatibility boundary, not protection against reflection.
    if level or name.split('.')[0] not in ALLOWED_IMPORTS:
        raise ImportError(f'{name} is outside the supported script imports')
    return builtins.__import__(name, globals, locals, fromlist, level)


def execute(payload):
    started = time.monotonic()
    source = payload['source']
    stage = payload['stage']
    key = payload['execution_key']
    if sys.flags.optimize or not __debug__:
        return failure('SCRIPT_RUNTIME_UNAVAILABLE', 'Optimized interpreter is not supported')
    if len(source.encode('utf-8')) > SOURCE_LIMIT:
        raise ProtocolError('Source exceeds limit')
    journal, mutations = [], []
    reserved = payload.get('reserved_names', [])
    environment = Variables(payload.get('environment', {}), journal, 'environment', reserved=reserved)
    variables = Variables(payload.get('variables', {}), journal, 'variables',
                          fallback=environment, reserved=reserved)
    variables.replace_in = lambda text: render_text(text, variables, environment, payload.get('scope_snapshot', {}))
    request = None
    if payload.get('request'):
        request = (TemplateRequest(payload['request'], mutations) if stage == 'pre_request'
                   else PreparedView(payload['request']))
    response = ResponseView(payload['response']) if payload.get('response') and stage == 'post_request' else None
    ctx = SimpleNamespace(variables=variables, environment=environment, request=request,
                          inputs=readonly(payload.get('inputs', {})),
                          info=readonly({**payload.get('metadata', {}), 'stage': stage, 'invocation_id': key}),
                          response=response, loop=readonly(payload.get('scope_snapshot', {}).get('loop')))
    ctx.log = SimpleNamespace(info=print, warning=print, error=print)
    result = {'protocol_version': PROTOCOL_VERSION, 'execution_key': key,
              'status': 'PASSED', 'error': None, 'journal': journal,
              'request_mutations': mutations, 'partial_result_lost': False,
              'runtime_version': sys.version.split()[0], 'api_version': 'v1',
              'source_hash': hashlib.sha256(source.encode('utf-8')).hexdigest()}
    filename = f'<testhub:{stage}>'
    try:
        namespace = {'ctx': ctx, '__builtins__': {**vars(builtins), '__import__': allowed_import}}
        exec(compile(source, filename, 'exec', optimize=0), namespace)
    except BaseException as exc:  # SystemExit must never escape into the host.
        frames = traceback.extract_tb(exc.__traceback__)
        own = [frame for frame in frames if frame.filename == filename]
        result['status'] = 'FAILED' if isinstance(exc, AssertionError) else 'ERROR'
        result['error'] = {
            'code': ('SCRIPT_ASSERTION_FAILED' if isinstance(exc, AssertionError) else
                     'SCRIPT_MEMORY_LIMIT' if isinstance(exc, MemoryError) else 'SCRIPT_RUNTIME_ERROR'),
            'message': str(exc)[:4096], 'type': type(exc).__name__,
            'filename': filename, 'line': own[-1].lineno if own else getattr(exc, 'lineno', None),
            'column': own[-1].colno + 1 if own and own[-1].colno is not None else getattr(exc, 'offset', None),
            'traceback': [{'filename': frame.filename, 'line': frame.lineno,
                           'column': frame.colno + 1 if frame.colno is not None else None,
                           'name': frame.name[:200]}
                          for frame in own[-8:]],
        }
    result['duration_ms'] = (time.monotonic() - started) * 1000
    return result


def main():
    result_fd = int(sys.argv[1])
    if len(sys.argv) == 2:
        # Install the kernel filter before reading any project data or source.
        import ctypes
        import errno
        import socket
        try:
            library = ctypes.CDLL('/worker/script-seccomp.so')
            if (os.geteuid() != 65532 or os.getegid() != 65532
                    or os.path.lexists('/app') or os.path.exists('/proc/self')
                    or library.install_script_filter() != 0):
                os._exit(78)
            for family in (socket.AF_INET, socket.AF_INET6, socket.AF_UNIX):
                try:
                    socket.socket(family).close()
                except OSError as exc:
                    if exc.errno == errno.EPERM:
                        continue
                os._exit(78)
            try:
                os.close(os.open('/worker/contract.py', os.O_WRONLY))
            except OSError as exc:
                if exc.errno != errno.EPERM:
                    os._exit(78)
            else:
                os._exit(78)
        except OSError:
            os._exit(78)
    else:
        # Local debugging and tests run trusted scripts under a non-root account.
        os.fstat(int(sys.argv[2]))
        if len(sys.argv) > 3:
            from processes import identity, save_identity
            save_identity(sys.argv[3], identity(os.getpid()), 'worker.json')
    try:
        payload = decode(sys.stdin.buffer.read(INPUT_LIMIT + 1))
        result = execute(payload)
        data = encode(result, RESULT_LIMIT)
    except BaseException as exc:
        data = encode(failure('SCRIPT_PROTOCOL_ERROR', str(exc)[:4096]), RESULT_LIMIT)
    with os.fdopen(result_fd, 'wb') as channel:
        channel.write(data)
    # The contract does not wait for user-created threads or atexit handlers.
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


if __name__ == '__main__':
    main()
