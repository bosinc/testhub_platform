"""JSON-only ctx v1 adapters; this module is imported exclusively by workers."""

from copy import deepcopy
import json
import re
from types import MappingProxyType

from contract import MAX_CHANGES, ProtocolError, clone, encode

RESERVED_HEADERS = {'host', 'content-length', 'transfer-encoding'}


def readonly(value):
    if isinstance(value, dict):
        return MappingProxyType({key: readonly(child) for key, child in value.items()})
    if isinstance(value, list):
        return tuple(readonly(child) for child in value)
    return value


class Entries:
    def __init__(self, values, *, header=False, writable=False, changed=None):
        self._rows = clone(values)
        self._header = header
        self._writable = writable
        self._changed = changed

    def _same(self, left, right):
        return left.lower() == right.lower() if self._header else left == right

    def get(self, name, default=None):
        return clone(next((row['value'] for row in self._rows
                           if row.get('enabled', True) and self._same(row['key'], name)), default))

    def has(self, name):
        return any(self._same(row['key'], name) and row.get('enabled', True) for row in self._rows)

    def to_list(self):
        return clone(self._rows)

    def to_dict(self):
        return {row['key']: clone(row['value']) for row in self._rows if row.get('enabled', True)}

    def _check(self, name, value=''):
        if not self._writable:
            raise ProtocolError('Request view is read-only in this stage')
        if not isinstance(name, str) or not name:
            raise ProtocolError('Entry name must be text')
        if self._header and (name.lower() in RESERVED_HEADERS or not isinstance(value, str)
                             or any(char in name + value for char in '\r\n')):
            raise ProtocolError('Invalid or reserved header')
        encode(value)

    def add(self, name, value):
        self._check(name, value)
        self._rows.append({'key': name, 'value': clone(value), 'enabled': True,
                           'type': 'json' if isinstance(value, (dict, list)) else 'string', 'description': ''})
        self._changed(self._rows)

    def remove(self, name):
        self._check(name)
        self._rows = [row for row in self._rows if not self._same(row['key'], name)]
        self._changed(self._rows)

    def upsert(self, name, value):
        self._check(name, value)
        row = {'key': name, 'value': clone(value), 'enabled': True,
               'type': 'json' if isinstance(value, (dict, list)) else 'string', 'description': ''}
        positions = [index for index, item in enumerate(self._rows) if self._same(item['key'], name)]
        position = positions[0] if positions else len(self._rows)
        self._rows = [item for item in self._rows if not self._same(item['key'], name)]
        self._rows.insert(position, row)
        self._changed(self._rows)


class TemplateRequest:
    def __init__(self, dto, mutations):
        self._dto = clone(dto)
        self._mutations = mutations
        self.headers = Entries(dto['headers'], header=True, writable=True,
                               changed=lambda rows: self._change('headers', rows))
        self.query = Entries(dto['params'], writable=True,
                             changed=lambda rows: self._change('params', rows))

    def _change(self, name, value):
        if len(self._mutations) >= MAX_CHANGES:
            raise ProtocolError('Too many request mutations')
        value = clone(value)
        self._dto[name] = value
        self._mutations.append({'op': 'template_set', 'name': name, 'value': value})

    @property
    def method(self):
        return self._dto['method']

    @method.setter
    def method(self, value):
        if value not in ('GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS'):
            raise ProtocolError('Unsupported request method')
        self._change('method', value)

    @property
    def url(self):
        return self._dto['url']

    @url.setter
    def url(self, value):
        self.set_url(value)

    def set_url(self, value):
        if not isinstance(value, str):
            raise ProtocolError('Request URL must be text')
        self._change('url', value)

    @property
    def auth(self):
        return readonly(self._dto['auth'])

    @property
    def body(self):
        return readonly(self._dto['body'])

    def set_body(self, value):
        original = self._dto['body']
        if original['type'] == 'binary':
            raise ProtocolError('Binary body is read-only')
        new = clone(value) if isinstance(value, dict) and 'type' in value else {**original, 'data': clone(value)}
        if new.get('type') != original['type']:
            raise ProtocolError('Body type cannot be changed by a script')
        if original['type'] == 'form-data':
            files = lambda body: [row for row in body.get('data', []) if row.get('type') == 'file']
            if files(original) != files(new):
                raise ProtocolError('File entries are read-only')
        self._change('body', new)


def render_text(text, variables, environment, snapshot):
    if not isinstance(text, str):
        raise ProtocolError('replace_in expects text')

    def navigate(value, path):
        for key, index in re.findall(r'([^.\[\]]+)|\[(\d+)\]', path):
            if not isinstance(value, list if index else dict):
                raise KeyError(path)
            value = value[int(index)] if index else value[key]
        return value

    def variable_value(path):
        # Match VariableScope's full-path fallback, including nested values
        # missing from an object that exists in both namespaces.
        try:
            return navigate(variables.data, path)
        except (KeyError, IndexError, TypeError):
            return navigate(environment.to_dict(), path)

    def replace(match):
        if match.group(1):
            return match.group(0)[1:]
        expression = match.group(2).strip()
        head, _, rest = expression.partition('.')
        try:
            if head == 'env':
                value = navigate(environment.to_dict(), rest)
            elif head == 'loop':
                value = navigate(snapshot.get('loop'), rest)
            elif head == 'steps':
                step_id, _, field = rest.partition('.')
                value = navigate(snapshot.get('steps', {})[step_id], field)
            else:
                value = variable_value(rest if head == 'vars' else expression)
        except (KeyError, IndexError, TypeError) as exc:
            raise ProtocolError(f'Variable {expression} is unavailable') from exc
        if isinstance(value, (dict, list, bool)):
            return json.dumps(value, ensure_ascii=False)
        return '' if value is None else str(value)
    return re.sub(r'(\\)?\{\{\s*([^{}]+?)\s*\}\}', replace, text)
