<template>
  <aside class="tc-attributes">
    <!-- 表单通过插槽提供控件，详情页共用字段顺序并展示只读信息。 -->
    <div class="tc-attr">
      <div class="tc-attr__label">{{ $t('testcase.project') }}</div>
      <slot name="project">
        <div class="tc-attr__value">{{ testCase.project?.name || '-' }}</div>
      </slot>
    </div>

    <div class="tc-attr">
      <div class="tc-attr__label">
        <span v-if="$slots.module" class="tc-required">*</span>{{ $t('testcase.modules') }}
      </div>
      <slot name="module">
        <div class="tc-attr__value">{{ modulePath }}</div>
      </slot>
    </div>

    <div class="tc-attr">
      <div class="tc-attr__label">
        <span v-if="$slots['test-type']" class="tc-required">*</span>{{ $t('testcase.testType') }}
      </div>
      <slot name="test-type">
        <div class="tc-attr__value">{{ testTypeText }}</div>
      </slot>
    </div>

    <!-- 预览模式在表单字段对应的位置显示已保存的值。 -->
    <slot name="maintainer-and-priority">
      <div class="tc-attr">
        <div class="tc-attr__label">{{ $t('testcase.maintainer') }}</div>
        <div class="tc-attr__value">{{ testCase.author?.username || '-' }}</div>
      </div>
      <div class="tc-attr">
        <div class="tc-attr__label">{{ $t('testcase.priority') }}</div>
        <!-- 与用例列表共用全局优先级标签样式。 -->
        <el-tag v-if="priorityText" :class="['priority-tag', testCase.priority]">{{ priorityText }}</el-tag>
        <div v-else class="tc-attr__value">-</div>
      </div>
    </slot>

    <div class="tc-attr tc-attr--inline">
      <div class="tc-attr__label">{{ $t('testcase.automatability') }}</div>
      <slot name="automatability">
        <div class="tc-attr__value">{{ $t(isAutomatable ? 'common.yes' : 'common.no') }}</div>
      </slot>
    </div>

    <div v-if="isAutomatable" class="tc-attr">
      <div class="tc-attr__label">{{ $t('testcase.automation') }}</div>
      <slot name="automation" />
    </div>

    <div class="tc-attr">
      <div class="tc-attr__label">{{ $t('testcase.relatedVersions') }}</div>
      <slot name="versions">
        <div v-if="testCase.versions?.length" class="tc-attr__versions">
          <el-tag
            v-for="version in testCase.versions"
            :key="version.id"
            size="small"
            :type="version.is_baseline ? 'warning' : 'info'"
          >
            {{ version.name }}
          </el-tag>
        </div>
        <div v-else class="tc-attr__value">{{ $t('testcase.noVersion') }}</div>
      </slot>
    </div>

    <template v-if="showTimestamps">
      <div class="tc-attr">
        <div class="tc-attr__label">{{ $t('testcase.createdAt') }}</div>
        <div class="tc-attr__value">{{ formatDate(testCase.created_at) }}</div>
      </div>
      <div class="tc-attr">
        <div class="tc-attr__label">{{ $t('testcase.updatedAt') }}</div>
        <div class="tc-attr__value">{{ formatDate(testCase.updated_at) }}</div>
      </div>
    </template>
  </aside>
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import dayjs from 'dayjs'

const props = defineProps({
  testCase: { type: Object, required: true },
  modulePath: { type: String, default: '' },
  automatability: { type: Boolean, default: undefined },
  showTimestamps: { type: Boolean, default: true }
})
const { t, te } = useI18n()

// 编辑时跟随开关的实时值，预览时读取已保存的用例属性。
const isAutomatable = computed(() => props.automatability ?? props.testCase.automatability)
const testTypeText = computed(() => {
  const key = `testcase.${props.testCase.test_type}`
  return te(key) ? t(key) : '-'
})
const priorityText = computed(() => {
  const key = `testcase.${props.testCase.priority}`
  return te(key) ? t(key) : ''
})
const formatDate = value => (value ? dayjs(value).format('YYYY-MM-DD HH:mm:ss') : '-')
</script>

<style lang="scss" scoped>
.tc-attributes {
  min-width: 0;
  padding: 15px;
  background: var(--el-bg-color);
}

.tc-attr {
  margin-bottom: 15px;

  &:last-child { margin-bottom: 0; }
}

/* 可自动化字段的标签与值保持同一行。 */
.tc-attr--inline {
  display: flex;
  align-items: center;
  gap: 12px;
}

.tc-attr__label {
  margin-bottom: 8px;
  color: var(--el-text-color-regular);
  font-size: 14px;
}

.tc-attr--inline .tc-attr__label {
  margin-bottom: 0;
}

.tc-required {
  margin-right: 4px;
  color: var(--el-color-danger);
}

.tc-attr__value {
  color: var(--el-text-color-primary);
  font-size: 14px;
  line-height: 22px;
  min-height: 22px;
  overflow-wrap: anywhere;
}

.tc-attr__versions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.tc-attr :deep(.el-select),
.tc-attr :deep(.el-tree-select) {
  width: 100%;
}
</style>
