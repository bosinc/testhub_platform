"""Legacy DTO tests replace the transport seam; real wire behavior has loopback tests."""

from contextlib import ContextDecorator
from functools import wraps
from unittest.mock import Mock, patch

from ..request_transport import build_transport, query_dict


def _body_preview(values):
    """Summarize the body the fake sender would have transmitted."""
    body = values.get('json') if values.get('json') is not None else values.get('data')
    if isinstance(body, bytes):
        return f'[binary {len(body)} bytes]'
    return body


class patch_http_request(ContextDecorator):
    def __init__(self, **options):
        self.mock = Mock(**options)

    def __enter__(self):
        def execute(dto, *, base_url, variables=None, session=None, transport=None, **kwargs):
            values = transport or build_transport(dto, base_url=base_url, variables=variables)
            response = self.mock(**values)
            return {'response': response, 'response_time': 12.5,
                    'request': {'url': values['url'], 'method': values['method'], 'headers': values['headers'],
                                'params': query_dict(values['params']), 'body': _body_preview(values)}}
        self.patcher = patch('apps.api_testing.request_pipeline.execute_request', execute)
        self.patcher.start()
        return self.mock

    def __exit__(self, *args):
        self.patcher.stop()

    def __call__(self, function):
        @wraps(function)
        def wrapped(*args, **kwargs):
            with self as sender:
                return function(*args, sender, **kwargs)
        return wrapped
