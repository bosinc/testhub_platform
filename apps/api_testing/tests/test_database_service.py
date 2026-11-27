"""Database service unit tests: value conversion, limits and drivers.

No real database is used. The two driver entry points are replaced where a
test needs to see the arguments (``pymysql.connect`` / ``psycopg.connect``) or
to feed rows back (``_open``). Real-engine behaviour is verified manually.
"""

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from .. import database_service
from ..database_service import (
    DatabaseStepError,
    _shrink,
    execute_sql,
    extraction_root,
    json_value,
    record_payload,
    result_payload,
    render_sql,
    resolve_connection_params,
    run_step,
    test_connection,
)
from ..scenario_variables import VariableScope

class FakeCursor:
    def __init__(self, *, description=None, rows=(), rowcount=None, lastrowid=None):
        self.description = description
        self._rows = list(rows)
        self.rowcount = len(self._rows) if rowcount is None else rowcount
        self.lastrowid = lastrowid
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))

    def fetchall(self):
        return list(self._rows)

    def fetchmany(self, size):
        return self._rows[:size]

    def close(self):
        pass


class FakeConnection:
    def __init__(self, cursor=None):
        self._cursor = cursor or FakeCursor()
        self.closed = False

    def cursor(self, *args, **kwargs):
        return self._cursor

    def close(self):
        self.closed = True


class FakeDriver:
    """Returns canned rows and records the connection settings it received."""

    db_type = 'mysql'
    # MySQL caps the transfer server-side, so a truncated result has no known
    # total; tests that need one opt in through the constructor.
    complete_results = False

    def __init__(self, *, description=None, rows=(), affected=0, lastrowid=None,
                 complete_results=None):
        self.description = description
        self.rows = rows
        self.affected = affected
        self.lastrowid = lastrowid
        if complete_results is not None:
            self.complete_results = complete_results

    def execute(self, connection, sql):
        columns = [item[0] for item in self.description] if self.description else []
        return (columns, list(self.rows[:database_service.ROW_LIMIT]), self.affected,
                self.lastrowid, len(self.rows))

    def total_rows(self, received):
        if self.complete_results:
            return received
        return database_service._MySQLDriver().total_rows(received)

    def server_version(self, connection):
        return '8.0.36'


def fake_open(driver):
    def _open(params, *, timeout):
        connection = FakeConnection()
        _open.calls.append({'params': params, 'timeout': timeout, 'connection': connection})
        return driver, connection

    _open.calls = []
    return _open


def params(**overrides):
    values = {'db_type': 'mysql', 'host': 'db.local', 'port': 3306,
              'username': 'tester', 'database': 'orders'}
    values.update(overrides)
    return database_service.ConnectionParams(credential='pwd', **values)


class ValueConversionTests(SimpleTestCase):
    def test_rows_of_the_plan_convert_to_json_values(self):
        cases = [
            (None, None),
            (True, True),
            (7, 7),
            (1.5, 1.5),
            ('text', 'text'),
            (Decimal('1234.50'), 1234.5),
            (Decimal('3'), 3),
            (Decimal('1234567890123456'), '1234567890123456'),
        ]
        for value, expected in cases:
            with self.subTest(value=value):
                self.assertEqual(json_value(value), expected)

    def test_dates_and_binary_follow_the_conversion_table(self):
        from datetime import date, datetime, time, timedelta

        self.assertEqual(json_value(datetime(2026, 1, 2, 3, 4, 5)), '2026-01-02 03:04:05')
        self.assertEqual(json_value(date(2026, 1, 2)), '2026-01-02')
        self.assertEqual(json_value(time(3, 4, 5)), '03:04:05')
        self.assertEqual(json_value(timedelta(hours=1, minutes=2, seconds=3)), '01:02:03')
        self.assertEqual(json_value(b'abc'), 'abc')
        self.assertEqual(json_value(b'\xff\xfe'), 'fffe')
        self.assertEqual(json_value(float('nan')), 'nan')
        self.assertEqual(json_value({'a': [1]}), {'a': [1]})

    def test_large_integers_become_strings_only_for_transport(self):
        snowflake = 1234567890123456789
        self.assertEqual(json_value(snowflake), snowflake)
        self.assertEqual(_shrink(snowflake), str(snowflake))
        self.assertEqual(_shrink(2 ** 53 - 1), 2 ** 53 - 1)
        self.assertEqual(_shrink({'id': snowflake}), {'id': str(snowflake)})

    def test_duplicate_columns_are_suffixed(self):
        self.assertEqual(
            database_service._unique_columns(['id', 'id', 'name', 'id']),
            ['id', 'id_2', 'name', 'id_3'])


class ResultShapeTests(SimpleTestCase):
    def test_select_result_has_rows_and_no_affected_count(self):
        driver = FakeDriver(description=[('cnt',), ('revenue',)],
                            rows=[{'cnt': 3, 'revenue': 1234.5}])
        with patch('apps.api_testing.database_service._open', fake_open(driver)):
            result = execute_sql(params(), 'SELECT COUNT(*) cnt, SUM(amount) revenue FROM orders')
        self.assertEqual(result['columns'], ['cnt', 'revenue'])
        self.assertEqual(result['row_count'], 1)
        self.assertEqual(result['affected_rows'], 0)
        self.assertIsNone(result['last_insert_id'])
        self.assertFalse(result['truncated'])

    def test_write_result_reports_affected_rows_and_insert_id(self):
        driver = FakeDriver(affected=1, lastrowid=1002)
        with patch('apps.api_testing.database_service._open', fake_open(driver)):
            result = execute_sql(params(), "INSERT INTO orders (amount) VALUES (1)")
        self.assertEqual(result['columns'], [])
        self.assertEqual(result['rows'], [])
        self.assertEqual(result['affected_rows'], 1)
        self.assertEqual(result['last_insert_id'], 1002)
        # Without a result set the extraction root is the write summary.
        self.assertEqual(extraction_root(result),
                         {'affected_rows': 1, 'last_insert_id': 1002})

    def test_more_than_one_thousand_rows_are_truncated(self):
        driver = FakeDriver(description=[('id',)], rows=[{'id': index} for index in range(1001)])
        with patch('apps.api_testing.database_service._open', fake_open(driver)):
            result = execute_sql(params(), 'SELECT id FROM orders')
        self.assertEqual(result['row_count'], 1000)
        self.assertTrue(result['truncated'])
        # MySQL stops the transfer at the cap, so the real size is unknown.
        self.assertIsNone(result['total_row_count'])

    def test_drivers_convert_only_kept_rows_and_report_known_total(self):
        for db_type in ('postgresql', 'mysql'):
            with self.subTest(db_type=db_type):
                cursor = FakeCursor(description=[('id', 3)],
                                    rows=[(index,) for index in range(1500)])
                cursor.fetchall = MagicMock(side_effect=AssertionError('fetchmany expected'))
                connection = FakeConnection(cursor)
                driver = database_service.driver_for(db_type)
                # MySQL can return more than its session cap with an explicit LIMIT.
                with patch.object(database_service, '_open', return_value=(driver, connection)):
                    result = execute_sql(params(db_type=db_type), 'SELECT id FROM orders LIMIT 1500')
                self.assertEqual(result['row_count'], 1000)
                self.assertEqual(result['total_row_count'], 1500)
                self.assertTrue(result['truncated'])

    def test_an_untruncated_result_total_equals_its_row_count(self):
        driver = FakeDriver(description=[('id',)], rows=[{'id': 1}, {'id': 2}])
        with patch('apps.api_testing.database_service._open', fake_open(driver)):
            result = execute_sql(params(), 'SELECT id FROM orders')
        self.assertEqual(result['row_count'], 2)
        self.assertEqual(result['total_row_count'], 2)
        self.assertFalse(result['truncated'])

    def test_record_keeps_one_hundred_rows_and_cuts_long_text(self):
        driver = FakeDriver(description=[('id',), ('body',), ('big',)],
                            rows=[{'id': index, 'body': 'x' * 5000,
                                   'big': 1234567890123456789} for index in range(150)])
        with patch('apps.api_testing.database_service._open', fake_open(driver)):
            result = execute_sql(params(), 'SELECT * FROM orders')
        record = record_payload(result)
        self.assertEqual(record['row_count'], 150)
        self.assertEqual(len(record['rows']), 100)
        self.assertEqual(record['rows'][0]['body'], 'x' * 4000)
        self.assertEqual(record['rows'][0]['big'], '1234567890123456789')


class SqlRenderingTests(SimpleTestCase):
    def setUp(self):
        self.scope = VariableScope(environment={'tenant': 'acme'}, variables={'user_id': 7})

    def test_placeholders_are_replaced_as_text(self):
        self.assertEqual(
            render_sql("SELECT * FROM orders WHERE user_id = {{vars.user_id}} "
                       "AND tenant = '{{env.tenant}}'", self.scope),
            "SELECT * FROM orders WHERE user_id = 7 AND tenant = 'acme'")

    def test_whole_placeholder_is_still_text(self):
        self.assertEqual(render_sql('SELECT {{vars.user_id}}', self.scope), 'SELECT 7')

    def test_escaped_braces_are_literal(self):
        self.assertEqual(render_sql(r"SELECT '\{{ name }}'", self.scope),
                         "SELECT '{{ name }}'")

    def test_missing_variable_fails_and_never_runs(self):
        with self.assertRaises(DatabaseStepError) as raised:
            render_sql('SELECT {{vars.absent}}', self.scope)
        self.assertIn('vars.absent', str(raised.exception))

    def test_dynamic_values_are_evaluated_after_variables(self):
        rendered = render_sql("SELECT '{{env.tenant}}', '${random_int(1, 1)}'", self.scope)
        self.assertTrue(rendered.startswith("SELECT 'acme', '1'"))

    def test_multiple_statements_are_rejected(self):
        service = database_service
        with patch.object(service, 'execute_sql') as execute:
            with self.assertRaises(DatabaseStepError):
                service.execute_one_statement(params(), 'SELECT 1; SELECT 2;')
        execute.assert_not_called()
        # A trailing separator is allowed and still counts as one statement.
        self.assertEqual(len(service.split_statements('SELECT 1;')), 1)
        self.assertEqual(service.split_statements(''), [])


class ConnectionParameterTests(SimpleTestCase):
    def test_host_and_database_render_from_environment_variables(self):
        resolved = resolve_connection_params(
            {'db_type': 'mysql', 'host': '{{env.db_host}}', 'username': 'u',
             'database': '{{db_name}}', 'password': 'secret'},
            {'db_host': 'db.internal', 'db_name': 'orders'})
        self.assertEqual(resolved.host, 'db.internal')
        self.assertEqual(resolved.database, 'orders')
        # Step output and loop variables have no meaning in a connection.
        for template in ('{{steps.1.host}}', '{{loop.item.host}}'):
            with self.subTest(template=template):
                with self.assertRaises(database_service.DatabaseStepError):
                    resolve_connection_params({'db_type': 'mysql', 'host': template}, {})

    def test_port_defaults_by_type_and_is_validated(self):
        self.assertEqual(resolve_connection_params(
            {'db_type': 'mysql', 'host': 'h'}, {}).port, 3306)
        self.assertEqual(resolve_connection_params(
            {'db_type': 'postgresql', 'host': 'h'}, {}).port, 5432)
        from rest_framework.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            resolve_connection_params({'db_type': 'mysql', 'host': 'h', 'port': 70000}, {})

    def test_unreadable_stored_password_is_reported(self):
        class Connection:
            db_type = 'mysql'
            host = 'h'
            port = 3306
            username = 'u'
            database = 'd'

            def decrypt_password(self):
                return None

        with self.assertRaises(DatabaseStepError) as raised:
            resolve_connection_params(Connection(), {})
        self.assertIn('无法解密', str(raised.exception))

    def test_saved_connection_password_is_decrypted(self):
        from ..models import DatabaseConnection

        connection = DatabaseConnection(
            scope='GLOBAL', name='x', db_type='mysql', host='h', port=3306,
            username='u', database='d')
        connection.set_password('p@ss')
        self.assertNotEqual(connection.encrypted_password, 'p@ss')
        self.assertEqual(connection.decrypt_password(), 'p@ss')
        self.assertTrue(connection.has_password)
        self.assertEqual(resolve_connection_params(connection, {}).credential, 'p@ss')

    def test_global_connection_parameters_cannot_be_redirected_by_environment(self):
        from rest_framework.exceptions import ValidationError

        source = {'scope': 'GLOBAL', 'db_type': 'mysql', 'host': 'db.local',
                  'password': '{{literal-password}}'}
        resolved = resolve_connection_params(source, {'literal-password': 'another-value'})
        self.assertEqual(resolved.credential, '{{literal-password}}')
        with self.assertRaises(ValidationError):
            resolve_connection_params({**source, 'host': '{{env.db_host}}'},
                                      {'db_host': 'another.local'})


class DriverTests(SimpleTestCase):
    def test_mysql_connects_with_autocommit_and_the_row_cap(self):
        cursor = FakeCursor()
        connection = FakeConnection(cursor)
        connection.get_server_info = lambda: '8.0.36'
        with patch('pymysql.connect', return_value=connection) as connect:
            outcome = test_connection(params())
        self.assertTrue(outcome['success'])
        self.assertEqual(outcome['server_version'], '8.0.36')
        self.assertIs(connect.call_args.kwargs['autocommit'], True)
        self.assertIs(connect.call_args.kwargs['local_infile'], False)
        self.assertEqual(cursor.executed[0][0], 'SET SESSION sql_select_limit = %s')
        self.assertEqual(cursor.executed[0][1], (database_service.ROW_LIMIT + 1,))
        # The socket budget follows the granted execution time, not the connect timeout.
        self.assertEqual(connection._read_timeout, database_service.CONNECT_TIMEOUT)

    def test_postgres_connects_with_autocommit_and_statement_timeout(self):
        cursor = FakeCursor()
        connection = FakeConnection(cursor)
        connection.info = MagicMock(server_version='16.2')
        with patch('psycopg.connect', return_value=connection) as connect:
            outcome = test_connection(params(db_type='postgresql', port=5432))
        self.assertTrue(outcome['success'])
        self.assertIs(connect.call_args.kwargs['autocommit'], True)
        # SET does not accept a placeholder, so the value is inlined as an int.
        self.assertEqual(cursor.executed[0][0],
                         f'SET statement_timeout = {database_service.CONNECT_TIMEOUT * 1000}')
        self.assertIsNone(cursor.executed[0][1])

    def test_failed_connection_is_a_normal_result(self):
        with patch('pymysql.connect', side_effect=RuntimeError('Access denied')):
            outcome = test_connection(params())
        self.assertFalse(outcome['success'])
        # Driver text is not echoed: it can carry the host, user and database.
        self.assertEqual(outcome['message'], '数据库操作失败')

    def test_known_mysql_errors_keep_their_category_without_the_detail(self):
        import pymysql

        exc = pymysql.err.OperationalError(
            1045, "Access denied for user 'tester'@'10.0.0.8' (using password: YES)")
        self.assertEqual(database_service._driver_message(exc),
                         '数据库认证失败，请检查用户名和密码')
        unreachable = pymysql.err.OperationalError(
            2003, "Can't connect to MySQL server on 'db.internal' ([Errno 61])")
        self.assertEqual(database_service._driver_message(unreachable),
                         '无法连接到数据库地址，请检查地址和端口')

    def test_connection_strings_never_leak_through_a_message(self):
        import pymysql

        exc = pymysql.err.OperationalError(
            2003, "Can't connect to MySQL server on 'db.internal:3306' ([Errno 61])")
        message = database_service._driver_message(exc)
        for secret in ('db.internal', '3306', 'tester'):
            self.assertNotIn(secret, message)

    # -- regressions found by running against a real MySQL 8 instance --------
    def test_mysql_json_column_is_parsed_instead_of_left_as_text(self):
        # PyMySQL returns a JSON column as a string; it must be parsed so it
        # matches a PostgreSQL value and an HTTP response body.
        import pymysql.constants.FIELD_TYPE as FIELD

        cursor = FakeCursor(
            description=(('meta', FIELD.JSON, None, None, None, None, True),),
            rows=(('{"k": 1, "n": [2, 3]}',),),
        )
        columns, rows, affected, last_insert_id, _ = database_service._MySQLDriver().execute(
            FakeConnection(cursor), 'SELECT meta FROM orders')
        self.assertEqual(columns, ['meta'])
        self.assertEqual(rows, [{'meta': {'k': 1, 'n': [2, 3]}}])
        self.assertEqual(affected, 0)
        self.assertIsNone(last_insert_id)

    def test_mysql_malformed_json_column_keeps_the_text(self):
        import pymysql.constants.FIELD_TYPE as FIELD

        cursor = FakeCursor(
            description=(('meta', FIELD.JSON, None, None, None, None, True),),
            rows=(('not json',),),
        )
        _, rows, _, _, _ = database_service._MySQLDriver().execute(
            FakeConnection(cursor), 'SELECT meta FROM orders')
        self.assertEqual(rows, [{'meta': 'not json'}])

    def test_mysql_update_reports_null_insert_id(self):
        # UPDATE/DELETE leave lastrowid at 0; the contract is null, not 0.
        cursor = FakeCursor(rowcount=1, lastrowid=0)
        columns, rows, affected, last_insert_id, _ = database_service._MySQLDriver().execute(
            FakeConnection(cursor), 'UPDATE orders SET note = 1')
        self.assertEqual((columns, rows), ([], []))
        self.assertEqual(affected, 1)
        self.assertIsNone(last_insert_id)

    def test_mysql_insert_keeps_its_insert_id(self):
        cursor = FakeCursor(rowcount=1, lastrowid=1002)
        _, _, affected, last_insert_id, _ = database_service._MySQLDriver().execute(
            FakeConnection(cursor), 'INSERT INTO orders (amount) VALUES (1)')
        self.assertEqual(affected, 1)
        self.assertEqual(last_insert_id, 1002)

    def test_mysql_bit_column_becomes_an_integer(self):
        import pymysql.constants.FIELD_TYPE as FIELD

        cursor = FakeCursor(
            description=(('flag', FIELD.BIT, None, None, None, None, True),),
            rows=((b'\x05',),),
        )
        _, rows, _, _, _ = database_service._MySQLDriver().execute(
            FakeConnection(cursor), 'SELECT flag FROM orders')
        self.assertEqual(rows, [{'flag': 5}])

    def test_prepare_applies_the_execution_timeout_to_the_socket(self):
        # ``timeout`` is the execution budget and must lower the socket
        # read/write timeout; before this the driver kept the connect timeout.
        cursor = FakeCursor()
        connection = FakeConnection(cursor)
        connection.get_server_info = lambda: '8.0.36'
        database_service._MySQLDriver().prepare(connection, 3)
        self.assertEqual(connection._read_timeout, 3)
        self.assertEqual(connection._write_timeout, 3)

    def test_connect_handshake_always_uses_the_connect_timeout(self):
        cursor = FakeCursor()
        connection = FakeConnection(cursor)
        connection.get_server_info = lambda: '8.0.36'
        with patch('pymysql.connect', return_value=connection) as connect:
            database_service._open(params(), timeout=30)
        self.assertEqual(connect.call_args.kwargs['connect_timeout'],
                         database_service.CONNECT_TIMEOUT)
        self.assertEqual(connection._read_timeout, 30)

    def test_driver_error_during_execution_is_raised_as_step_error(self):
        driver = FakeDriver()
        driver.execute = MagicMock(side_effect=RuntimeError('syntax error'))
        with patch('apps.api_testing.database_service._open', fake_open(driver)):
            with self.assertRaises(DatabaseStepError) as raised:
                execute_sql(params(), 'SELEC 1')
        # The fake's RuntimeError text contains "syntax error", so the known
        # category is used; the driver's raw text never reaches the caller.
        self.assertEqual(str(raised.exception), 'SQL 语法错误')

    def test_a_failing_close_does_not_replace_the_execution_error(self):
        cursor = FakeCursor()
        cursor.execute = MagicMock(side_effect=RuntimeError('syntax error with internal details'))
        cursor.close = MagicMock(side_effect=RuntimeError('cursor close failed'))
        connection = FakeConnection(cursor)
        connection.close = MagicMock(side_effect=RuntimeError('connection close failed'))
        driver = database_service._MySQLDriver()
        with patch.object(database_service, '_open', return_value=(driver, connection)):
            with self.assertRaises(DatabaseStepError) as raised:
                execute_sql(params(), 'SELEC 1')
            probe = test_connection(params())
        self.assertEqual(str(raised.exception), 'SQL 语法错误')
        self.assertEqual(probe, {'success': False, 'message': 'SQL 语法错误'})
        self.assertEqual(connection.close.call_count, 2)
        self.assertEqual(cursor.close.call_count, 2)

    def test_postgres_statement_timeout_message_is_redacted(self):
        from psycopg.errors import QueryCanceled

        exc = QueryCanceled('canceling statement due to statement timeout for private_job')
        self.assertEqual(database_service._driver_message(exc), 'SQL 执行超时')


class RunStepTests(SimpleTestCase):
    def test_run_step_renders_executes_and_extracts(self):
        driver = FakeDriver(description=[('cnt',), ('revenue',)],
                            rows=[{'cnt': 3, 'revenue': Decimal('1234.50')}])
        source = {'db_type': 'mysql', 'host': 'db.local', 'port': 3306,
                  'username': 'u', 'database': 'd', 'password': 'x'}
        scope = VariableScope(environment={'tenant': 'acme'}, variables={'user_id': 7})
        extractors = [{'name': 'order_count0', 'expression': '$[0].cnt'},
                      {'name': 'total_revenue', 'expression': '$[0].revenue'}]
        with patch('apps.api_testing.database_service._open', fake_open(driver)):
            outcome = run_step(source, {'sql': 'SELECT 1', 'extractors': extractors}, scope)
        self.assertEqual(outcome['sql'], 'SELECT 1')
        self.assertEqual(outcome['extracted'], {'order_count0': 3, 'total_revenue': 1234.5})
        self.assertTrue(all(item['success'] for item in outcome['extraction_results']))
        self.assertEqual(result_payload(outcome['result'])['rows'],
                         [{'cnt': 3, 'revenue': 1234.5}])
