"""One lifecycle for page, debug, scenario and scheduled HTTP executions."""

from copy import deepcopy
import time
import json

import requests
from rest_framework.exceptions import PermissionDenied, ValidationError

from .execution_results import Redactor
from .request_spec import normalize_request
from .request_transport import (
    Budget, ControlledSession, DEFAULT_REQUEST_TIMEOUT_SECONDS, HTTPPolicyError,
    build_transport, execute_request, prepare_request, prepared_request_summary,
    request_snapshot, resolve_scoped_request,
)
from .scripting import ScriptUnavailable, UnsupportedScriptLanguage, get_script_runtime, run_script
from .scripts.contract import MAX_CHANGES, ProtocolError, pack_body
from .scenario_variables import VariableScope


def run_request_pipeline(dto, *, environment, scope=None, session=None, deadline=None,
                         authorize_script, cancel_check=None, metadata=None):
    from .utils import execute_assertions, extract_response_variables

    started = time.monotonic()
    deadline = deadline if deadline is not None else started + DEFAULT_REQUEST_TIMEOUT_SECONDS
    scope = scope or VariableScope(environment=environment.get('variables', {}))
    dto = normalize_request(dto, check_script_syntax=False)
    active_stages = {name for name, source in dto['scripts'].items() if source.strip()}
    reserved = set(environment.get('base_urls', {}))
    budget = Budget.for_request(deadline, cancel_check)
    owns_session = session is None
    session = session or ControlledSession()
    redactor = Redactor(scope.environment, scope.variables, dto.get('auth'), dto.get('headers'))
    details = {'status': 'PASSED', 'error': None, 'stages': [], 'request_attempted': False,
               'response_complete': False, 'body_truncated': False}
    result = {'execution_details': details, 'request': {}, 'response': None, 'response_payload': None, 'response_time': None,
              'assertions_results': [], 'extraction_results': [], 'extracted_variables': {}}
    runtime = None

    def stage(name, request_view=None, response_view=None, validate_mutations=None):
        budget.check()
        outcome = run_script(
            language=dto['script_language'], source=dto['scripts'][name], stage=name, scope=scope, deadline=deadline,
            authorize_script=authorize_script, request_view=request_view, response_view=response_view,
            metadata=metadata, cancel_check=cancel_check, reserved_names=reserved,
            validate_mutations=validate_mutations, runtime=runtime)
        redactor.journal(outcome.get('journal', []))
        stage_display = outcome.get('display') or {
            key: value for key, value in outcome.items() if key not in ('display', 'executed_script')}
        # HTTP 步骤详情需要展示实际执行的前置/后置脚本，使用已脱敏的执行快照，避免泄露脚本中的敏感值。
        executed_script = outcome.get('executed_script')
        if isinstance(executed_script, dict) and executed_script.get('code'):
            stage_display['executed_script'] = executed_script
        request_mutations = outcome.get('request_mutations')
        if request_mutations:
            stage_display['request_mutations'] = redactor.display(request_mutations)
        details['stages'].append(stage_display)
        if outcome['status'] not in ('PASSED', 'SKIPPED'):
            details['status'], details['error'] = outcome['status'], outcome.get('error')
            if outcome['status'] == 'FAILED':
                result['assertions_results'].append({'name': name, 'passed': False, 'source': 'script',
                                                      'error': (outcome.get('error') or {}).get('message', '')})
            return None
        return outcome

    try:
        budget.check()
        if active_stages:
            # Check runtime availability before any HTTP side effect,
            # including when the first effective hook runs after the response.
            runtime = get_script_runtime(dto['script_language'])
            try:
                authorize_script()
            except PermissionDenied as exc:
                result['preflight_error'] = exc
                raise
        candidate = dto

        def template_mutations(changes):
            nonlocal candidate
            if not isinstance(changes, list) or len(changes) > MAX_CHANGES:
                raise ProtocolError('Invalid mutation journal')
            if not changes:
                return
            candidate = dict(dto)
            for item in changes:
                if (not isinstance(item, dict) or set(item) != {'op', 'name', 'value'}
                        or item['op'] != 'template_set' or item['name'] not in ('method', 'url', 'headers', 'params', 'body')):
                    raise ProtocolError('Invalid template mutation')
                candidate[item['name']] = item['value']
            candidate = normalize_request(candidate, check_script_syntax=False)
            before_reserved = {row['key'].lower(): row for row in dto['headers']
                               if row['key'].lower() in ('host', 'content-length', 'transfer-encoding')}
            after_reserved = {row['key'].lower(): row for row in candidate['headers']
                              if row['key'].lower() in ('host', 'content-length', 'transfer-encoding')}
            if before_reserved != after_reserved:
                raise ProtocolError('Script cannot mutate reserved transport headers')
            old_files = lambda body: body if body.get('type') == 'binary' else [
                row for row in body.get('data', []) if isinstance(row, dict) and row.get('type') == 'file'
            ] if body.get('type') == 'form-data' else []
            if candidate['body']['type'] != dto['body']['type'] or old_files(candidate['body']) != old_files(dto['body']):
                raise ProtocolError('Script cannot change file boundaries or body type')

        if stage('pre_request', request_view=dto if 'pre_request' in active_stages else None,
                 validate_mutations=template_mutations) is None:
            return result
        dto = candidate
        resolved, base_url = resolve_scoped_request(dto, base_url=environment['base_url'],
                                                   base_urls=environment.get('base_urls'), variables=scope)
        transport = build_transport(resolved, base_url=base_url)
        prepared = prepare_request(session, transport)
        result['request'] = prepared_request_summary(prepared, transport)
        if result['request']['body_truncated']:
            # Keep the original body available to later scenario references.
            result['request_body_bytes'] = prepared.body or b''
        budget.check()
        details['request_attempted'] = True
        sent = execute_request(resolved, base_url=base_url, session=session, prepared=prepared,
                               transport=transport, budget=budget, request_summary=result['request'])
        result['request'] = sent['request']
        response = sent['response']
        result['response'], result['response_time'] = response, sent['response_time']
        details['response_complete'] = True
        budget.check()
        response_text = response.text

        # Share the parsed response (or its error) across rules, history and step outputs.
        try:
            parsed, parse_error = json.loads(response_text), None
        except ValueError as exc:
            parsed, parse_error = None, exc.with_traceback(None)

        def load_response_json():
            if parse_error is not None:
                raise parse_error.with_traceback(None)
            return parsed

        result['response_payload'] = {'headers': dict(response.headers), 'body': response_text,
                                      'json': parsed}
        budget.check()
        for assertion in resolved['assertions']:
            if assertion.get('type') == 'response_time':
                assertion['actual_time'] = sent['response_time']
        result['assertions_results'] = execute_assertions(
            response, resolved['assertions'], response_text=response_text, load_json=load_response_json)
        budget.check()
        extractions, extracted = extract_response_variables(response, resolved['extractors'], load_json=load_response_json)
        scope.variables.update(deepcopy(extracted))
        result['extraction_results'], result['extracted_variables'] = extractions, extracted
        if any(not item['passed'] for item in result['assertions_results']) or any(not item['success'] for item in extractions):
            details['status'] = 'FAILED'
            details['error'] = {'code': 'ASSERTION_OR_EXTRACTION_FAILED', 'message': (
                '断言未通过：' + '、'.join(item.get('name') or '未命名断言' for item in result['assertions_results'] if not item['passed'])
                if any(not item['passed'] for item in result['assertions_results']) else '变量提取失败')}
        budget.check()
        if 'post_request' in active_stages:
            try:
                view = request_snapshot(prepared, dto['body']['type'])
                response_view = {'status_code': response.status_code, 'reason': response.reason,
                                 'headers': dict(response.headers), 'body': pack_body(response.content),
                                 'encoding': response.encoding or response.apparent_encoding or 'utf-8',
                                 'elapsed_ms': sent['response_time']}
            except ProtocolError:
                details.update(status='ERROR', error={'code': 'SCRIPT_CONTEXT_TOO_LARGE', 'message': '请求或响应正文超过脚本快照限额'})
                return result
        else:
            view = response_view = None
        stage('post_request', request_view=view, response_view=response_view)
    except HTTPPolicyError as exc:
        response = result['response']
        status_code = response.status_code if response is not None else exc.status_code
        headers = dict(response.headers) if response is not None else exc.response_headers
        result['response_payload'] = None
        details.update(status='CANCELLED' if exc.code == 'EXECUTION_CANCELLED' else 'ERROR',
                       error={'code': exc.code, 'message': str(exc)}, response_complete=False,
                       body_truncated=exc.body_truncated, status_code=status_code, response_headers=headers,
                       body_preview=exc.preview.decode('utf-8', 'replace'))
    except PermissionDenied:
        details.update(status='ERROR', error={'code': 'SCRIPT_PERMISSION_DENIED', 'message': '执行授权已失效'})
    except ProtocolError as exc:
        details.update(status='ERROR', error={'code': 'SCRIPT_CONTEXT_TOO_LARGE', 'message': str(exc)})
    except UnsupportedScriptLanguage as exc:
        result['preflight_error'] = exc
        details.update(status='ERROR', error={'code': str(exc.detail['code']), 'message': str(exc.detail['detail'])})
    except ScriptUnavailable as exc:
        details.update(status='ERROR', error={'code': exc.code, 'message': str(exc)})
    except (ValidationError, requests.RequestException, ValueError, TypeError) as exc:
        details.update(status='ERROR', error={'code': 'INVALID_REQUEST_MUTATION' if isinstance(exc, ValidationError) else 'HTTP_REQUEST_ERROR',
                                               'message': _error_message(getattr(exc, 'detail', exc))})
        if isinstance(exc, ValidationError):
            result['validation_errors'] = exc.detail
    finally:
        if owns_session:
            session.close()
        elapsed = time.monotonic()
        details.update(duration_ms=(elapsed - started) * 1000, wire_bytes=budget.wire_bytes,
                       decoded_bytes=budget.decoded_bytes, deadline_exceeded=elapsed >= deadline,
                       deadline_overrun_ms=max(0, (elapsed - deadline) * 1000))
        redactor.observe(scope.variables)
        redactor.observe(scope.environment)
        details.update(redactor.display(details))
        result['display'] = redactor.display({
            'request_data': result['request'], 'response_data': result['response_payload'],
            'assertions_results': result['assertions_results'], 'extraction_results': result['extraction_results'],
            'extracted_variables': result['extracted_variables']})
        result['display']['execution_details'] = details
    return result


def _error_message(value):
    if isinstance(value, dict):
        return '；'.join(_error_message(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return '；'.join(_error_message(item) for item in value)
    return str(value)


def save_request_history(api_request, snapshot, user, result, scheduled_task=None):
    from .models import RequestHistory
    response = result.get('response')
    details = result['execution_details']
    display = result['display']
    return RequestHistory.objects.create(
        request=api_request, environment_id=snapshot['id'], executed_by=user, scheduled_task=scheduled_task,
        request_data=display['request_data'], response_data=display['response_data'],
        status_code=response.status_code if response is not None else details.get('status_code'),
        response_time=result['response_time'], assertions_results=display['assertions_results'],
        error_message=(details.get('error') or {}).get('message', ''), execution_details=display['execution_details'])
