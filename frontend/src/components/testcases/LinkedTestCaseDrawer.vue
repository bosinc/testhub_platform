<template>
  <el-drawer
    :model-value="modelValue"
    :with-header="false"
    :aria-label="t('testcase.detail')"
    append-to-body
    destroy-on-close
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div v-if="testCases.length" class="linked-test-case-toolbar">
      <el-button
        class="linked-case-edit-button"
        link
        type="primary"
        :icon="EditPen"
        :disabled="busy || !activeTestCase"
        @click="openCaseEditDialog"
      >
        {{ t('common.edit') }}
      </el-button>
      <el-button
        class="linked-case-nav-button"
        :icon="ArrowUp"
        :aria-label="t('common.previous')"
        :disabled="busy || activeIndex <= 0"
        @click="navigate(-1)"
      />
      <span class="linked-case-count">{{ activeIndex + 1 }} / {{ testCases.length }}</span>
      <el-button
        class="linked-case-nav-button"
        :icon="ArrowDown"
        :aria-label="t('common.next')"
        :disabled="busy || activeIndex >= testCases.length - 1"
        @click="navigate(1)"
      />
      <el-button
        class="linked-case-action-button"
        :icon="Plus"
        :disabled="busy"
        :aria-label="t('uiAutomation.testCase.linkCases')"
        @click="emit('link')"
      />
      <el-button
        class="linked-case-action-button"
        type="danger"
        plain
        :icon="Close"
        :disabled="busy || !activeTestCase"
        :aria-label="t('uiAutomation.testCase.unlinkCase')"
        @click="emit('unlink', activeTestCase)"
      >
        {{ t('uiAutomation.testCase.unlinkCase') }}
      </el-button>
    </div>
    <TestCaseDetailPanel v-if="activeTestCase" :test-case="activeTestCase" />
  </el-drawer>
  <!-- 与测试计划执行详情共用编辑弹窗，保存结果由使用方同步到关联用例。 -->
  <TestCaseFormDialog
    v-model="editCaseDialogVisible"
    :test-case-id="editingCaseId"
    @saved="emit('saved', $event)"
  />
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ArrowUp, ArrowDown, Plus, Close, EditPen } from '@element-plus/icons-vue'
import TestCaseDetailPanel from '@/components/testcases/TestCaseDetailPanel.vue'
import TestCaseFormDialog from '@/components/testcases/TestCaseFormDialog.vue'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  testCases: { type: Array, default: () => [] },
  busy: { type: Boolean, default: false }
})
const emit = defineEmits(['update:modelValue', 'link', 'unlink', 'saved'])
const { t } = useI18n()
const activeId = ref(null)
const editCaseDialogVisible = ref(false)
const editingCaseId = ref(null)
const activeIndex = computed(() => props.testCases.findIndex(item => item.id === activeId.value))
const activeTestCase = computed(() => props.testCases[activeIndex.value])

const navigate = offset => {
  const nextCase = props.testCases[activeIndex.value + offset]
  if (nextCase) activeId.value = nextCase.id
}

const openCaseEditDialog = () => {
  if (props.busy || !activeTestCase.value?.id) return
  editingCaseId.value = activeTestCase.value.id
  editCaseDialogVisible.value = true
}

// UI 和接口场景共用导航状态；重新打开时回到首条，解除最后一条关联后关闭抽屉。
watch(() => props.modelValue, visible => {
  if (visible) activeId.value = props.testCases[0]?.id ?? null
  else editCaseDialogVisible.value = false
})
watch(() => props.testCases, cases => {
  if (!cases.some(item => item.id === activeId.value)) activeId.value = cases[0]?.id ?? null
  if (!cases.length && props.modelValue) emit('update:modelValue', false)
}, { immediate: true })
</script>

<style scoped>
.linked-test-case-toolbar {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
}

/* 使用 gap 统一按钮间距，编辑入口固定在工具栏最左侧。 */
.linked-test-case-toolbar > .el-button {
  margin-left: 0;
}

.linked-case-edit-button {
  margin-right: auto;
}

.linked-case-nav-button {
  flex-shrink: 0;
  width: 32px;
  height: 32px;
  padding: 0;
}

.linked-case-action-button {
  height: 32px;
  padding: 0 10px;
}

.linked-case-count {
  /* 较窄抽屉中仍保持页码单行显示，避免挤压切换按钮。 */
  flex-shrink: 0;
  color: var(--el-text-color-secondary);
  font-size: 13px;
  white-space: nowrap;
}
</style>
