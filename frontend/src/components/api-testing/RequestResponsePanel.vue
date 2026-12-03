<template>
  <ResizableSplitPane
    class="request-response-panel"
    direction="vertical"
    :show-second="Boolean(response)"
    :default-ratio="0.5"
    :min-size="requestHeaderHeight"
    :second-min-size="responseHeaderHeight"
    :max-size="Infinity"
    :max-ratio="0"
  >
    <template #first>
      <RequestEditor
        ref="editorRef"
        v-bind="$attrs"
        :model-value="modelValue"
        :environment="environment"
        :show-base-url-tag="showBaseUrlTag"
        @update:model-value="emit('update:modelValue', $event)"
        @header-height-change="requestHeaderHeight = $event"
      >
        <template v-for="(_, name) in $slots" #[name]="slotProps">
          <slot :name="name" v-bind="slotProps || {}" />
        </template>
      </RequestEditor>
    </template>
    <template #second>
      <ResponseViewer :response="response" :result-placement="resultPlacement" fill-height @header-height-change="responseHeaderHeight = $event" />
    </template>
  </ResizableSplitPane>
</template>

<script setup>
import { ref } from 'vue'
import ResizableSplitPane from '@/components/ResizableSplitPane.vue'
import RequestEditor from './RequestEditor.vue'
import ResponseViewer from './ResponseViewer.vue'

defineOptions({ inheritAttrs: false })

defineProps({
  modelValue: { type: Object, required: true },
  environment: { type: Object, default: null },
  response: { type: Object, default: null },
  // 显式传给响应面板，避免作为请求编辑器的透传属性。
  resultPlacement: { type: String, default: 'top' },
  showBaseUrlTag: { type: Boolean, default: true }
})
const emit = defineEmits(['update:modelValue'])
const editorRef = ref(null)
// 两侧均可收至页签栏，最小高度以实际渲染尺寸为准，兼容请求地址换行。
const requestHeaderHeight = ref(0)
const responseHeaderHeight = ref(0)

defineExpose({
  // 供页面把数据工厂/变量片段插入当前草稿字段
  insertText: (...args) => editorRef.value?.insertText?.(...args)
})
</script>

<style scoped>
.request-response-panel {
  /* 外层只分配可用高度，滚动交给请求和响应各自的页签内容。 */
  flex: 1;
  min-height: 0;
  min-width: 0;
}
</style>
