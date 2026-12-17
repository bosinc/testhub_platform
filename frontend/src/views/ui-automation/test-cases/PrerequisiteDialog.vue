<template>
  <el-dialog
    v-model="visible"
    :title="dependents.length ? label('referenced', { count: dependents.length }) : label('select')"
    :width="dependents.length ? 'min(520px, 96vw)' : 'min(1300px, 96vw)'"
    :class="{ 'ui-case-selector-dialog': !dependents.length }"
    modal-class="ui-case-selector-overlay"
    align-center
    append-to-body
    destroy-on-close
    :close-on-click-modal="false"
  >
    <!-- 已被引用的用例不能再配置前置，仅列出引用它的主用例。 -->
    <template v-if="dependents.length">
      <el-alert type="warning" show-icon :closable="false" :title="label('noNesting')" />
      <el-scrollbar max-height="50vh">
        <div v-for="item in dependents" :key="item.id" class="reference">
          {{ item.name }} (#{{ item.id }})
        </div>
      </el-scrollbar>
    </template>
    <TestCaseSelector
      v-else
      v-model="draft"
      v-model:dragging="dragging"
      :tree="tree"
      :selected-loading="loading"
      :disabled-reason="reason"
    />
    <template #footer>
      <el-button v-if="dependents.length" @click="visible = false">{{ t('uiAutomation.common.close') }}</el-button>
      <template v-else>
        <el-button @click="visible = false">{{ t('uiAutomation.common.cancel') }}</el-button>
        <el-button type="primary" :disabled="loading || dragging" @click="apply">{{ t('uiAutomation.common.confirm') }}</el-button>
      </template>
    </template>
  </el-dialog>
</template>

<script setup>
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessage } from 'element-plus'
import TestCaseSelector from '@/components/ui-automation/TestCaseSelector.vue'
import { getTestCaseTree } from '@/api/ui_automation'
import { getTestCaseTreeNodes } from '@/utils/ui-automation'

const props = defineProps({
  caseId: { type: Number, required: true },
  project: { type: [String, Number], required: true },
  modelValue: { type: Array, default: () => [] },
  dependents: { type: Array, default: () => [] }
})
const emit = defineEmits(['update:modelValue'])
const { t } = useI18n()
const label = (key, params) => t(`uiAutomation.testCase.prerequisite.${key}`, params)
const visible = ref(false)
const loading = ref(false)
const dragging = ref(false)
const tree = ref([])
const draft = ref([])

const reason = node => {
  if (node.type === 'folder') return ''
  if (node.id === props.caseId) return label('self')
  if (node.has_prerequisites) return label('nested')
  if (!node.steps_count) return label('noSteps')
  return ''
}

let treeRequest = 0
const open = async () => {
  const request = ++treeRequest
  visible.value = true
  if (props.dependents.length) return
  dragging.value = false
  draft.value = []
  tree.value = []
  loading.value = true
  try {
    const { data } = await getTestCaseTree({ project: props.project, prerequisite_candidates: 1 })
    if (!visible.value || request !== treeRequest) return
    tree.value = data
    // 详情只返回 id 和名称，按原执行顺序从候选树补齐优先级等展示字段。
    const candidates = new Map(getTestCaseTreeNodes(data, 'testCase').map(node => [node.id, node]))
    draft.value = props.modelValue.map(item => candidates.get(item.id) || item)
  } catch {
    if (!visible.value || request !== treeRequest) return
    visible.value = false
    ElMessage.error(label('loadFailed'))
  } finally {
    if (request === treeRequest) loading.value = false
  }
}
defineExpose({ open })

// 仅在确认时更新编辑草稿，跟随主用例的保存操作一起提交。
const apply = () => {
  emit('update:modelValue', draft.value.map(({ id, name }) => ({ id, name })))
  visible.value = false
}
</script>

<style scoped>
.reference { padding: 8px 0; overflow-wrap: anywhere; }
</style>
