<template>
  <!-- 双栏详情共用同一个模块路径和同一次模块树请求。 -->
  <slot :modulePath="modulePath">
    <span class="testcase-module-path">{{ modulePath }}</span>
  </slot>
</template>

<script setup>
import { computed, shallowRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import api from '@/utils/api'
import { findModulePath } from '@/utils/testcaseListState.mjs'

const props = defineProps({
  module: { type: Object, default: null }
})
const { t } = useI18n()
const moduleTree = shallowRef([])
const nestedModuleProject = computed(() => props.module?.parent_id ? props.module.project_id : null)

// 根模块可以直接展示，子模块复用项目模块树补齐祖先路径。
watch(nestedModuleProject, async (projectId, _, onCleanup) => {
  moduleTree.value = []
  if (!projectId) return

  const controller = new AbortController()
  onCleanup(() => controller.abort())
  try {
    const { data } = await api.get('/testcases/modules/', {
      params: { project: projectId, include_counts: 'false' },
      signal: controller.signal
    })
    if (!controller.signal.aborted) moduleTree.value = data
  } catch {
    // 模块树不可用时，使用详情接口返回的模块名称。
  }
}, { immediate: true })

const modulePath = computed(() => {
  if (!props.module) return t('testcase.noModule')
  const path = findModulePath(moduleTree.value, props.module.id)
  return [...path.slice(0, -1).map(node => node.name), props.module.name].join(' / ')
})
</script>

<style scoped>
.testcase-module-path {
  min-width: 0;
  overflow-wrap: anywhere;
}
</style>
