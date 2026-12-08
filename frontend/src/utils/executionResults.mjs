// 用例级与步骤级草稿分别比较，列表批量保存只提交用例级字段。
export const caseResultState = row => ({
  status: row.status,
  actual_result: row.actual_result || '',
  comments: row.comments || ''
})

export const stepResultState = row => {
  const results = new Map((row.step_results || []).map(result => [result.step_id, result]))
  return (row.testcase?.steps || []).map(step => ({
    step_id: step.id,
    status: results.get(step.id)?.status || 'untested',
    actual_result: results.get(step.id)?.actual_result || ''
  }))
}

export const hasCaseChanges = (row, saved) => Boolean(row && saved &&
  Object.entries(caseResultState(row)).some(([field, value]) => value !== saved[field]))

export const changedStepResults = (row, saved = []) => {
  const baseline = new Map(saved.map(result => [result.step_id, result]))
  return stepResultState(row).flatMap(result => {
    const previous = baseline.get(result.step_id) || { status: 'untested', actual_result: '' }
    const changes = { step_id: result.step_id }
    for (const field of ['status', 'actual_result']) {
      if (result[field] !== previous[field]) changes[field] = result[field]
    }
    return Object.keys(changes).length > 1 ? [changes] : []
  })
}

export const executionSavePayload = (row, savedCase, savedSteps, { includeSteps = true } = {}) => {
  const payload = hasCaseChanges(row, savedCase) ? caseResultState(row) : {}
  const steps = includeSteps ? changedStepResults(row, savedSteps) : []
  if (steps.length) payload.step_results = steps
  return Object.keys(payload).length ? payload : null
}

// 无步骤或混合通过/跳过等未命中情况不推断；失败优先于阻塞。
export const suggestedCaseStatus = results => {
  if (results.some(step => step.status === 'failed')) return 'failed'
  if (results.some(step => step.status === 'blocked')) return 'blocked'
  if (results.length && results.every(step => step.status === 'passed')) return 'passed'
  if (results.length && results.every(step => step.status === 'skipped')) return 'skipped'
  return null
}

// 站内离开统一处理保存、放弃与关闭提示；失败时保留剩余草稿并取消离开。
export const resolveExecutionDrafts = async ({ rows, isDirty, ask, save, discard }) => {
  const dirty = rows.filter(isDirty)
  if (!dirty.length) return true
  const choice = await ask()
  if (choice === 'discard') {
    dirty.forEach(discard)
    return true
  }
  if (choice !== 'save') return false
  for (const row of dirty) {
    if (!await save(row)) return false
  }
  return true
}
