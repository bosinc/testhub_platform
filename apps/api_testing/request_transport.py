"""Bounded HTTP transport: the budgeted session and the DTO-to-requests mapping.

``send`` owns the wire (deadlines, size limits, redirects, decoding) while
``build_transport`` owns the translation from the canonical DTO to requests
kwargs. They are one module because neither is usable alone: the prepared body
must be frozen before ``send`` inspects it, and every caller that builds a
transport sends it immediately.
"""

import base64
from dataclasses import dataclass
import json
import time
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse
import zlib

import requests
from requests.adapters import HTTPAdapter
from requests.cookies import extract_cookies_to_jar, merge_cookies
from requests.utils import requote_uri
from rest_framework.exceptions import ValidationError
from urllib3.exceptions import ConnectTimeoutError, MaxRetryError, NewConnectionError

from apps.core.variable_resolver import VariableResolver

from .request_spec import build_request_url, normalize_request, resolve_request_base
from .scenario_variables import VariableResolutionError, VariableScope, _as_text
from .scripts.contract import ProtocolError, pack_body


DEFAULT_REQUEST_TIMEOUT_SECONDS = 60
DEFAULT_RESPONSE_LIMIT_BYTES = 16 * 1024 * 1024
CHUNK_SIZE = 8192


class HTTPPolicyError(Exception):
    def __init__(self, code, message, *, response=None, wire=0, decoded=0, preview=b''):
        super().__init__(message)
        self.code = code
        self.status_code = response.status_code if response is not None else None
        self.response_headers = dict(response.headers) if response is not None else {}
        self.response_complete = False
        self.body_truncated = True
        self.wire_bytes = wire
        self.decoded_bytes = decoded
        # Callers redact this bounded diagnostic before persistence.
        self.preview = preview[:64 * 1024]


@dataclass
class Budget:
    deadline: float
    cancel_check: object = None
    wire_limit: int = DEFAULT_RESPONSE_LIMIT_BYTES
    decoded_limit: int = DEFAULT_RESPONSE_LIMIT_BYTES
    wire_bytes: int = 0
    decoded_bytes: int = 0

    @classmethod
    def for_request(cls, deadline, cancel_check=None):
        # Both byte counters share the fixed limit across all HTTP entry points.
        limit = DEFAULT_RESPONSE_LIMIT_BYTES
        return cls(deadline, cancel_check, wire_limit=limit, decoded_limit=limit)

    def check(self):
        if self.cancel_check and self.cancel_check():
            raise HTTPPolicyError('EXECUTION_CANCELLED', 'Execution cancelled')
        if time.monotonic() >= self.deadline:
            raise HTTPPolicyError('EXECUTION_TIMEOUT', 'Execution deadline exceeded')

    def timeout(self, configured):
        self.check()
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            self.check()
        return tuple(min(item, remaining) for item in configured)


class ControlledSession(requests.Session):
    def __init__(self):
        super().__init__()
        # No hidden adapter retry may start outside a budget checkpoint.
        self.mount('http://', HTTPAdapter(max_retries=0))
        self.mount('https://', HTTPAdapter(max_retries=0))
        self.headers['Accept-Encoding'] = 'gzip, deflate'

    def resolve_redirects(self, response, request, **kwargs):
        # Session.send calls this even with allow_redirects=False to build _next.
        # Returning an empty iterator prevents its implicit response.content read.
        return iter(())


def freeze_body(prepared):
    """Fix the UTF-8 body bytes and Content-Length before transmission."""
    body = prepared.body
    if isinstance(body, str):
        body = body.encode('utf-8', errors='strict')
    if body is not None and not isinstance(body, bytes):
        raise ProtocolError('Streaming request bodies are not supported')
    prepared.body = body
    if body is not None:
        prepared.headers.pop('Transfer-Encoding', None)
        prepared.headers['Content-Length'] = str(len(body))
    return prepared


def request_snapshot(prepared, body_type):
    return {'method': prepared.method, 'url': prepared.url,
            'headers': dict(prepared.headers), 'body_type': body_type,
            'query': [{'key': key, 'value': value, 'enabled': True, 'type': 'string', 'description': ''}
                      for key, value in parse_qsl(urlparse(prepared.url).query, keep_blank_values=True)],
            'body': pack_body(prepared.body or b'')}


class BodyDecoder:
    """Incremental gzip/zlib/raw-deflate decoding with a bound on each output."""

    def __init__(self, encoding):
        self.encoding = encoding.strip().lower()
        if self.encoding not in ('', 'identity', 'gzip', 'deflate'):
            raise HTTPPolicyError('HTTP_CONTENT_ENCODING_UNSUPPORTED', self.encoding)
        self.decoder = None
        self.prefix = b''
        self.seen = False
        if self.encoding == 'gzip':
            self.decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)

    def chunks(self, data, limit):
        self.seen |= bool(data)
        if self.encoding in ('', 'identity'):
            yield data
            return
        if self.encoding == 'deflate' and self.decoder is None:
            self.prefix += data
            if len(self.prefix) < 2:
                return
            # RFC1950 header detection avoids decoding the full payload twice.
            first, second = self.prefix[:2]
            wrapped = first & 15 == 8 and first >> 4 <= 7 and (first * 256 + second) % 31 == 0
            self.decoder = zlib.decompressobj(zlib.MAX_WBITS if wrapped else -zlib.MAX_WBITS)
            data, self.prefix = self.prefix, b''
        while data:
            if self.decoder.eof:
                if self.encoding != 'gzip':
                    raise HTTPPolicyError('HTTP_RESPONSE_INCOMPLETE', 'Trailing deflate data')
                self.decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
            output = self.decoder.decompress(data, max(1, min(CHUNK_SIZE, limit())))
            yield output
            data = self.decoder.unused_data if self.decoder.eof else self.decoder.unconsumed_tail

    def finish(self):
        # A missing trailer is incomplete, even when all apparent text decoded.
        if self.encoding not in ('', 'identity') and self.seen:
            if self.decoder is None or not self.decoder.eof:
                raise HTTPPolicyError('HTTP_RESPONSE_INCOMPLETE', 'Compressed response is incomplete')


def read_response(response, budget):
    body = bytearray()
    try:
        budget.check()
        decoder = BodyDecoder(response.headers.get('Content-Encoding', ''))
        # HEAD and 204/304 can advertise a representation length without a body.
        has_body = response.request.method != 'HEAD' and response.status_code not in (204, 304)
        length = response.headers.get('Content-Length')
        if has_body and length and length.isdecimal() and int(length) > budget.wire_limit - budget.wire_bytes:
            raise HTTPPolicyError('HTTP_RESPONSE_TOO_LARGE', 'Declared response exceeds wire limit')
        while True:
            budget.check()
            remaining_wire = budget.wire_limit - budget.wire_bytes
            # read1 returns available data instead of filling a large chunk.
            data = response.raw.read1(min(CHUNK_SIZE, remaining_wire + 1), decode_content=False)
            budget.wire_bytes += len(data)
            budget.check()
            if budget.wire_bytes > budget.wire_limit:
                raise HTTPPolicyError('HTTP_RESPONSE_TOO_LARGE', 'Wire limit exceeded')
            if not data:
                break
            for decoded in decoder.chunks(data, lambda: budget.decoded_limit - budget.decoded_bytes + 1):
                budget.check()
                budget.decoded_bytes += len(decoded)
                if budget.decoded_bytes > budget.decoded_limit:
                    raise HTTPPolicyError('HTTP_RESPONSE_TOO_LARGE', 'Decoded limit exceeded')
                body.extend(decoded)
                budget.check()
        decoder.finish()
        budget.check()
        response._content = bytes(body)
        response._content_consumed = True
        return response
    except Exception as exc:
        if isinstance(exc, HTTPPolicyError):
            exc.status_code = response.status_code
            exc.response_headers = dict(response.headers)
            exc.wire_bytes = budget.wire_bytes
            exc.decoded_bytes = budget.decoded_bytes
            exc.preview = bytes(body[:64 * 1024])
            raise
        raise HTTPPolicyError('HTTP_RESPONSE_INCOMPLETE', str(exc), response=response,
                              wire=budget.wire_bytes, decoded=budget.decoded_bytes,
                              preview=bytes(body[:64 * 1024])) from exc
    finally:
        response.close()


def next_redirect(session, response, prepared, proxies):
    """Reuse Requests' non-I/O helpers after a bounded, complete body read."""
    location = session.get_redirect_target(response)
    previous = urlparse(prepared.url)
    if location.startswith('//'):
        location = previous.scheme + ':' + location
    parsed = urlparse(location)
    if not parsed.fragment and previous.fragment:
        location = parsed._replace(fragment=previous.fragment).geturl()
    target = prepared.copy()
    target.url = urljoin(response.url, requote_uri(location))
    session.rebuild_method(target, response)
    if response.status_code not in (307, 308):
        for header in ('Content-Length', 'Content-Type', 'Transfer-Encoding'):
            target.headers.pop(header, None)
        target.body = None
    target.headers.pop('Cookie', None)
    extract_cookies_to_jar(target._cookies, prepared, response.raw)
    merge_cookies(target._cookies, session.cookies)
    target.prepare_cookies(target._cookies)
    proxies = session.rebuild_proxies(target, proxies)
    session.rebuild_auth(target, response)
    return target, proxies


def connection_failure(error):
    """Only a failure before the connection was established permits a retry."""
    if isinstance(error, requests.ConnectTimeout):
        return True
    underlying = error.args[0] if error.args else None
    if isinstance(underlying, MaxRetryError):
        underlying = underlying.reason
    return isinstance(underlying, (ConnectTimeoutError, NewConnectionError))


def send_hop(session, prepared, budget, timeout, settings):
    attempts = 3 if prepared.method in ('GET', 'HEAD', 'OPTIONS') else 1
    for attempt in range(attempts):
        budget.check()
        if attempt > 1:
            # Match the existing retry backoff: first retry immediate, next .4s.
            wake = time.monotonic() + 0.2 * 2 ** (attempt - 1)
            while time.monotonic() < wake:
                budget.check()
                time.sleep(min(0.02, max(0, wake - time.monotonic())))
        budget.check()
        try:
            return session.send(prepared, stream=True, allow_redirects=False,
                                timeout=budget.timeout(timeout),
                                **{key: value for key, value in settings.items() if key != 'stream'})
        except requests.RequestException as exc:
            budget.check()
            if attempt + 1 == attempts or not connection_failure(exc):
                raise


def send(session, prepared, *, budget, follow_redirects=True, timeout=(5, 30), verify=True):
    if not isinstance(session, ControlledSession):
        raise ValueError('A ControlledSession is required')
    freeze_body(prepared)
    first = prepared.copy()
    history = []
    settings = session.merge_environment_settings(prepared.url, {}, True, verify, None)
    started = time.monotonic()
    while True:
        budget.check()
        response = send_hop(session, prepared, budget, timeout, settings)
        response = read_response(response, budget)
        budget.check()
        response.history = history[:]
        if not follow_redirects or not session.get_redirect_target(response):
            return {'response': response, 'first_request': first,
                    'wire_bytes': budget.wire_bytes, 'decoded_bytes': budget.decoded_bytes,
                    'response_time': (time.monotonic() - started) * 1000}
        if len(history) >= session.max_redirects:
            raise requests.TooManyRedirects(response=response)
        history.append(response)
        prepared, settings['proxies'] = next_redirect(session, response, prepared, settings['proxies'])
        budget.check()


LITERAL_HINT = '；如需按原文发送，请在花括号前加反斜杠，例如 \\{{ name }}'


def resolve_scoped_request(dto, *, base_url, base_urls=None, variables):
    """Pick the base URL from a leading prefix, then resolve the request.

    Order matters: a named base URL is also readable as a variable, so splitting
    first is what keeps the prefix from being substituted into the path and
    rejected as an absolute address. Returns the resolved DTO and its base URL.
    """
    selected, path = resolve_request_base(
        dto.get('url'), default_base_url=base_url, base_urls=base_urls)
    return resolve_request({**dto, 'url': path}, variables), selected


def resolve_request(dto, variables):
    """Resolve ``{{...}}`` placeholders exactly as a scenario step does.

    ``variables`` is a ``VariableScope``, or a plain mapping that is read as the
    environment variables. An unknown variable stops the request.
    """
    scope = variables if isinstance(variables, VariableScope) else VariableScope(
        environment=variables)
    # Scripts are stored source code, not request data: their braces are not variables.
    template = {key: value for key, value in dto.items() if key != 'scripts'}
    try:
        resolved = scope.resolve_value(template)
    except VariableResolutionError as exc:
        raise ValidationError({'errors': {'variables': [f'{exc}{LITERAL_HINT}']}})
    if 'scripts' in dto:
        resolved['scripts'] = dto['scripts']
    # A whole-value placeholder keeps its JSON type, but credentials are always text.
    if isinstance(resolved.get('auth'), dict):
        resolved['auth'] = {key: value if isinstance(value, str) else _as_text(value)
                            for key, value in resolved['auth'].items()}
    return resolved


def _resolved(value, resolver):
    """Evaluate ``${...}`` dynamic functions; ``{{...}}`` is resolved beforehand."""
    if isinstance(value, str):
        return resolver.resolve(value)
    if isinstance(value, list):
        return [_resolved(item, resolver) for item in value]
    if isinstance(value, dict):
        return {key: _resolved(item, resolver) for key, item in value.items()}
    return value


def _enabled(entries):
    return [entry for entry in entries or [] if entry.get('enabled', True)]


def _decode_file(value):
    try:
        return base64.b64decode(value['content_base64'], validate=True)
    except (KeyError, ValueError):
        raise ValidationError({'errors': {'body.data': ['文件内容不是有效的Base64']}})


def _entry_value(entry, resolver):
    value = entry.get('value')
    kind = entry.get('type', 'string')
    if kind == 'file':
        return _decode_file(value)
    value = _resolved(value, resolver)
    if kind == 'json' and isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            raise ValidationError({'errors': {f'entry.{entry.get("key")}': ['JSON 条目内容无效']}})
    if kind in ('number', 'integer'):
        try:
            return float(value) if kind == 'number' else int(value)
        except (TypeError, ValueError):
            raise ValidationError({'errors': {f'entry.{entry.get("key")}': ['数字条目内容无效']}})
    if kind == 'boolean':
        if isinstance(value, bool):
            return value
        if str(value).lower() in ('true', 'false'):
            return str(value).lower() == 'true'
        raise ValidationError({'errors': {f'entry.{entry.get("key")}': ['布尔条目内容无效']}})
    return value


def build_transport(dto, *, base_url, variables=None, resolver=None):
    """Translate a normalized DTO into requests arguments plus the final URL.

    Pass ``variables`` for a request template (see ``resolve_request``). Omit it
    for a DTO that is already resolved, whose text must be sent as it is.
    """
    resolver = resolver or VariableResolver()
    if variables is not None:
        dto = resolve_request(dto, variables)
    # Resolved fields still need validation. Source syntax was checked on input.
    request = normalize_request(dto, check_script_syntax=False)
    # The address takes variables like every other part of the request.
    path_params = [{**entry, 'value': _resolved(entry['value'], resolver)}
                   for entry in _enabled(request['path_params'])]
    url = build_request_url(
        base_url, _resolved(request['url'], resolver), path_params,
        request_type=request['request_type'],
    )

    headers = {}
    for entry in _enabled(request['headers']):
        headers[entry['key']] = str(_entry_value(entry, resolver))

    query = []
    for entry in _enabled(request['params']):
        value = _entry_value(entry, resolver)
        if isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False)
        query.append((entry['key'], value))

    auth = request['auth']
    auth_value = None
    auth_type = auth.get('type', 'none')
    if auth_type == 'basic':
        auth_value = (_resolved(auth.get('username', ''), resolver),
                      _resolved(auth.get('password', ''), resolver))
    elif auth_type == 'bearer':
        headers['Authorization'] = f"Bearer {_resolved(auth.get('token', ''), resolver)}"
    elif auth_type == 'api_key' and auth.get('key'):
        key = _resolved(auth['key'], resolver)
        value = _resolved(auth.get('value', ''), resolver)
        if auth.get('in') == 'query':
            query.append((key, value))
        else:
            headers[key] = value

    body = request['body']
    kwargs = {'data': None, 'json': None, 'files': None}
    kind = body.get('type', 'none')
    if kind == 'json':
        kwargs['json'] = _resolved(body.get('data'), resolver)
    elif kind == 'raw':
        kwargs['data'] = _resolved(body.get('data', ''), resolver)
        if not any(key.lower() == 'content-type' for key in headers):
            headers['Content-Type'] = 'text/plain; charset=utf-8'
    elif kind == 'x-www-form-urlencoded':
        kwargs['data'] = urlencode([
            (entry['key'], _entry_value(entry, resolver))
            for entry in _enabled(body.get('data'))
        ])
        headers.setdefault('Content-Type', 'application/x-www-form-urlencoded')
    elif kind == 'form-data':
        data, files = {}, {}
        for entry in _enabled(body.get('data')):
            value = _entry_value(entry, resolver)
            if entry.get('type') == 'file':
                files[entry['key']] = (entry['value']['filename'], value,
                                       entry['value'].get('content_type'))
            else:
                data[entry['key']] = value
        kwargs['data'], kwargs['files'] = data, files or None
    elif kind == 'binary' and body.get('data'):
        kwargs['data'] = _decode_file(body['data'])
        headers.setdefault('Content-Type', body['data'].get('content_type') or 'application/octet-stream')

    settings = request['settings']
    kwargs.update(
        method=request['method'], url=url, headers=headers, params=query,
        timeout=(settings['connect_timeout'], settings['timeout']),
        verify=settings['verify_ssl'], allow_redirects=settings['follow_redirects'],
        auth=auth_value,
    )
    return kwargs


def prepare_request(session, transport):
    """Freeze the transport body before hooks or transmission inspect it."""
    request_fields = ('method', 'url', 'headers', 'params', 'data', 'json', 'files', 'auth')
    request = requests.Request(**{key: transport[key] for key in request_fields})
    return freeze_body(session.prepare_request(request))


def execute_request(dto, *, base_url, variables=None, session=None, prepared=None, transport=None,
                    budget=None, request_summary=None):
    """Send already-prepared bytes, or prepare once for a direct internal caller."""
    kwargs = transport if transport is not None else build_transport(dto, base_url=base_url, variables=variables)
    owns_session = session is None
    session = session or ControlledSession()
    if not isinstance(session, ControlledSession):
        raise ValueError('Requests must use ControlledSession')
    budget = budget or Budget.for_request(time.monotonic() + DEFAULT_REQUEST_TIMEOUT_SECONDS)
    try:
        if prepared is None:
            prepared = prepare_request(session, kwargs)
        if request_summary is None:
            request_summary = prepared_request_summary(prepared, kwargs)
        sent = send(session, prepared, budget=budget, follow_redirects=kwargs['allow_redirects'],
                    timeout=kwargs['timeout'], verify=kwargs['verify'])
        return {'response': sent['response'], 'response_time': sent['response_time'], 'request': request_summary}
    finally:
        if owns_session:
            session.close()


def prepared_request_summary(prepared, transport):
    """Bound the history payload, keeping uploaded bytes only in the prepared request."""
    body = prepared.body or b''
    limit = 64 * 1024
    truncated = bool(transport['files']) or isinstance(transport['data'], bytes) or len(body) > limit
    if transport['files']:
        preview = f'[multipart {len(body)} bytes]'
    elif isinstance(transport['data'], bytes):
        preview = f'[binary {len(body)} bytes]'
    else:
        preview = body[:limit].decode('utf-8', 'ignore' if len(body) > limit else 'replace')
        if len(body) > limit:
            preview += f'… [{len(body)} bytes]'
    return {'url': prepared.url, 'method': prepared.method, 'headers': dict(prepared.headers),
            'params': query_dict(transport['params']), 'body': preview, 'body_truncated': truncated}


def query_dict(pairs):
    """Keep duplicate query keys visible instead of silently collapsing them."""
    result = {}
    for key, value in pairs:
        if key in result:
            current = result[key]
            result[key] = current + [value] if isinstance(current, list) else [current, value]
        else:
            result[key] = value
    return result
