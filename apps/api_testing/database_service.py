"""Database connections and the ``database`` scenario step.

One implementation serves the test-connection endpoint, the step debug endpoint
and the scenario executor. Driver-specific behaviour is confined to the two
``_Driver`` subclasses; step logic, value conversion, extraction and recording
do not branch on ``db_type``.

Design constraints (see docs/api-testing-database-step-plan.md):

* every step opens its own connection and enables autocommit, so writes persist
  and no session state leaks between steps;
* ``{{...}}`` is replaced as text before the statement is sent - quoting is the
  SQL author's responsibility. Literal braces are escaped with a backslash, the
  same convention request templates use;
* project connection parameters are rendered from environment variables only;
  global connection parameters are literal;
* at most 1000 result rows are kept; MySQL additionally caps the server-side
  result through ``sql_select_limit``.
"""

import json
import math
import time
from datetime import date, datetime, time as time_value, timedelta
from decimal import Decimal

from rest_framework.exceptions import ValidationError

from .scenario_variables import VariableResolutionError, VariableScope
from .utils import extract_variables_from_data
from apps.core.variable_resolver import VariableResolver

DEFAULT_PORTS = {'mysql': 3306, 'postgresql': 5432}
DB_TYPES = tuple(DEFAULT_PORTS)
CONNECT_TIMEOUT = 5
EXECUTE_TIMEOUT = 30
DEBUG_TIMEOUT = 20
ROW_LIMIT = 1000
RECORD_ROW_LIMIT = 100
RECORD_TEXT_LIMIT = 4000
MAX_SQL_LENGTH = 20000
JS_SAFE_INTEGER = 2 ** 53 - 1
DECIMAL_MAX_DIGITS = 15


class DatabaseStepError(Exception):
    """A database step failed; the message is shown to the user as-is."""


class _LiteralBraces:
    """Stands in for an escaped ``{{`` while variables are rendered.

    Replacing the escape marker first keeps a literal ``{{`` from being parsed
    as a placeholder; it is restored after the substitution.
    """

    MARKER = '\x00LITERAL_BRACE\x00'

    @classmethod
    def protect(cls, text):
        return text.replace('\\{{', cls.MARKER)

    @classmethod
    def restore(cls, text):
        return text.replace(cls.MARKER, '{{')


def render_text(text, scope):
    """Render a template to text; whole-placeholder values keep their text form."""
    if text is None:
        return ''
    if not isinstance(text, str):
        raise DatabaseStepError('模板必须是文本')
    protected = _LiteralBraces.protect(text)
    try:
        rendered = scope.render_text(protected)
    except VariableResolutionError as exc:
        raise DatabaseStepError(str(exc)) from exc
    return _LiteralBraces.restore(rendered)


def render_dynamic_values(text):
    """Evaluate ``${function()}`` after ``{{...}}`` has been resolved."""
    if not isinstance(text, str) or '${' not in text:
        return text
    return VariableResolver().resolve(text)


# -- value conversion ------------------------------------------------------

def _decimal_value(value):
    digits = len(value.as_tuple().digits)
    if digits <= DECIMAL_MAX_DIGITS:
        if value == value.to_integral_value():
            return int(value)
        return float(value)
    return str(value)


def _bytes_text(value):
    try:
        return value.decode('utf-8')
    except UnicodeDecodeError:
        return value.hex()


def _parse_json(value):
    """Parse a JSON column into a Python value; keep the text if it is malformed."""
    if isinstance(value, (bytes, bytearray, memoryview)):
        value = bytes(value).decode('utf-8', 'replace')
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return value


def _sql_bit(value):
    """A BIT(n) column is raw bytes; show it as an integer, or hex if wide."""
    if isinstance(value, (bytes, bytearray, memoryview)):
        raw = bytes(value)
        width = len(raw) * 8
        if width <= 64:
            return int.from_bytes(raw, 'big')
        return raw.hex()
    return value


def json_value(value):
    """Convert one database value into a JSON-safe Python value.

    Integers stay exact here; they become strings only on the way out of the
    server (``_shrink``), so template substitution keeps full precision.
    """
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, Decimal):
        return _decimal_value(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return _bytes_text(bytes(value))
    if isinstance(value, datetime):
        return value.isoformat(sep=' ')
    if isinstance(value, (date, time_value)):
        return value.isoformat()
    if isinstance(value, timedelta):
        total = int(value.total_seconds())
        sign = '-' if total < 0 else ''
        total = abs(total)
        parts = (total // 3600, total % 3600 // 60, total % 60)
        return sign + ':'.join(f'{item:02d}' for item in parts)
    if isinstance(value, (list, tuple)):
        return [json_value(item) for item in value]
    if isinstance(value, dict):
        return {str(key): json_value(item) for key, item in value.items()}
    return str(value)


def _shrink(value):
    """Turn integers a browser cannot hold exactly into strings, recursively."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return str(value) if abs(value) > JS_SAFE_INTEGER else value
    if isinstance(value, list):
        return [_shrink(item) for item in value]
    if isinstance(value, dict):
        return {key: _shrink(item) for key, item in value.items()}
    return value


def _unique_columns(columns):
    """Suffix repeated column names so every row stays addressable."""
    seen = {}
    result = []
    for name in columns:
        key = str(name)
        if key in seen:
            seen[key] += 1
            result.append(f'{key}_{seen[key]}')
        else:
            seen[key] = 1
            result.append(key)
    return result


def _rows_from_records(columns, records):
    columns = _unique_columns([str(item) for item in columns])
    return columns, [
        {name: json_value(item) for name, item in zip(columns, record)}
        for record in records
    ]


def result_payload(result):
    """Project a result for the API: large integers become strings."""
    return {
        'columns': result['columns'],
        'rows': [_shrink(row) for row in result['rows']],
        'row_count': result['row_count'],
        'total_row_count': result['total_row_count'],
        'affected_rows': result['affected_rows'],
        'last_insert_id': result['last_insert_id'],
        'truncated': result['truncated'],
        'elapsed_ms': result['elapsed_ms'],
    }


def extraction_root(result):
    """JSONPath root: the rows for a result set, the write summary otherwise."""
    if result['columns']:
        return result['rows']
    return {'affected_rows': result['affected_rows'],
            'last_insert_id': result['last_insert_id']}


def record_payload(result):
    """What ``StepExecution.response_data`` holds: at most 100 rows.

    Large integers become strings here as well: the record is read by the page,
    which parses JSON numbers as doubles.
    """
    rows = []
    for row in result['rows'][:RECORD_ROW_LIMIT]:
        trimmed = {}
        for key, value in row.items():
            shrunk = _shrink(value)
            if isinstance(shrunk, str):
                shrunk = shrunk[:RECORD_TEXT_LIMIT]
            trimmed[key] = shrunk
        rows.append(trimmed)
    return {
        'columns': result['columns'],
        # ``rows`` holds only the recorded slice, so the counts are explicit:
        # ``row_count`` is the kept result, ``recorded_row_count`` the slice.
        'rows': rows,
        'row_count': result['row_count'],
        'total_row_count': result['total_row_count'],
        'recorded_row_count': len(rows),
        'affected_rows': result['affected_rows'],
        'last_insert_id': _shrink(result['last_insert_id']),
        'truncated': result['truncated'],
        'elapsed_ms': result['elapsed_ms'],
    }


# -- parameter handling ----------------------------------------------------

def _error(field, message):
    raise ValidationError({'errors': {field: [message]}})


def _port(value, db_type):
    if value in (None, ''):
        return DEFAULT_PORTS.get(db_type, DEFAULT_PORTS['mysql'])
    if isinstance(value, bool):
        _error('port', '端口必须是 1..65535 的整数')
    try:
        port = int(value)
    except (TypeError, ValueError):
        _error('port', '端口必须是 1..65535 的整数')
    if not 1 <= port <= 65535:
        _error('port', '端口必须是 1..65535 的整数')
    return port


class ConnectionParams:
    """Resolved connection settings, ready for a driver."""

    def __init__(self, *, db_type, host, port, username, database, credential):
        self.db_type = db_type
        self.host = host
        self.port = port
        self.username = username
        self.database = database
        self.credential = credential

    def summary(self):
        """The non-secret part recorded with a step (host/database already rendered)."""
        return {'db_type': self.db_type, 'host': self.host, 'port': self.port,
                'database': self.database}


FIELDS = ('db_type', 'host', 'port', 'username', 'database')


def _connection_fields(source):
    """Read connection fields from a model instance or a submitted mapping."""
    if isinstance(source, dict):
        return {name: source.get(name) for name in FIELDS}
    return {name: getattr(source, name, None) for name in FIELDS}


def _stored_credential(source):
    decrypt = getattr(source, 'decrypt_password', None)
    if decrypt is None:
        return ''
    decoded = decrypt()
    if decoded is None:
        raise DatabaseStepError('密码无法解密，请重新填写')
    return decoded


def resolve_connection_params(source, environment_variables=None, *, credential=None):
    """Render environment variables and return ready-to-use connection settings.

    ``source`` is a ``DatabaseConnection`` or a test-connection draft mapping;
    a mapping carries its own plaintext credential under the ``password`` key.
    ``credential`` overrides that when the caller already holds the plaintext
    (a saved connection's step execution passes it explicitly). A ``SECRET_KEY``
    change can make a stored value unreadable; that is reported instead of
    silently connecting without it.
    """
    fields = _connection_fields(source)
    db_type = fields['db_type']
    if db_type not in DB_TYPES:
        _error('db_type', '数据库类型必须是 mysql 或 postgresql')
    scope = VariableScope(environment=environment_variables or {})
    source_scope = source.get('scope') if isinstance(source, dict) else getattr(source, 'scope', None)

    def resolve(value):
        # Shared environments can be edited separately from global connections.
        # Never let their variables redirect an administrator's credentials.
        if source_scope == 'GLOBAL':
            return value or ''
        return render_text(value or '', scope)

    host = resolve(fields['host']).strip()
    username = resolve(fields['username']).strip()
    database = resolve(fields['database']).strip()
    if not host:
        _error('host', '数据库地址不能为空')
    if '{' in host or '}' in host:
        _error('host', '数据库地址包含未解析的变量')
    if credential is not None:
        raw = credential
    elif isinstance(source, dict):
        raw = source.get('password') or ''
    else:
        raw = _stored_credential(source)
    rendered = resolve(raw)
    return ConnectionParams(
        db_type=db_type, host=host, port=_port(fields.get('port'), db_type),
        username=username, database=database, credential=rendered or '',
    )


# -- drivers ---------------------------------------------------------------

class _Driver:
    """Per-database behaviour that does not change step logic."""

    db_type = ''

    def connect(self, params, timeout):
        raise NotImplementedError

    def prepare(self, connection, timeout):
        """Session settings applied right after connecting."""

    def _fetch(self, cursor):
        if not cursor.description:
            return [], []
        # The buffered driver already knows the count. Convert only kept rows.
        return _rows_from_records(
            [item[0] for item in cursor.description], cursor.fetchmany(ROW_LIMIT))

    def execute(self, connection, sql):
        cursor = connection.cursor()
        try:
            cursor.execute(sql)
            received = cursor.rowcount if cursor.description else 0
            columns, rows = self._fetch(cursor)
            affected = 0 if columns else max(cursor.rowcount, 0)
            # MySQL reports 0 when a statement generated no auto-increment id;
            # the plan's contract is null in that case.
            last_insert_id = getattr(cursor, 'lastrowid', None) or None
        finally:
            _close_quietly(cursor)
        return columns, rows, affected, last_insert_id, received

    def total_rows(self, received):
        return received

    def server_version(self, connection):
        raise NotImplementedError


class _MySQLDriver(_Driver):
    db_type = 'mysql'

    def connect(self, params, timeout):
        import pymysql

        return pymysql.connect(
            host=params.host, port=params.port, database=params.database or None,
            user=params.username or None, connect_timeout=timeout,
            # The socket read/write timeout is the execution budget; ``prepare``
            # lowers it to the timeout the caller actually granted.
            read_timeout=EXECUTE_TIMEOUT, write_timeout=EXECUTE_TIMEOUT,
            autocommit=True, local_infile=False, charset='utf8mb4',
            **{'password': params.credential or ''},
        )

    def prepare(self, connection, timeout):
        # Server-side cap for queries without their own LIMIT; the platform
        # still keeps only ROW_LIMIT rows, so a larger explicit LIMIT is cut.
        cursor = connection.cursor()
        try:
            cursor.execute('SET SESSION sql_select_limit = %s', (ROW_LIMIT + 1,))
        finally:
            _close_quietly(cursor)
        # ``max_execution_time`` makes the server abort a long SELECT with a
        # clear timeout error instead of dropping the connection mid-query.
        # It only bounds read-only statements, so the socket timeout below also
        # stays as the backstop for writes and the transport itself.
        budget_ms = int(min(timeout, EXECUTE_TIMEOUT) * 1000)
        cursor = connection.cursor()
        try:
            cursor.execute('SET SESSION max_execution_time = %s', (budget_ms,))
        finally:
            _close_quietly(cursor)
        connection._read_timeout = min(timeout, EXECUTE_TIMEOUT)
        connection._write_timeout = min(timeout, EXECUTE_TIMEOUT)

    def _fetch(self, cursor):
        if not cursor.description:
            return [], []
        # PyMySQL returns JSON as text and BIT as bytes; use the column type to
        # parse them, matching psycopg's already-decoded values.
        import pymysql.constants.FIELD_TYPE as FIELD

        fields = cursor.description
        columns = _unique_columns([str(item[0]) for item in fields])
        types = [item[1] for item in fields]
        rows = []
        for record in cursor.fetchmany(ROW_LIMIT):
            row = {}
            for name, value, field_type in zip(columns, record, types):
                if field_type == FIELD.JSON and isinstance(value, (str, bytes)):
                    value = _parse_json(value)
                elif field_type == FIELD.BIT:
                    value = _sql_bit(value)
                row[name] = json_value(value)
            rows.append(row)
        return columns, rows

    def total_rows(self, received):
        # At the session cap we cannot tell whether MySQL cut off more rows.
        return None if received == ROW_LIMIT + 1 else received

    def server_version(self, connection):
        return str(connection.get_server_info())


class _PostgresDriver(_Driver):
    db_type = 'postgresql'

    def connect(self, params, timeout):
        import psycopg

        return psycopg.connect(
            host=params.host, port=params.port, dbname=params.database or None,
            user=params.username or None, connect_timeout=timeout, autocommit=True,
            **{'password': params.credential or ''},
        )

    def prepare(self, connection, timeout):
        # The connect timeout only covers the handshake; statement_timeout is
        # what bounds a slow query on this engine. SET does not accept a bound
        # parameter, so the value is formatted - it is already an int.
        cursor = connection.cursor()
        try:
            cursor.execute('SET statement_timeout = %d' % int(timeout * 1000))
        finally:
            _close_quietly(cursor)

    def server_version(self, connection):
        return str(connection.info.server_version)


DRIVERS = {'mysql': _MySQLDriver(), 'postgresql': _PostgresDriver()}


def driver_for(db_type):
    driver = DRIVERS.get(db_type)
    if driver is None:
        raise DatabaseStepError(f'不支持的数据库类型：{db_type}')
    return driver


# Driver text can carry the host, port, user name, database name and internal
# addresses. The user needs enough to fix the connection, so the category is
# kept and the detail is redacted before it leaves the server.
_MYSQL_ERRORS = (
    (1064, 'SQL 语法错误'),
    (1045, '数据库认证失败，请检查用户名和密码'),
    (1044, '当前账号没有访问该数据库的权限'),
    (1049, '数据库不存在'),
    (2003, '无法连接到数据库地址，请检查地址和端口'),
    (2005, '无法解析数据库地址'),
    (1142, '当前账号没有执行该语句的权限'),
    (2013, '数据库连接已中断，请检查网络或延长超时时间'),
    (3024, 'SQL 执行超时'),
)
_POSTGRES_STATES = {
    '28P01': '数据库认证失败，请检查用户名和密码',
    '3D000': '数据库不存在',
    '42501': '当前账号没有执行该语句的权限',
    '42601': 'SQL 语法错误',
    '57014': 'SQL 执行超时',
}
_POSTGRES_ERRORS = (
    ('password authentication failed', '数据库认证失败，请检查用户名和密码'),
    ('role "', '数据库用户不存在或没有权限'),
    ('database "', '数据库不存在'),
    ('connection to server', '无法连接到数据库地址，请检查地址和端口'),
    ('could not translate host name', '无法解析数据库地址'),
    ('statement timeout', 'SQL 执行超时'),
    ('canceling statement', 'SQL 执行超时'),
    ('connection is bad', '数据库连接已中断，请检查网络'),
    ('server closed the connection', '数据库连接已中断，请检查网络'),
    ('permission denied', '当前账号没有执行该语句的权限'),
    ('syntax error', 'SQL 语法错误'),
)


def _driver_message(exc):
    """Turn a driver exception into a message that is safe to show a user.

    Driver text is matched against known categories; anything else becomes a
    generic message. The original exception stays chained for server diagnostics.
    """
    if isinstance(getattr(exc, 'args', None), tuple) and exc.args:
        code = exc.args[0]
        if isinstance(code, int):
            if code == 2013 and isinstance(exc.__context__, TimeoutError):
                return 'SQL 执行超时'
            for number, message in _MYSQL_ERRORS:
                if number == code:
                    return message
    known_state = _POSTGRES_STATES.get(getattr(exc, 'sqlstate', None))
    if known_state:
        return known_state
    text = str(exc)
    lowered = text.lower()
    for needle, message in _POSTGRES_ERRORS:
        if needle in lowered:
            return message
    return '数据库操作失败'


def _open(params, *, timeout):
    driver = driver_for(params.db_type)
    try:
        # The handshake always gets CONNECT_TIMEOUT; ``timeout`` is the
        # execution budget and is applied by ``prepare`` once connected.
        connection = driver.connect(params, CONNECT_TIMEOUT)
    except Exception as exc:  # noqa: BLE001 - driver errors are user-facing
        raise DatabaseStepError(_driver_message(exc)) from exc
    try:
        driver.prepare(connection, timeout)
    except Exception as exc:  # noqa: BLE001
        _close_quietly(connection)
        raise DatabaseStepError(_driver_message(exc)) from exc
    return driver, connection


def _close_quietly(resource):
    """Close without letting a close error replace the original failure."""
    try:
        resource.close()
    except Exception:  # noqa: BLE001 - cleanup must not replace the operation's outcome
        pass


# -- public operations -----------------------------------------------------

def test_connection(params, *, timeout=CONNECT_TIMEOUT):
    """Connect and run ``SELECT 1``; success and failure are both a normal result."""
    started = time.perf_counter()
    try:
        driver, connection = _open(params, timeout=timeout)
    except DatabaseStepError as exc:
        return {'success': False, 'message': str(exc)}
    try:
        cursor = connection.cursor()
        try:
            cursor.execute('SELECT 1')
            cursor.fetchall()
        finally:
            _close_quietly(cursor)
        version = driver.server_version(connection)
    except Exception as exc:  # noqa: BLE001
        return {'success': False, 'message': _driver_message(exc)}
    finally:
        _close_quietly(connection)
    return {
        'success': True,
        'server_version': version,
        'elapsed_ms': round((time.perf_counter() - started) * 1000, 2),
    }


def execute_sql(params, sql, *, timeout=EXECUTE_TIMEOUT):
    """Run one statement and return the plan's result structure."""
    driver, connection = _open(params, timeout=timeout)
    started = time.perf_counter()
    try:
        columns, rows, affected, last_insert_id, received = driver.execute(connection, sql)
    except Exception as exc:  # noqa: BLE001 - each driver raises its own class
        raise DatabaseStepError(_driver_message(exc)) from exc
    finally:
        _close_quietly(connection)
    elapsed = round((time.perf_counter() - started) * 1000, 2)
    truncated = received > ROW_LIMIT
    # ``row_count`` is how many rows this result carries; ``total_row_count`` is
    # the real size of the whole result and stays ``None`` when the driver
    # cannot distinguish the real count from its session cap.
    return {
        'columns': columns,
        'rows': rows,
        'row_count': len(rows),
        'total_row_count': driver.total_rows(received),
        'affected_rows': affected or 0,
        'last_insert_id': last_insert_id,
        'truncated': truncated,
        'elapsed_ms': elapsed,
    }


def split_statements(sql):
    """Split on semicolons; empty fragments from trailing separators are dropped."""
    import sqlparse

    return [item.strip() for item in sqlparse.split(sql or '') if item.strip(' ;\t\r\n')]


def render_sql(sql, scope):
    """Render ``{{...}}`` then ``${...}`` into the statement sent to the server."""
    if not isinstance(sql, str):
        raise DatabaseStepError('SQL 必须是文本')
    protected = _LiteralBraces.protect(sql)
    try:
        rendered = scope.render_text(protected)
    except VariableResolutionError as exc:
        raise DatabaseStepError(
            str(exc) + '；如需按原文发送，请在花括号前加反斜杠') from exc
    rendered = render_dynamic_values(_LiteralBraces.restore(rendered))
    if not rendered.strip():
        raise DatabaseStepError('SQL 不能为空')
    if len(rendered) > MAX_SQL_LENGTH:
        raise DatabaseStepError(f'SQL 长度不能超过 {MAX_SQL_LENGTH} 个字符')
    return rendered


def render_extractors(extractors, scope):
    """Resolve variables inside extractor expressions, keeping their shape."""
    rendered = []
    for extractor in extractors or []:
        if not isinstance(extractor, dict):
            continue
        item = dict(extractor)
        for field in ('name', 'expression'):
            if isinstance(item.get(field), str):
                item[field] = render_text(item[field], scope).strip()
        rendered.append(item)
    return rendered


def execute_one_statement(params, sql, *, timeout=EXECUTE_TIMEOUT):
    """Reject multiple statements, then run the single one."""
    statements = split_statements(sql)
    if len(statements) > 1:
        raise DatabaseStepError('一个步骤只能执行一条语句')
    return execute_sql(params, statements[0] if statements else sql, timeout=timeout)


def run_step(source, config, scope, *, timeout=EXECUTE_TIMEOUT):
    """Render, execute and extract for one database step.

    ``scope`` supplies variables for the SQL and the extractors; connection
    parameters only read its environment. The caller records the outcome.
    """
    config = config or {}
    # Decrypt the saved connection here so a ConnectionParams source (a draft in
    # the debug endpoint) is accepted too, and the secret is never looked up
    # twice with different results.
    credential = _stored_credential(source) if not isinstance(source, dict) else None
    params = resolve_connection_params(source, scope.environment, credential=credential)
    sql = render_sql(config.get('sql', ''), scope)
    result = execute_one_statement(params, sql, timeout=timeout)
    extractors = render_extractors(config.get('extractors'), scope)
    extraction_results, extracted = extract_variables_from_data(
        extraction_root(result), extractors, load_error='没有可提取的数据')
    return {
        'params': params,
        'sql': sql,
        'result': result,
        'extraction_results': extraction_results,
        'extracted': extracted,
    }


def shrink(value):
    """Public alias for the transport conversion of one value."""
    return _shrink(value)


def step_output(result, extracted, *, passed):
    """Value of ``{{steps.<ref>...}}``: the result plus extraction status."""
    return {
        'columns': result['columns'],
        'rows': result['rows'],
        'row_count': result['row_count'],
        'total_row_count': result['total_row_count'],
        'affected_rows': result['affected_rows'],
        'last_insert_id': result['last_insert_id'],
        'truncated': result['truncated'],
        'elapsed_ms': result['elapsed_ms'],
        'extracted': extracted,
        'passed': passed,
    }

