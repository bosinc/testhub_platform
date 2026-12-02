"""Execution display copies and secret redaction never mutate runtime values."""

from copy import deepcopy
import re

SENSITIVE_KEY = re.compile(r'password|passwd|secret|token|authorization|cookie|api.?key', re.I)


class Redactor:
    def __init__(self, *values):
        self.secrets = set()
        for value in values:
            self.observe(value)

    def observe(self, value, key=''):
        if isinstance(value, dict):
            # Request DTO headers are ordered {key, value} rows, not mappings.
            if isinstance(value.get('key'), str) and 'value' in value:
                self.observe(value['value'], value['key'])
            for name, child in value.items():
                self.observe(child, str(name))
        elif isinstance(value, (list, tuple)):
            for child in value:
                self.observe(child, key)
        elif SENSITIVE_KEY.search(key) and value is not None:
            text = str(value)
            if text:
                self.secrets.add(text)

    def journal(self, changes):
        for change in changes:
            self.observe(change.get('value'), change.get('name', ''))

    def display(self, value, key=''):
        if isinstance(value, dict):
            return {name: self.display(child, str(name)) for name, child in value.items()}
        if isinstance(value, list):
            return [self.display(child, key) for child in value]
        if SENSITIVE_KEY.search(key) and value not in (None, ''):
            return '***'
        if isinstance(value, str):
            for secret in sorted(self.secrets, key=len, reverse=True):
                value = value.replace(secret, '***')
        return deepcopy(value)


def execution_http_status(details):
    code = (details.get('error') or {}).get('code', '')
    if code == 'SCRIPT_PERMISSION_DENIED':
        return 403
    if code in ('SCRIPT_RUNTIME_UNAVAILABLE', 'SCRIPT_QUEUE_TIMEOUT'):
        return 503
    return 400 if details.get('status') in ('ERROR', 'CANCELLED') else 200
