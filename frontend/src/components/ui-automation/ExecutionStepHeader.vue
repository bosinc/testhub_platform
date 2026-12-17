<template>
  <div class="log-header">
    <el-tag :type="step.success ? 'success' : 'danger'" size="small">
      {{ t('uiAutomation.testCase.step') }} {{ step.step_number }}
    </el-tag>
    <span class="log-action">{{ getUiActionLabel(t, step.action_type) }}</span>
    <span class="log-desc">{{ step.description }}</span>
    <!-- 根据本次执行记录显示标识，兼容缺少标记的历史日志 -->
    <el-tag v-if="step.is_prerequisite === true" type="primary" effect="plain" size="small">
      {{ t('uiAutomation.testCase.prerequisite.steps') }}
    </el-tag>
  </div>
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
</style>
