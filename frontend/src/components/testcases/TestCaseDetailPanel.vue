<template>
  <div class="test-case-detail-panel">
    <div class="case-title-row">
      <div class="case-heading">
        <span class="case-id">{{ testCase.id ?? '-' }}</span>
        <span class="case-title">{{ testCase.title || '-' }}</span>
      </div>
      <!-- 编辑、历史等业务操作由使用方提供，详情组件只负责展示。 -->
      <div v-if="$slots.actions" class="case-title-actions">
        <slot name="actions" />
      </div>
    </div>
    <div v-if="!hideMeta" class="case-meta-grid">
      <div><span>{{ $t('testcase.priority') }}</span>{{ priorityText }}</div>
      <div><span>{{ $t('testcase.testType') }}</span>{{ testTypeText }}</div>
      <div><span>{{ $t('testcase.maintainer') }}</span>{{ testCase.author?.username || '-' }}</div>
      <div><span>{{ $t('testcase.project') }}</span>{{ testCase.project_name || testCase.project?.name || '-' }}</div>
      <div class="case-module">
        <span>{{ $t('testcase.owningModule') }}</span>
        <TestCaseModulePath :module="testCase.module" />
      </div>
    </div>
    <div class="case-section">
      <h3>{{ $t('testcase.preconditions') }}</h3>
      <p>{{ displayText(testCase.preconditions) }}</p>
    </div>
    <div class="case-section">
      <h3>{{ $t('testcase.steps') }}</h3>
      <!-- 执行页面提供步骤结果表，其他入口仍使用原只读步骤展示。 -->
      <slot name="steps">
        <TestCaseStepEditor v-if="testCase.steps?.length" :model-value="testCase.steps" readonly />
        <p v-else>{{ $t('execution.noData') }}</p>
      </slot>
    </div>
    <div class="case-section">
      <h3>{{ $t('testcase.notes') }}</h3>
      <div
        v-if="safeNotes"
        class="notes-content"
        :class="{ 'notes-content--previewable': previewNoteImages }"
        v-html="safeNotes"
        @click="previewNoteImage"
      ></div>
      <p v-else>{{ $t('execution.noData') }}</p>
    </div>
    <div v-if="testCase.description" class="case-section">
      <h3>{{ $t('testcase.caseDescription') }}</h3>
      <p>{{ displayText(testCase.description) }}</p>
    </div>
    <el-image-viewer
      v-if="previewImageUrl"
      :url-list="[previewImageUrl]"
      teleported
      @close="previewImageUrl = ''"
    />
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import TestCaseStepEditor from '@/components/testcases/TestCaseStepEditor.vue'
import TestCaseModulePath from '@/components/testcases/TestCaseModulePath.vue'

const props = defineProps({
  testCase: { type: Object, required: true },
  hideMeta: { type: Boolean, default: false },
  previewNoteImages: { type: Boolean, default: true }
})
const { t } = useI18n()
const previewImageUrl = ref('')

// 复用面板切换用例时关闭上一条的图片预览。
watch(() => props.testCase.id, () => { previewImageUrl.value = '' })

// 枚举值直接复用用例文案，未知值沿用占位符。
const priorities = ['low', 'medium', 'high', 'critical']
const testTypes = ['functional', 'integration', 'api', 'ui', 'performance', 'security']
const priorityText = computed(() => priorities.includes(props.testCase.priority)
  ? t(`testcase.${props.testCase.priority}`) : '-')
const testTypeText = computed(() => testTypes.includes(props.testCase.test_type)
  ? t(`testcase.${props.testCase.test_type}`) : '-')

// 备注支持富文本图片，先限制可渲染标签和图片来源，避免直接渲染任意 HTML。
const safeNotes = computed(() => {
  const parsed = new DOMParser().parseFromString(props.testCase.notes || '', 'text/html')
  const allowedTags = new Set(['B', 'STRONG', 'I', 'EM', 'U', 'UL', 'OL', 'LI', 'P', 'H2', 'H3', 'BR', 'FONT', 'IMG'])
  const cleanNode = node => {
    for (const child of [...node.childNodes]) {
      if (child.nodeType !== Node.ELEMENT_NODE) {
        if (child.nodeType !== Node.TEXT_NODE) child.remove()
        continue
      }
      if (!allowedTags.has(child.tagName)) {
        cleanNode(child)
        child.replaceWith(...child.childNodes)
        continue
      }
      [...child.attributes].forEach(attribute => {
        const isImageSource = child.tagName === 'IMG' && attribute.name === 'src' && (
          /^data:image\/(png|jpeg|gif|webp);base64,/i.test(attribute.value) || /^\/media\//.test(attribute.value)
        )
        const isFontSize = child.tagName === 'FONT' && attribute.name === 'size' && /^[1-7]$/.test(attribute.value)
        if (!isImageSource && !isFontSize) child.removeAttribute(attribute.name)
      })
      if (child.tagName === 'IMG' && !child.hasAttribute('src')) child.remove()
      else cleanNode(child)
    }
  }
  cleanNode(parsed.body)
  return parsed.body.innerHTML
})

// 详情页沿用备注图片点击放大，预览图片从已清洗的内容中获取。
const previewNoteImage = event => {
  if (props.previewNoteImages && event.target.tagName === 'IMG') {
    previewImageUrl.value = event.target.src
  }
}

// 历史用例用 <br> 保存换行；转换为纯文本展示，避免直接渲染用例中的 HTML。
const displayText = value => value ? String(value).replace(/<br\s*\/?>/gi, '\n') : t('execution.noData')
</script>

<style scoped>
.test-case-detail-panel {
  container-type: inline-size;
}

.test-case-detail-panel,
.case-heading {
  min-width: 0;
}

.case-title-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--el-border-color-light);
}

.case-heading {
  display: flex;
  /* 标题换行时，ID 仍与标题首行对齐。 */
  align-items: baseline;
  gap: 8px;
  flex: 1 1 auto;
  min-width: 0;
}

.case-id {
  color: var(--el-text-color-secondary);
  flex: 0 0 auto;
  padding: 2px 7px;
  border-radius: 4px;
  background: var(--el-fill-color-light);
  font-size: 14px;
  line-height: 18px;
}

.case-title {
  flex: 1 1 auto;
  min-width: 0;
  color: var(--el-text-color-primary);
  font-size: 18px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.case-title-actions {
  display: flex;
  align-items: center;
  flex: 0 0 auto;
  min-width: max-content;
  white-space: nowrap;
}

.case-meta-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  padding: 10px 0;
  border-bottom: 1px solid var(--el-border-color-light);
}

.case-meta-grid div {
  display: flex;
  gap: 8px;
  min-width: 0;
  color: var(--el-text-color-primary);
  font-size: 14px;
  overflow-wrap: anywhere;
}

.case-meta-grid > div > span:first-child {
  flex: 0 0 auto;
  color: var(--el-text-color-secondary);
}

.case-module {
  grid-column: 1 / -1;
}

.case-section {
  padding-top: 18px;
}

.case-section h3 {
  margin: 0 0 9px;
  color: var(--el-text-color-primary);
  font-size: 14px;
  font-weight: 600;
}

.case-section p {
  margin: 0;
  color: var(--el-text-color-regular);
  font-size: 13px;
  line-height: 1.7;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.notes-content {
  color: var(--el-text-color-regular);
  font-size: 13px;
  line-height: 1.7;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.notes-content :deep(img) {
  display: block;
  max-width: 100%;
  height: auto;
  margin: 8px 0;
}

.notes-content--previewable :deep(img) {
  max-width: min(480px, 100%);
  max-height: 320px;
  object-fit: contain;
  cursor: zoom-in;
}

@media (max-width: 768px) {
  .case-title-row {
    flex-direction: column;
  }

  .case-meta-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}

/* 按预览区域的实际宽度显示三列，模块路径与项目同排并占两列。 */
@container (min-width: 540px) {
  .case-meta-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }

  .case-module {
    grid-column: span 2;
  }
}
</style>
