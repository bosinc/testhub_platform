<template>
  <div class="log-header">
    <el-tag :type="step.skipped ? 'info' : (step.success ? 'success' : 'danger')" size="small">
      {{ t('uiAutomation.testCase.step') }} {{ step.step_number }}
    </el-tag>
    <span class="log-action">{{ getUiActionLabel(t, step.action_type) }}</span>
    <span class="log-desc">{{ step.description }}</span>
    <el-tag v-if="step.skipped" type="info" effect="plain" size="small">
      {{ t('uiAutomation.testCase.stepSkipped') }}
    </el-tag>
    <!-- 根据本次执行记录显示标识，兼容缺少标记的历史日志 -->
    <el-tag v-if="step.is_prerequisite === true" type="primary" effect="plain" size="small">
      {{ t('uiAutomation.testCase.prerequisite.steps') }}
    </el-tag>
  </div>
  <div v-if="step.skipped" class="skip-reason">
    {{ step.skip_reason || t('uiAutomation.testCase.conditionNotMet') }}
  </div>
  <!-- 保留剪贴板文本的换行和空格，便于从执行日志中复制。 -->
  <pre v-if="step.action_type === 'readClipboard' && step.success && typeof step.result === 'string'" class="clipboard-result">{{ step.result }}</pre>
</template>

<script setup>
import { useI18n } from 'vue-i18n'
import { getUiActionLabel } from '@/utils/ui-automation'

defineProps({
  step: { type: Object, required: true }
})

const { t } = useI18n()
</script>

<style scoped>
.log-header {
  display: flex;
  align-items: center;
  gap: 10px;
}

.log-header > .el-tag {
  flex-shrink: 0;
}

.log-action {
  font-weight: 500;
  color: #606266;
}

.log-desc {
  flex: 1;
  min-width: 0;
  overflow-wrap: anywhere;
  color: #909399;
  font-size: 14px;
}

.skip-reason {
  margin: 6px 0 0 0;
  color: var(--el-color-info);
  font-size: 13px;
  white-space: pre-wrap;
}

.clipboard-result {
  margin: 6px 0 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
</style>
