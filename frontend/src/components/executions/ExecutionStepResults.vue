<template>
  <div class="execution-steps">
    <table v-if="steps.length" class="step-results-table">
      <colgroup><col class="number-column" /><col /><col /><col /><col class="status-column" /></colgroup>
      <thead><tr>
        <th>{{ $t('testcase.stepNumber') }}</th>
        <th>{{ $t('testcase.stepDescription') }}</th>
        <th>{{ $t('testcase.expectedResult') }}</th>
        <th>{{ $t('execution.actualResult') }}</th>
        <th>{{ $t('execution.stepExecutionResult') }}</th>
      </tr></thead>
      <tbody>
        <tr v-for="(step, index) in steps" :key="step.id">
          <td class="step-number">{{ index + 1 }}</td>
          <td class="step-text">{{ step.action || '-' }}</td>
          <td class="step-text">{{ step.expected || '-' }}</td>
          <td>
            <el-input
              :model-value="rows[index].actual_result"
              type="textarea" :autosize="{ minRows: 2, maxRows: 12 }" resize="vertical"
              :disabled="disabled" :placeholder="$t('execution.stepActualResultPlaceholder')"
              :aria-label="`${$t('execution.actualResult')} ${index + 1}`"
              @update:model-value="value => update(step.id, 'actual_result', value)" />
          </td>
          <td>
            <div class="step-status" :class="`step-status--${rows[index].status}`">
              <template v-if="rows[index].status === 'untested'">
                <span class="step-quick-actions">
                  <el-button link :disabled="disabled" :title="$t('execution.passed')"
                    :aria-label="$t('execution.passed')" @click="update(step.id, 'status', 'passed')">
                    <el-icon><CircleCheckFilled /></el-icon>
                  </el-button>
                  <el-button link :disabled="disabled" :title="$t('execution.failed')"
                    :aria-label="$t('execution.failed')" @click="update(step.id, 'status', 'failed')">
                    <el-icon><CircleCloseFilled /></el-icon>
                  </el-button>
                </span>
                <span class="status-divider" />
              </template>
              <el-dropdown trigger="click" :disabled="disabled"
                @visible-change="visible => setDropdownVisible(step.id, visible)"
                @command="value => update(step.id, 'status', value)">
                <el-button link class="status-trigger" :disabled="disabled"
                  :aria-label="`${$t('execution.stepExecutionResult')} ${index + 1}: ${$t(`execution.${rows[index].status}`)}`">
                  <template v-if="rows[index].status !== 'untested'">
                    <el-icon><component :is="statusIcons[rows[index].status]" /></el-icon>
                    <span>{{ $t(`execution.${rows[index].status}`) }}</span>
                  </template>
                  <el-icon class="status-chevron">
                    <component :is="openDropdownStep === step.id ? ArrowUpBold : ArrowDownBold" />
                  </el-icon>
                </el-button>
                <template #dropdown>
                  <el-dropdown-menu>
                    <el-dropdown-item v-for="status in statuses" :key="status" :command="status">
                      <span class="step-status" :class="`step-status--${status}`">
                        <el-icon><component :is="statusIcons[status]" /></el-icon>
                        {{ $t(`execution.${status}`) }}
                      </span>
                    </el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
            </div>
          </td>
        </tr>
      </tbody>
    </table>
    <p v-else>{{ $t('execution.noData') }}</p>
  </div>
</template>

<script setup>
import { computed, h, ref } from 'vue'
import { ArrowDownBold, ArrowUpBold, CircleCheckFilled, CircleCloseFilled, RemoveFilled } from '@element-plus/icons-vue'
import { stepResultState } from '@/utils/executionResults.mjs'

const props = defineProps({
  steps: { type: Array, default: () => [] },
  modelValue: { type: Array, default: () => [] },
  disabled: { type: Boolean, default: false }
})
const emit = defineEmits(['update:modelValue', 'status-change'])
const statuses = ['passed', 'failed', 'blocked', 'skipped']
// 跳过图标在步骤行与菜单中共用：实心圆比例与其他状态一致，白色右箭头表示跳过。
const StepSkippedIcon = () => h('svg', {
  xmlns: 'http://www.w3.org/2000/svg', viewBox: '0 0 24 24', 'aria-hidden': 'true'
}, [
  h('circle', { cx: 12, cy: 12, r: 10.5, fill: 'currentColor' }),
  h('path', { d: 'm12 6-2 2 2.5 2.5H6v3h6.5L10 16l2 2 6-6z', fill: 'var(--el-color-white, #fff)' })
])
const statusIcons = { passed: CircleCheckFilled, failed: CircleCloseFilled, blocked: RemoveFilled, skipped: StepSkippedIcon }
const rows = computed(() => stepResultState({ testcase: { steps: props.steps }, step_results: props.modelValue }))
const openDropdownStep = ref(null)

// 跟随菜单实际开合，选中、点击外部或按 Esc 收起时也同步恢复向下箭头。
const setDropdownVisible = (stepId, visible) => {
  if (visible) openDropdownStep.value = stepId
  else if (openDropdownStep.value === stepId) openDropdownStep.value = null
}

// 发出新数组以便父级比较草稿；只有状态变化才触发整体结果预选。
const update = (stepId, field, value) => {
  if (props.disabled || rows.value.find(row => row.step_id === stepId)?.[field] === value) return
  const next = rows.value.map(row => row.step_id === stepId ? { ...row, [field]: value } : row)
  emit('update:modelValue', next)
  if (field === 'status') emit('status-change', next)
}
</script>

<style scoped>
.execution-steps { overflow-x: auto; }
.step-results-table { width: 100%; min-width: 760px; table-layout: fixed; border-collapse: collapse; }
.number-column { width: 58px; }
.status-column { width: 150px; }
th, td { padding: 16px 12px; text-align: left; vertical-align: top; border-bottom: 1px solid var(--el-border-color-light); }
th { background: var(--el-fill-color-light); font-weight: 600; color: var(--el-text-color-regular); }
.step-number { text-align: center; }
.step-text { white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.7; }
.step-status { display: inline-flex; align-items: center; gap: 8px; white-space: nowrap; }
/* 两个快捷按钮单独紧凑排列，保留与分隔线、下拉按钮之间的间距。 */
.step-quick-actions { display: inline-flex; align-items: center; gap: 4px; }
.step-status--untested, .step-status--skipped { color: var(--el-text-color-secondary); }
.step-status--passed { color: var(--el-color-success); }
.step-status--failed { color: var(--el-color-danger); }
.step-status--blocked { color: var(--el-color-warning); }
.step-status .el-button, .status-trigger { color: inherit; margin: 0; }
.step-status .el-dropdown { color: inherit; }
.step-status .el-icon { font-size: 19px; }
.step-status .status-chevron { font-size: 14px; }
.step-status--untested .status-chevron { color: var(--el-text-color-primary); }
.status-trigger :deep(span) { gap: 6px; }
.status-divider { height: 18px; width: 1px; background: var(--el-border-color); }
</style>
