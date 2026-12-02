const statusTypes = new Map([
  ['PASSED', 'success'],
  ['FAILED', 'warning'],
  ['ERROR', 'danger'],
  ['CANCELLED', 'info'],
  ['SKIPPED', 'info']
])

const stageNames = new Set(['pre_request', 'post_request', 'script'])

export function scriptStageLabel(t, stage) {
  return stageNames.has(stage) ? t(`apiTesting.script.stages.${stage}`) : stage
}

export function executionStatusLabel(t, status) {
  return statusTypes.has(status) ? t(`apiTesting.execution.status.${status}`) : status
}

export function executionStatusType(status) {
  return statusTypes.get(status) || 'info'
}

const errorKeys = new Map([
  ['SCRIPT_RUNTIME_UNAVAILABLE', 'execution.errors.unavailable'],
  ['SCRIPT_TIMEOUT', 'execution.errors.timeout'],
  ['SCRIPT_QUEUE_TIMEOUT', 'execution.errors.queueTimeout'],
  ['SCRIPT_MEMORY_LIMIT', 'execution.errors.memoryLimit'],
  ['SCRIPT_CANCELLED', 'execution.status.CANCELLED'],
  ['EXECUTION_CANCELLED', 'execution.status.CANCELLED'],
  ['EXECUTION_TIMEOUT', 'execution.errors.executionTimeout'],
  ['SCRIPT_PERMISSION_DENIED', 'execution.errors.permissionDenied'],
  ['HTTP_RESPONSE_TOO_LARGE', 'execution.errors.responseTooLarge']
])

// Keep backend messages for field validation and errors without a shared summary.
export function executionErrorSummary(t, error) {
  const key = errorKeys.get(error?.code)
  if (key) return t(`apiTesting.${key}`)
  return error?.message || ''
}

export function executionResponseError(t, data) {
  const error = data?.execution_details?.error
  if (error) return executionErrorSummary(t, error)
  if (data?.code && typeof data.detail === 'string' && !data.errors) {
    return executionErrorSummary(t, { code: data.code, message: data.detail })
  }
  return ''
}
