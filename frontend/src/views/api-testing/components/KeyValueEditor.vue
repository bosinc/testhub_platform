<template>
  <div class="key-value-editor" :class="{ 'is-auto-height': autoHeight }">
    <div class="header">
      <div class="column key-column">{{ $t('apiTesting.component.keyValueEditor.key') }}</div>
      <div class="column value-column">{{ $t('apiTesting.component.keyValueEditor.value') }}</div>
      <div class="column description-column">{{ $t('apiTesting.component.keyValueEditor.description') }}</div>
      <div class="column action-column"></div>
    </div>

    <div class="rows">
      <div
        v-for="(row, index) in rows"
        :key="index"
        class="row"
        :class="{ disabled: !row.enabled }"
      >
        <div class="column key-column">
          <el-checkbox v-model="row.enabled" @change="updateValue" />
          <el-input
            v-model="row.key"
            :placeholder="placeholderKey"
           
            @input="updateValue"
          />
        </div>

        <div class="column value-column">
          <el-select
            v-if="showFile || showType"
            :model-value="displayType(row.type)"
            class="row-type-select"
            popper-class="row-type-popper"
            style="width: 100px;"
            @update:model-value="changeType(row, $event)"
          >
            <el-option label="Text" value="text" />
            <el-option v-if="showFile" label="File" value="file" />
            <template v-if="showType">
              <el-option label="Number" value="number" />
              <el-option label="Boolean" value="boolean" />
              <el-option label="JSON" value="json" />
            </template>
          </el-select>
          <el-input
            v-if="!showFile || row.type !== 'file'"
            :model-value="displayValue(row.value)"
            @update:model-value="row.value = $event"
            :placeholder="placeholderValue"
           
            @input="updateValue"
          >
            <template #append>
              <el-button
               
                :icon="MagicStick"
                @click="openDataFactorySelector(index)"
                :title="$t('apiTesting.component.keyValueEditor.referDataFactory')"
                class="data-factory-btn"
              />
            </template>
          </el-input>
          <el-upload
            v-else
            :auto-upload="false"
            :show-file-list="false"
            @change="(file) => handleFileChange(index, file)"
          >
            <el-button>{{ $t('apiTesting.component.keyValueEditor.selectFile') }}</el-button>
          </el-upload>
          <el-tooltip :content="$t('apiTesting.component.keyValueEditor.insertDynamicVariable')" placement="top" v-if="!showFile || row.type !== 'file'">
            <el-button style="margin-left: 5px" @click="openVariableHelper(index)" class="variable-helper-btn">
              <el-icon><MagicStick /></el-icon>
            </el-button>
          </el-tooltip>
          <span v-if="row.type === 'file'" class="file-name">{{ row.value?.filename || row.value }}</span>
        </div>

        <div class="column description-column">
          <el-input
            v-model="row.description"
            :placeholder="$t('apiTesting.component.keyValueEditor.description')"
           
            @input="updateValue"
          />
        </div>
        
        <div class="column action-column">

          <el-button
            type="danger"
            link
            :icon="Delete"
            @click="removeRow(index)"
            :disabled="rows.length <= 1"
          />
        </div>
      </div>
    </div>
    
    <div class="footer">
      <el-button @click="addRow">
        <el-icon><Plus /></el-icon>
        {{ $t('apiTesting.component.keyValueEditor.addRow') }}
      </el-button>
    </div>

    <DataFactorySelector
      v-model="showDataFactorySelector"
      @select="handleDataFactorySelect"
    />

    <el-dialog
      :close-on-press-escape="false"
      :modal="true"
      :destroy-on-close="false"
      v-model="showVariableHelper"
      :title="$t('apiTesting.component.keyValueEditor.variableHelper')"
      :close-on-click-modal="false"
      width="900px"
    >
      <el-tabs tab-position="left" style="height: 450px">
        <el-tab-pane
          v-for="(category, index) in variableCategories"
          :key="index"
          :label="category.label"
        >
          <div style="height: 450px; overflow-y: auto; padding: 10px;">
            <el-table :data="category.variables" style="width: 100%" @row-click="insertVariable" highlight-current-row>
              <el-table-column prop="name" :label="$t('apiTesting.component.keyValueEditor.functionName')" width="150" show-overflow-tooltip>
                <template #default="{ row }">
                  <el-tag>{{ row.name }}</el-tag>
                </template>
              </el-table-column>
              <el-table-column prop="desc" :label="$t('apiTesting.component.keyValueEditor.desc')" min-width="150" />
              <el-table-column prop="syntax" :label="$t('apiTesting.component.keyValueEditor.syntax')" min-width="200" show-overflow-tooltip />
              <el-table-column prop="example" :label="$t('apiTesting.component.keyValueEditor.example')" min-width="200" show-overflow-tooltip />
              <el-table-column :label="$t('apiTesting.component.keyValueEditor.operation')" width="80" fixed="right">
                <template #default="{ row }">
                  <el-button link type="primary">{{ $t('apiTesting.component.keyValueEditor.insert') }}</el-button>
                </template>
              </el-table-column>
            </el-table>
          </div>
        </el-tab-pane>
      </el-tabs>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, watch, onMounted, onBeforeUnmount } from 'vue'
import { useI18n } from 'vue-i18n'
import { Plus, Delete, MagicStick } from '@element-plus/icons-vue'
import DataFactorySelector from '@/components/DataFactorySelector.vue'
import { ElMessage } from 'element-plus'
import { getVariableFunctions } from '@/api/data-factory'
import { canonicalRows, cloneDraft, serializeFile } from '@/utils/requestDraft'

const { t } = useI18n()

const props = defineProps({
  modelValue: {
    type: Object,
    default: () => ({})
  },
  placeholderKey: {
    type: String,
    default: 'Key'
  },
  placeholderValue: {
    type: String,
    default: 'Value'
  },
  showFile: {
    type: Boolean,
    default: false
  },
  showType: {
    type: Boolean,
    default: false
  },
  // 请求页签负责滚动，参数表按行数自然增高，不单独限制或撑满高度。
  autoHeight: {
    type: Boolean,
    default: false
  }
})

const emit = defineEmits(['update:modelValue'])

const rows = ref([])
let unmounted = false
onBeforeUnmount(() => { unmounted = true })
const showDataFactorySelector = ref(false)
const showVariableHelper = ref(false)
const currentRowIndex = ref(0)
const variableCategories = ref([])
const loading = ref(false)

// 加载变量函数
const loadVariableFunctions = async () => {
  try {
    loading.value = true
    console.log('开始加载变量函数...')
    const apiResponse = await getVariableFunctions()
    // console.log('变量函数响应:', apiResponse)
    // console.log('变量函数响应.data:', apiResponse.data)
    
    // 更灵活地处理响应数据结构
    let functionsData = null
    
    // 检查不同可能的数据结构
    if (apiResponse && apiResponse.data) {
      if (Array.isArray(apiResponse.data)) {
        // 后端返回的是数组，直接使用
        functionsData = apiResponse.data
      } else if (apiResponse.data.functions) {
        // 如果data中有functions字段，使用它
        functionsData = apiResponse.data.functions
      } else if (typeof apiResponse.data === 'object') {
        // 如果data是对象但没有functions字段，假设整个对象就是按分类组织的函数
        functionsData = apiResponse.data
      }
    }
    
    if (functionsData) {
      const groupedFunctions = functionsData
      console.log('处理后的 groupedFunctions:', groupedFunctions)

      // 后端已经按分类分组了，直接转换为标签页所需的格式
      if (typeof groupedFunctions === 'object' && !Array.isArray(groupedFunctions)) {
        // 对每个分类进行国际化处理
        const localizedCategories = []
        const categoryMapping = {
          '随机数': t('apiTesting.component.keyValueEditor.categories.randomNumber'),
          '测试数据': t('apiTesting.component.keyValueEditor.categories.testData'),
          '字符串': t('apiTesting.component.keyValueEditor.categories.string'),
          '编码转换': t('apiTesting.component.keyValueEditor.categories.encodingConversion'),
          '加密': t('apiTesting.component.keyValueEditor.categories.encryption'),
          '时间日期': t('apiTesting.component.keyValueEditor.categories.datetime'),
          Crontab: t('apiTesting.component.keyValueEditor.categories.crontab'),
          '未分类': t('apiTesting.component.keyValueEditor.categories.uncategorized')
        }
        Object.entries(groupedFunctions).forEach(([key, variables]) => {
          let localizedLabel = categoryMapping[key] || key
          const categoryKey = key.toLowerCase().replace(/\s+/g, '')
          const i18nKey = `apiTesting.component.keyValueEditor.categories.${categoryKey}`
          try {
            const translated = t(i18nKey)
            if (translated !== i18nKey) {
              localizedLabel = translated
            }
          } catch (e) {
            // 如果国际化失败，使用原始分类名称
          }
          localizedCategories.push({
            label: localizedLabel,
            variables
          })
        })
        variableCategories.value = localizedCategories
      } else if (Array.isArray(groupedFunctions)) {
        // 如果是数组，按分类分组
        const grouped = {}
        
        // 创建分类名称映射表
        const categoryMapping = {
          '随机数': t('apiTesting.component.keyValueEditor.categories.randomNumber'),
          '测试数据': t('apiTesting.component.keyValueEditor.categories.testData'),
          '字符串': t('apiTesting.component.keyValueEditor.categories.string'),
          '编码转换': t('apiTesting.component.keyValueEditor.categories.encodingConversion'),
          '加密': t('apiTesting.component.keyValueEditor.categories.encryption'),
          '时间日期': t('apiTesting.component.keyValueEditor.categories.datetime'),
          'Crontab': t('apiTesting.component.keyValueEditor.categories.crontab'),
          '未分类': t('apiTesting.component.keyValueEditor.categories.uncategorized')
        }
        
        groupedFunctions.forEach(func => {
          const rawCategory = func.category || '未分类'
          // 使用映射表获取正确的分类名称
          const category = categoryMapping[rawCategory] || t('apiTesting.component.keyValueEditor.categories.uncategorized')
          if (!grouped[category]) {
            grouped[category] = []
          }
          grouped[category].push(func)
        })
        
        // 定义固定的分类顺序 ['随机数', '测试数据', '字符串', '编码转换', '加密', '时间日期', 'Crontab', '未分类']
        const categoryOrder = [
          t('apiTesting.component.keyValueEditor.categories.randomNumber'),
          t('apiTesting.component.keyValueEditor.categories.testData'),
          t('apiTesting.component.keyValueEditor.categories.string'),
          t('apiTesting.component.keyValueEditor.categories.encodingConversion'),
          t('apiTesting.component.keyValueEditor.categories.encryption'),
          t('apiTesting.component.keyValueEditor.categories.datetime'),
          t('apiTesting.component.keyValueEditor.categories.crontab'),
          t('apiTesting.component.keyValueEditor.categories.uncategorized')
        ]
        
        // 按固定顺序构建分类列表
        const orderedCategories = []
        categoryOrder.forEach(category => {
          if (grouped[category]) {
            orderedCategories.push({
              label: category,
              variables: grouped[category]
            })
            delete grouped[category]
          }
        })
        
        // 添加剩余的分类（如果有）
        Object.entries(grouped).forEach(([label, variables]) => {
          orderedCategories.push({
            label,
            variables
          })
        })
        
        variableCategories.value = orderedCategories
      }

      console.log('最终变量分类:', variableCategories.value)
    } else {
      console.error('响应数据格式错误，无法找到函数数据')
      console.error('完整响应:', apiResponse)
      // 加载失败时使用本地变量分类数据
      useLocalVariableCategories()
    }
  } catch (error) {
    console.error('加载变量函数失败:', error)
    ElMessage.error(t('apiTesting.interface.loadFunctionsFailed'))
    // 加载失败时使用本地变量分类数据
    useLocalVariableCategories()
  } finally {
    loading.value = false
  }
}

// 使用本地变量分类数据
const useLocalVariableCategories = () => {
  variableCategories.value = [
    {
      label: t('apiTesting.component.keyValueEditor.categories.randomNumber'),
      variables: [
        { name: 'random_int', syntax: '${random_int(min, max, count)}', desc: t('apiTesting.component.keyValueEditor.variables.randomInt'), example: '${random_int(100, 999, 1)}' },
        { name: 'random_float', syntax: '${random_float(min, max, precision, count)}', desc: t('apiTesting.component.keyValueEditor.variables.randomFloat'), example: '${random_float(0, 1, 2, 1)}' },
        { name: 'random_boolean', syntax: '${random_boolean(count)}', desc: t('apiTesting.component.keyValueEditor.variables.randomBoolean'), example: '${random_boolean(1)}' },
        { name: 'random_date', syntax: '${random_date(start_date, end_date, count, date_format)}', desc: t('apiTesting.component.keyValueEditor.variables.randomDate'), example: '${random_date(2024-01-01, 2024-12-31, 1, %Y-%m-%d)}' }
      ]
    },
    {
      label: t('apiTesting.component.keyValueEditor.categories.randomString'),
      variables: [
        { name: 'random_string', syntax: '${random_string(length, char_type, count)}', desc: t('apiTesting.component.keyValueEditor.variables.randomString'), example: '${random_string(8, all, 1)}' },
        { name: 'random_uuid', syntax: '${random_uuid(version, count)}', desc: t('apiTesting.component.keyValueEditor.variables.randomUuid'), example: '${random_uuid(4, 1)}' },
        { name: 'random_mac_address', syntax: '${random_mac_address(separator, count)}', desc: t('apiTesting.component.keyValueEditor.variables.randomMacAddress'), example: '${random_mac_address(:, 1)}' },
        { name: 'random_ip_address', syntax: '${random_ip_address(ip_version, count)}', desc: t('apiTesting.component.keyValueEditor.variables.randomIpAddress'), example: '${random_ip_address(4, 1)}' },
        { name: 'random_sequence', syntax: '${random_sequence(sequence, count, unique)}', desc: t('apiTesting.component.keyValueEditor.variables.randomSequence'), example: '${random_sequence([a,b,c], 1, false)}' }
      ]
    }
  ]
  console.log('使用本地变量分类数据:', variableCategories.value)
}

const displayValue = value => typeof value === 'object' ? JSON.stringify(value) : String(value ?? '')

// 后端默认类型是 string/integer，而编辑器只提供 Text/Number 等选项；
// 显示时做一次映射，避免选择器显示未匹配的原始值（如 "string"）。
const displayType = type => ({ string: 'text', integer: 'number' }[type] || type || 'text')

const changeType = (row, type) => {
  row.type = type
  updateValue()
}
const initializeRows = () => {
  const data = props.modelValue || []
  // Other existing consumers can still provide a dictionary; the request DTO cannot.
  const entries = Array.isArray(data) ? canonicalRows(data) : canonicalRows(Object.entries(data).map(([key, value]) => ({ key, value })))
  rows.value = entries.length ? entries : [{ key: '', value: '', enabled: true, type: 'text', description: '' }]
  showVariableHelper.value = false
  showDataFactorySelector.value = false
}

const updateValue = () => {
  const result = canonicalRows(rows.value.filter(row => row.key || row.value !== '' || row.description || row.enabled === false))
  emit('update:modelValue', cloneDraft(result))
  
  // 如果最后一行有内容，自动添加新行
  const lastRow = rows.value[rows.value.length - 1]
  if (lastRow.key || lastRow.value) {
    addRow()
  }
}

const addRow = () => {
  rows.value.push({
    enabled: true,
    key: '',
    value: '',
    description: '',
    type: 'text',
    file: null
  })
}

const removeRow = (index) => {
  if (rows.value.length > 1) {
    rows.value.splice(index, 1)
    updateValue()
  }
}

const handleFileChange = async (index, file) => {
  const row = rows.value[index]
  try {
    const value = await serializeFile(file.raw)
    if (unmounted || !rows.value.includes(row) || row.type !== 'file') return
    row.value = value
    updateValue()
  } catch { ElMessage.error(t('apiTesting.requestEditor.fileReadFailed')) }
}

const openDataFactorySelector = (index) => {
  currentRowIndex.value = index
  showDataFactorySelector.value = true
}

const handleDataFactorySelect = (record) => {
  const rowIndex = currentRowIndex.value
  if (record && record.output_data) {
    let valueToSet = ''

    if (typeof record.output_data === 'string') {
      valueToSet = record.output_data
    } else if (record.output_data.result) {
      valueToSet = record.output_data.result
    } else if (record.output_data.output_data) {
      valueToSet = record.output_data.output_data
    } else if (typeof record.output_data === 'object') {
      // 检查是否有类似result的字段
      const possibleResultFields = ['result', 'value', 'data', 'output', 'content']
      let foundResult = false
      for (const field of possibleResultFields) {
        if (record.output_data[field] !== undefined) {
          valueToSet = record.output_data[field]
          foundResult = true
          break
        }
      }
      // 如果没有找到可能的结果字段，将整个对象转为JSON字符串
      if (!foundResult) {
        valueToSet = JSON.stringify(record.output_data)
      }
    } else {
      valueToSet = JSON.stringify(record.output_data)
    }

    // 确保valueToSet是字符串类型
    if (typeof valueToSet !== 'string') {
      valueToSet = JSON.stringify(valueToSet)
    }

    rows.value[rowIndex].value = valueToSet
    rows.value[rowIndex].description = t('apiTesting.component.keyValueEditor.fromDataFactory', { name: record.tool_name })
    updateValue()
  }
  showDataFactorySelector.value = false
}

const openVariableHelper = (index) => {
  currentRowIndex.value = index
  showVariableHelper.value = true
}

const insertVariable = (variable) => {
  const rowIndex = currentRowIndex.value
  const example = variable.example

  const currentValue = rows.value[rowIndex].value || ''
  if (!currentValue) {
    rows.value[rowIndex].value = example
  } else {
    rows.value[rowIndex].value = currentValue + example
  }

  ElMessage.success(t('apiTesting.component.keyValueEditor.variableInserted', { name: variable.name }))
  showVariableHelper.value = false
  updateValue()
}

// 监听props.modelValue变化
watch(
  () => props.modelValue,
  () => {
    initializeRows()
  },
  { immediate: true }
)

// 生命周期钩子
onMounted(async () => {
  await loadVariableFunctions()
})

// 暴露rows供父组件访问
defineExpose({
  rows
})
</script>

<style scoped>
.key-value-editor {
  border: 1px solid #e4e7ed;
  border-radius: 4px;
  background: white;
}

.header {
  /* 表头和数据行使用同一套网格，避免列标题与输入框错位。 */
  display: grid;
  grid-template-columns: minmax(100px, 1fr) minmax(260px, 2.4fr) minmax(120px, 1fr) auto;
  column-gap: 12px;
  background: #f5f7fa;
  border-bottom: 1px solid #e4e7ed;
  padding: 8px;
  font-weight: 500;
  font-size: 12px;
  color: #606266;
}

.rows {
  max-height: 300px;
  overflow-y: auto;
}

/* 自适应模式移除行区域上限，超出可用空间时由外层页签统一滚动。 */
.is-auto-height > .rows {
  max-height: none;
  overflow-y: visible;
}

.row {
  display: grid;
  grid-template-columns: minmax(100px, 1fr) minmax(260px, 2.4fr) minmax(120px, 1fr) auto;
  column-gap: 12px;
  border-bottom: 1px solid #f5f7fa;
  padding: 8px;
  min-height: 40px;
  align-items: center;
}

.row:hover {
  background: #fafbfc;
}

.row.disabled {
  opacity: 0.6;
}

.column {
  display: flex;
  align-items: center;
  gap: 8px;
  /* min-width: 0; */
}

.key-column {
  min-width: 0;
}

.action-column {
  /* 操作列只保留图标按钮宽度（约 20px），与描述列之间仅剩 12px 列间距。 */
  min-width: 20px;
  justify-content: flex-end;
  gap: 4px;
}

.row-type-select {
  flex: 0 0 100px;
}

/* 类型选择器、值输入和辅助按钮同列，保持 8px 间距 */
.value-column {
  gap: 8px;
}

.value-column .variable-helper-btn {
  margin-left: 0 !important;
}

/* 输入框填满各自列，操作按钮只占用必要宽度，释放尾部空白。 */
.key-column :deep(.el-input),
.value-column > :deep(.el-input),
.description-column :deep(.el-input) {
  flex: 1;
  min-width: 0;
  width: 100%;
}

.value-column > :deep(.el-upload) {
  flex: 1;
}

.value-column > :deep(.el-upload .el-button) {
  width: 100%;
}

.data-factory-btn {
  background-color: #409eff !important;
  border-color: #409eff !important;
  color: white !important;
}

.data-factory-btn:hover {
  background-color: #66b1ff !important;
  border-color: #66b1ff !important;
}

.variable-helper-btn {
  background-color: #67c23a;
  border-color: #67c23a;
  color: white;
}

.variable-helper-btn:hover {
  background-color: #5daf34;
  border-color: #5daf34;
}

.file-name {
  font-size: 12px;
  color: #606266;
  margin-left: 8px;
}

.footer {
  padding: 5px;
  border-top: 1px solid #f5f7fa;
  background: #fafbfc;
}

/* 变量助手弹窗样式优化 */
:deep(.el-dialog__body) {
  padding: 0;
}

:deep(.el-tabs__content) {
  height: 100%;
}

:deep(.el-tab-pane) {
  height: 100%;
}

:deep(.el-table) {
  font-size: 13px;
}

:deep(.el-table th) {
  background-color: #f5f7fa;
  font-weight: 600;
  color: #303133;
}

:deep(.el-table td) {
  padding: 12px 0;
}

:deep(.el-table .cell) {
  padding: 0 10px;
}

:deep(.el-table__row) {
  cursor: pointer;
}

:deep(.el-table__row:hover) {
  background-color: #f5f7fa;
}

:deep(.el-table__row.current-row) {
  background-color: #ecf5ff;
}
</style>

<style>
/* 类型下拉与选择器同宽，选项不被压缩 */
.row-type-popper {
  width: 100px !important;
  min-width: 100px !important;
}
/* 选项高亮收在圆角容器内，避免选中背景贴边/溢出 */
.row-type-popper .el-select-dropdown {
  padding: 4px;
  overflow: hidden;
  border-radius: 8px;
  box-sizing: border-box;
}
.row-type-popper .el-select-dropdown__list {
  padding: 0;
}
.row-type-popper .el-select-dropdown__item {
  padding-left: 8px;
  padding-right: 8px;
  border-radius: 4px;
}
</style>
