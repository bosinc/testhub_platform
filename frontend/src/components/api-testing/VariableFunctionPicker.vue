<template>
  <el-dialog
    :model-value="modelValue"
    :title="title || $t('apiTesting.component.keyValueEditor.variableHelper')"
    width="860px"
    :close-on-click-modal="false"
    destroy-on-close
    @update:model-value="emit('update:modelValue', $event)"
  >
    <el-tabs tab-position="left" class="function-picker-tabs">
      <el-tab-pane
        v-for="category in categories"
        :key="category.label"
        :label="category.label"
      >
        <el-table
          :data="category.variables"
          style="width: 100%"
          highlight-current-row
          @row-click="choose"
        >
          <el-table-column prop="name" :label="$t('apiTesting.component.keyValueEditor.functionName')" width="150" show-overflow-tooltip>
            <template #default="{ row }">
              <el-tag>{{ row.name }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="desc" :label="$t('apiTesting.component.keyValueEditor.desc')" min-width="150" />
          <el-table-column prop="syntax" :label="$t('apiTesting.component.keyValueEditor.syntax')" min-width="200" show-overflow-tooltip />
          <el-table-column prop="example" :label="$t('apiTesting.component.keyValueEditor.example')" min-width="200" show-overflow-tooltip />
          <el-table-column :label="$t('apiTesting.component.keyValueEditor.operation')" width="80" fixed="right">
            <template #default>
              <el-button link type="primary">{{ $t('apiTesting.component.keyValueEditor.insert') }}</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>
    </el-tabs>
    <el-empty v-if="!categories.length" :image-size="60" :description="$t('apiTesting.common.noData')" />
  </el-dialog>
</template>

<script setup>
/**
 * Dynamic-value picker shared by editors that need `${function()}`.
 *
 * It only reports the chosen example; the caller decides where to insert it.
 */
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { getVariableFunctions } from '@/api/data-factory'

defineProps({
  modelValue: { type: Boolean, default: false },
  title: { type: String, default: '' }
})
const emit = defineEmits(['update:modelValue', 'insert'])
const { t } = useI18n()
const categories = ref([])

const CATEGORY_LABELS = [
  ['随机数', 'randomNumber'], ['测试数据', 'testData'], ['字符串', 'string'],
  ['编码转换', 'encodingConversion'], ['加密', 'encryption'],
  ['时间日期', 'datetime'], ['Crontab', 'crontab'], ['未分类', 'uncategorized']
]

function localizeCategories(grouped) {
  return CATEGORY_LABELS
    .filter(([name]) => grouped[name])
    .map(([name, key]) => ({
      label: t(`apiTesting.component.keyValueEditor.categories.${key}`),
      variables: grouped[name]
    }))
    .concat(Object.entries(grouped)
      .filter(([name]) => !CATEGORY_LABELS.some(([known]) => known === name))
      .map(([name, variables]) => ({ label: name, variables })))
}

async function load() {
  try {
    const { data } = await getVariableFunctions()
    const payload = Array.isArray(data) ? data : data?.functions || data
    if (!payload) return
    if (Array.isArray(payload)) {
      const grouped = {}
      payload.forEach(item => {
        const name = item.category || '未分类'
        if (!grouped[name]) grouped[name] = []
        grouped[name].push(item)
      })
      categories.value = localizeCategories(grouped)
    } else {
      categories.value = localizeCategories(payload)
    }
  } catch {
    categories.value = []
  }
}

function choose(row) {
  emit('insert', row.example || `\${${row.name}()}`)
  emit('update:modelValue', false)
}

onMounted(load)
</script>

<style scoped>
.function-picker-tabs { height: 430px; }
.function-picker-tabs :deep(.el-tabs__content) { height: 100%; overflow-y: auto; padding: 4px; }
</style>
