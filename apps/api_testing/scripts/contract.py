"""Small, strict protocol shared by the host and isolated worker."""

import base64
import binascii
import json
import math

PROTOCOL_VERSION = 1
SOURCE_LIMIT = 64 * 1024
INPUT_LIMIT = 8 * 1024 * 1024
RESULT_LIMIT = 2 * 1024 * 1024
BODY_LIMIT = 2 * 1024 * 1024
LOG_LIMIT = 64 * 1024
MAX_CHANGES = 1000
SAFE_INTEGER = 2 ** 53 - 1


class ProtocolError(ValueError):
    """A value cannot cross the process boundary without losing its meaning."""


def validate_value(value, depth=0, active=None):
    if depth > 32:
        raise ProtocolError('JSON depth exceeds 32')
    kind = type(value)
    if value is None or kind in (str, bool):
        return
    if kind is int and abs(value) <= SAFE_INTEGER:
        return
    if kind is float and math.isfinite(value) and abs(value) <= SAFE_INTEGER:
        return
    if kind not in (dict, list):
        raise ProtocolError('Value must be strict JSON with safe finite numbers')
    active = set() if active is None else active
    if id(value) in active:
        raise ProtocolError('Circular JSON value')
    active.add(id(value))
    if kind is dict and any(type(key) is not str for key in value):
        raise ProtocolError('JSON keys must be strings')
    for child in value.values() if kind is dict else value:
        validate_value(child, depth + 1, active)
    active.remove(id(value))


def encode(value, limit=INPUT_LIMIT):
    validate_value(value)
    data = json.dumps(value, ensure_ascii=False, allow_nan=False,
                      separators=(',', ':')).encode('utf-8')
    if len(data) > limit:
        raise ProtocolError('Encoded JSON exceeds limit')
    return data


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ProtocolError('Duplicate JSON key')
        result[key] = value
    return result


def decode(data, limit=INPUT_LIMIT):
    if len(data) > limit:
        raise ProtocolError('Encoded JSON exceeds limit')
    try:
        value = json.loads(data, object_pairs_hook=_unique_object)
        validate_value(value)
        return value
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise ProtocolError(str(exc)) from exc


def clone(value):
    return decode(encode(value))


def pack_body(data):
    if type(data) is not bytes or len(data) > BODY_LIMIT:
        raise ProtocolError('Body snapshot exceeds limit or is not bytes')
    return {'encoding': 'base64', 'byte_length': len(data),
            'data': base64.b64encode(data).decode('ascii')}


def unpack_body(value):
    if (type(value) is not dict or set(value) != {'encoding', 'byte_length', 'data'}
            or value['encoding'] != 'base64' or type(value['byte_length']) is not int
            or not 0 <= value['byte_length'] <= BODY_LIMIT
            or type(value['data']) is not str
            or len(value['data']) > 4 * ((BODY_LIMIT + 2) // 3)):
        raise ProtocolError('Invalid body envelope')
    try:
        data = base64.b64decode(value['data'], validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ProtocolError('Invalid base64') from exc
    if len(data) != value['byte_length'] or len(data) > BODY_LIMIT:
        raise ProtocolError('Body length mismatch')
    return data


def failure(code, message, *, status='ERROR'):
    return {'protocol_version': PROTOCOL_VERSION, 'status': status,
            'error': {'code': code, 'message': message}, 'journal': [],
            'request_mutations': [], 'logs': [], 'partial_result_lost': True}
