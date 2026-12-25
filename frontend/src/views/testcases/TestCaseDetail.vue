<template>
  <div class="page-container">
    <div class="page-header">
      <h1 class="page-title">{{ $t('testcase.detail') }}</h1>
      <div class="detail-actions">
        <div v-if="currentCaseIndex >= 0" class="case-navigation">
          <el-button
            :icon="ArrowUp"
            :disabled="currentCaseIndex <= 0"
            :aria-label="$t('testcase.previousCase')"
            @click="navigateCase(-1)" />
          <span class="case-navigation__count">{{ displayedCaseIndex + 1 }} / {{ navigationCases.length }}</span>
          <el-button
            :icon="ArrowDown"
            :disabled="currentCaseIndex >= navigationCases.length - 1"
            :aria-label="$t('testcase.nextCase')"
            @click="navigateCase(1)" />
        </div>
        <el-button @click="backToList">{{ $t('common.back') }}</el-button>
      </div>
    </div>

    <div
      v-if="testcase"
      ref="detailCard"
      class="card-container case-detail-layout"
      :aria-busy="isSwitchingCase"
      :inert="isSwitchingCase"
    >
      <TestCaseModulePath :module="testcase.module" v-slot="{ modulePath }">
        <section class="case-information">
          <!-- 用例属性统一在右栏展示。 -->
          <TestCaseDetailPanel :test-case="testcase" hide-meta>
            <template #actions>
              <el-button link type="primary" :icon="EditPen" @click="editDialogVisible = true">
                {{ $t('testcase.edit') }}
              </el-button>
            </template>
          </TestCaseDetailPanel>
        </section>
        <TestCaseAttributes class="case-attributes" :test-case="testcase" :module-path="modulePath">
          <template #automation>
            <AutomationCaseLinks
              :key="testcase.id"
              :test-case-id="testcase.id"
              :links="automationLinks ?? []"
              :load-links-on-mount="!editDialogVisible && !isSwitchingCase"
              readonly
              @update:links="automationLinks = $event"
            />
          </template>
        </TestCaseAttributes>
      </TestCaseModulePath>
    </div>

    <TestCaseFormDialog
      v-if="testcase"
      :key="testcase.id"
      v-model="editDialogVisible"
      :test-case-id="testcase.id"
      :initial-automation-links="automationLinks"
      @saved="applySavedCase"
    />
  </div>
</template>

<script setup>
import { ref, computed, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { ElMessage } from 'element-plus'
import { ArrowUp, ArrowDown, EditPen } from '@element-plus/icons-vue'
import api from '@/utils/api'
import AutomationCaseLinks from '@/components/testcases/AutomationCaseLinks.vue'
import TestCaseAttributes from '@/components/testcases/TestCaseAttributes.vue'
import TestCaseDetailPanel from '@/components/testcases/TestCaseDetailPanel.vue'
import TestCaseFormDialog from '@/components/testcases/TestCaseFormDialog.vue'
import TestCaseModulePath from '@/components/testcases/TestCaseModulePath.vue'

const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const testcase = ref(null)
const detailCard = ref(null)
const editDialogVisible = ref(false)
const navigationCases = ref([])
const automationLinks = ref(null)

const loadNavigationContext = () => {
  try {
    const raw = sessionStorage.getItem('testcase-detail-navigation')
    const context = raw ? JSON.parse(raw) : null
    navigationCases.value = Array.isArray(context?.cases) ? context.cases : []
  } catch {
    navigationCases.value = []
  }
}

const findCaseIndex = id => navigationCases.value.findIndex(item => String(item.id) === String(id))
const currentCaseIndex = computed(() => findCaseIndex(route.params.id))
const displayedCaseIndex = computed(() => {
  const index = findCaseIndex(testcase.value?.id)
  return index >= 0 ? index : currentCaseIndex.value
})
const isSwitchingCase = computed(() => testcase.value !== null && String(testcase.value.id) !== String(route.params.id))

// 新用例展示完成后再回到卡片顶部，加载期间维持原有位置。
watch(() => testcase.value?.id, () => {
  if (detailCard.value) detailCard.value.scrollTop = 0
}, { flush: 'post' })

const applySavedCase = detail => {
  // 保存接口返回完整详情，直接刷新当前预览与属性。
  if (String(detail.id) === String(route.params.id)) testcase.value = detail
}

const returnTo = computed(() => {
  const target = route.query.returnTo
  return Array.isArray(target) ? target[0] : target
})

const backToList = () => {
  if (typeof returnTo.value === 'string' && returnTo.value.startsWith('/ai-generation/')) {
    router.push(returnTo.value)
    return
  }
  router.push('/ai-generation/testcases')
}

const navigateCase = (offset) => {
  const nextIndex = currentCaseIndex.value + offset
  const target = navigationCases.value[nextIndex]
  if (target) router.push({ path: `/ai-generation/testcases/${target.id}`, query: route.query })
}

watch(() => route.params.id, async (id, _, onCleanup) => {
  loadNavigationContext()
  editDialogVisible.value = false
  if (!id) return

  // 保留上一条的卡片，目标详情返回时再一起更新左右栏；快速切换时取消过期请求。
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  try {
    const { data } = await api.get(`/testcases/${id}/`, { signal: controller.signal })
    if (controller.signal.aborted) return

    automationLinks.value = navigationCases.value[currentCaseIndex.value]?.automation_links ?? null
    testcase.value = data
  } catch {
    if (controller.signal.aborted) return

    testcase.value = null
    automationLinks.value = null
    ElMessage.error(t('testcase.fetchDetailFailed'))
  }
}, { immediate: true })
</script>

<style lang="scss" scoped>
.page-container {
  display: flex;
  flex-direction: column;
  height: 100%;
}

/* 内容超出可用高度时只滚动卡片，页头留在原位。 */
.page-header {
  flex-shrink: 0;
}

.card-container.case-detail-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 320px;
  min-height: 0;
  padding: 0;
  overflow-y: auto;
  background: var(--el-bg-color);
}

.case-information {
  min-width: 0;
  padding: 15px;
}

.case-attributes {
  border-left: 1px solid var(--el-border-color-lighter);
}

.detail-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.case-navigation {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-right: 8px;
}

.case-navigation__count {
  min-width: 52px;
  color: var(--el-text-color-secondary);
  text-align: center;
}

@media (max-width: 900px) {
  .card-container.case-detail-layout {
    grid-template-columns: minmax(0, 1fr);
  }

  .case-attributes {
    border-left: 0;
    border-top: 1px solid var(--el-border-color-lighter);
  }
}
</style>
