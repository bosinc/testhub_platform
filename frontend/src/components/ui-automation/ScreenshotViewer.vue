<template>
  <el-image-viewer
    v-if="visible && screenshot?.url"
    :url-list="[screenshot.url]"
    teleported
    @close="closePreview"
  />
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  screenshot: { type: Object, default: null }
})

const emit = defineEmits(['update:modelValue'])

const visible = computed({
  get: () => props.modelValue,
  set: (value) => emit('update:modelValue', value)
})

// 统一由 Element Plus 图片查看器处理关闭，保持调用方的 v-model 状态同步。
const closePreview = () => { visible.value = false }
</script>
