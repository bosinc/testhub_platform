"""Tests for shared notification transport helpers."""

from unittest import mock
from urllib.parse import parse_qs, urlparse

import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'backend.settings')
import django
django.setup()

from apps.monitor.utils import notifiers


def test_sign_dingtalk_webhook_handles_urls_with_and_without_query_strings():
    with mock.patch.object(notifiers.time, 'time', return_value=1_700_000_000):
        bare = notifiers.sign_dingtalk_webhook('https://example.test/send', 'secret')
        existing = notifiers.sign_dingtalk_webhook('https://example.test/send?access_token=x', 'secret')

    bare_query = parse_qs(urlparse(bare).query)
    existing_query = parse_qs(urlparse(existing).query)
    assert bare_query['timestamp'] == ['1700000000000']
    assert bare_query['sign']
    assert existing_query['access_token'] == ['x']
    assert existing_query['timestamp'] == ['1700000000000']
    assert existing_query['sign']


def test_post_json_webhook_uses_the_shared_json_transport():
    response = mock.sentinel.response
    payload = {'text': 'scheduled task finished'}
    with mock.patch.object(notifiers.requests, 'post', return_value=response) as post:
        result = notifiers.post_json_webhook('https://example.test/hook', payload, timeout=7)

    assert result is response
    post.assert_called_once_with(
        'https://example.test/hook',
        json=payload,
        headers={'Content-Type': 'application/json'},
        timeout=7,
    )
