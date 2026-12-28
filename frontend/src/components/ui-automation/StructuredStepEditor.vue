<template>
  <div class="structured-step-editor">
    <div v-if="showToolbar" class="steps-toolbar">
      <span>{{ title || t('uiAutomation.stepEditor.title') }} ({{ prerequisites.length + modelValue.length }})</span>
      <el-button size="default" @click="addStep">{{ t('uiAutomation.testCase.addStep') }}</el-button>
    </div>
    <!-- 每条前置引用只占一行，不参与主用例步骤的拖拽和展开。 -->
    <section v-for="(item, index) in prerequisites" :key="item.id" class="step-row prerequisite-step">
      <header class="step-header">
        <el-icon class="step-lock" :title="t('uiAutomation.testCase.prerequisite.title')"><Lock /></el-icon>
        <span class="step-number">{{ index + 1 }}</span>
        <span class="prerequisite-source" :title="item.name">{{ item.name }}</span>
        <el-button size="default" text type="danger" :title="t('uiAutomation.testCase.prerequisite.unlink')" @click="unlinkPrerequisite(item.id)">
          {{ t('uiAutomation.common.delete') }}
        </el-button>
      </header>
    </section>
    <draggable v-model="localSteps" :item-key="getStepKey" handle=".drag-handle" @change="emitSteps">
      <template #item="{ element, index }">
        <section class="step-row" :class="{ expanded: element.expanded }">
          <header class="step-header">
            <el-icon class="drag-handle"><Rank /></el-icon>
            <span class="step-number">{{ prerequisites.length + index + 1 }}</span>
            <!-- 步骤描述放在摘要行，折叠后仍可查看和编辑。 -->
            <el-input v-model="element.description" class="description-field" size="default" :aria-label="t('uiAutomation.stepEditor.description')" :placeholder="t('uiAutomation.stepEditor.description')" @input="emitSteps" />
            <el-button size="default" text @click="element.expanded = !element.expanded; emitSteps()" :aria-expanded="Boolean(element.expanded)" :aria-label="t(element.expanded ? 'uiAutomation.stepEditor.collapseStep' : 'uiAutomation.stepEditor.expandStep')">
              <el-icon><ArrowUp v-if="element.expanded" /><ArrowDown v-else /></el-icon>
            </el-button>
            <el-button
              size="default"
              text
              type="danger"
              :icon="Delete"
              :title="t('uiAutomation.common.delete')"
              :aria-label="t('uiAutomation.common.delete')"
              @click="removeStep(index)"
            />
          </header>
          <div v-if="element.expanded" class="step-content">
            <!-- 动作、定位和动作参数共用列线，较长的值可以跨列。 -->
            <div class="step-fields">
              <el-form-item :label="t('uiAutomation.stepEditor.action')" label-position="top">
                <el-select :model-value="element.action_type" size="default" :placeholder="t('uiAutomation.testCase.selectAction')" @change="action => onActionChange(element, action)">
                  <el-option v-for="action in actions" :key="action.value" :label="action.label" :value="action.value" />
                </el-select>
              </el-form-item>

              <template v-if="needsElement(element)">
                <el-form-item v-if="pages.length" :label="t('uiAutomation.stepEditor.page')" label-position="top">
                  <ElementPageSelect
                    :model-value="getStepPageId(element)"
                    :options="pages"
                    size="default"
                    :placeholder="t('uiAutomation.testCase.selectPage')"
                    @change="(id, name) => onPageChange(element, id, name)"
                  />
                </el-form-item>
                <el-form-item :class="pages.length ? 'field-last' : 'field-span-two'" :label="t('uiAutomation.stepEditor.element')" label-position="top">
                  <el-select
                    :model-value="element.element_id"
                    class="element-selector"
                    size="default"
                    filterable
                    fit-input-width
                    popper-class="element-selector-popper"
                    clearable
                    :loading="elementsLoading"
                    :placeholder="t('uiAutomation.testCase.selectElement')"
                    @visible-change="visible => onElementSelectorVisible(element, visible)"
                    @change="id => onElementChange(element, id)"
                  >
                    <el-option v-for="item in getElementsForStep(element)" :key="item.id" :label="elementOptionLabel(item)" :value="item.id" />
                  </el-select>
                </el-form-item>
                <el-form-item :label="t('uiAutomation.stepEditor.locatorStrategy')" label-position="top">
                  <el-select v-model="element.locator_strategy" size="default" :disabled="hasElement(element)" @change="onLocatorChange(element)">
                    <el-option v-for="strategy in strategies" :key="strategy" :label="strategy" :value="strategy" />
                  </el-select>
                </el-form-item>
                <el-form-item :class="{ 'field-span-two': element.locator_strategy !== 'role' }" :label="t('uiAutomation.element.locatorExpression')" label-position="top">
                  <el-input v-model="element.locator_value" size="default" :disabled="hasElement(element)" @input="emitSteps" />
                </el-form-item>
                <el-form-item v-if="element.locator_strategy === 'role'" class="field-last" :label="t('uiAutomation.stepEditor.optionalName')" label-position="top">
                  <el-input v-model="element.locator_name" size="default" :disabled="hasElement(element)" @input="onLocatorNameInput(element)" />
                </el-form-item>
              </template>

              <el-form-item v-if="['wait', 'waitFor', 'readClipboard'].includes(element.action_type)" :label="t('uiAutomation.stepEditor.waitTime')" label-position="top">
                <el-input-number v-model="element.wait_time" :min="100" :max="30000" :step="100" size="default" @change="emitSteps" />
              </el-form-item>
              <el-form-item
                v-if="['getText', 'readClipboard'].includes(element.action_type)"
                :class="element.action_type === 'getText' ? 'field-full-width' : 'field-last'"
                :label="t(element.action_type === 'readClipboard' ? 'uiAutomation.stepEditor.variableName' : 'uiAutomation.stepEditor.saveToVariable')"
                label-position="top"
              >
                <el-input v-model="element.assert_value" size="default" @input="emitSteps" />
              </el-form-item>
              <el-form-item
                v-if="['switchTab', 'navigate'].includes(element.action_type) || needsInput(element.action_type)"
                :class="needsInput(element.action_type) ? 'field-full-width' : 'field-span-two'"
                :label="t(element.action_type === 'navigate' ? 'uiAutomation.stepEditor.url' : element.action_type === 'switchTab' ? 'uiAutomation.stepEditor.tabIndex' : 'uiAutomation.stepEditor.inputValue')"
                label-position="top"
              >
                <div class="input-with-helpers">
                  <el-input v-model="element.input_value" size="default" :placeholder="element.action_type === 'switchTab' ? t('uiAutomation.testCase.switchTabPlaceholder') : undefined" @input="emitSteps" />
                  <el-button v-if="helperActions" plain type="primary" size="default" :icon="MagicStick" :title="t('uiAutomation.stepEditor.selectFactoryData')" :aria-label="t('uiAutomation.stepEditor.selectFactoryData')" @click="emit('helper', { step: element, field: 'input_value' })" />
                  <el-button v-if="helperActions && element.action_type !== 'switchTab'" plain type="success" size="default" :icon="MagicStick" :title="t('uiAutomation.testCase.insertVariable')" :aria-label="t('uiAutomation.testCase.insertVariable')" @click="emit('variable', { step: element, field: 'input_value' })" />
                </div>
              </el-form-item>
              <template v-if="element.action_type === 'setVariable'">
                <el-form-item :label="t('uiAutomation.stepEditor.variableName')" label-position="top">
                  <el-input v-model="element.input_value" class="variable-field" size="default" @input="emitSteps" />
                </el-form-item>
                <el-form-item class="field-last" :label="t('uiAutomation.stepEditor.variableValue')" label-position="top">
                  <el-input v-model="element.assert_value" class="variable-field" size="default" @input="emitSteps" />
                </el-form-item>
              </template>
              <!-- 登录态切换直接选择目标，保存时单独显示保存方式和目标。 -->
              <template v-if="element.action_type === 'storageState'">
                <el-form-item :class="{ 'field-span-two': element.action_params.operation !== 'switch' }" :label="t('uiAutomation.stepEditor.operation')" label-position="top">
                  <el-select v-model="element.action_params.operation" size="default" :placeholder="t('uiAutomation.stepEditor.operation')" @change="emitSteps">
                    <el-option :label="t('uiAutomation.common.save')" value="save" />
                    <el-option :label="t('uiAutomation.stepEditor.switchStorageState')" value="switch" />
                    <el-option :label="t('uiAutomation.stepEditor.clearStorageState')" value="clear" />
                  </el-select>
                </el-form-item>
                <el-form-item v-if="element.action_params.operation === 'save'" :label="t('uiAutomation.stepEditor.saveMode')" label-position="top">
                  <el-radio-group v-model="element.action_params.mode" class="storage-state-mode" size="default" @change="onStorageStateSaveChange(element)">
                    <el-radio-button value="overwrite">{{ t('uiAutomation.stepEditor.overwrite') }}</el-radio-button>
                    <el-radio-button value="save_as">{{ t('uiAutomation.stepEditor.saveAs') }}</el-radio-button>
                  </el-radio-group>
                </el-form-item>
                <el-form-item
                  v-if="element.action_params.operation === 'switch' || (element.action_params.operation === 'save' && element.action_params.mode === 'overwrite')"
                  :class="element.action_params.operation === 'save' ? 'field-span-two' : 'field-last'"
                  :label="t('uiAutomation.storageState.label')"
                  label-position="top"
                >
                  <el-select v-model="element.action_params.storage_state_id" size="default" :placeholder="t('uiAutomation.stepEditor.selectStorageState')" @change="element.action_params.operation === 'save' ? onStorageStateSaveChange(element) : emitSteps()">
                    <el-option v-for="state in storageStates" :key="state.id" :label="state.name" :value="state.id">
                      <template #default>
                        <span class="storage-state-option-name">{{ state.name }}</span>
                        <span class="storage-state-option-note">{{ state.note || '' }}</span>
                      </template>
                    </el-option>
                  </el-select>
                </el-form-item>
                <el-form-item v-else-if="element.action_params.operation === 'save'" class="field-span-two" :label="t('uiAutomation.stepEditor.storageStateName')" label-position="top">
                  <el-input v-model="element.action_params.name" size="default" @input="emitSteps" />
                </el-form-item>
              </template>
              <template v-if="element.action_type === 'assert'">
                <el-form-item :label="t('uiAutomation.stepEditor.assertType')" label-position="top">
                  <el-select v-model="element.assert_type" size="default" @change="emitSteps">
                    <el-option :label="t('uiAutomation.testCase.assertTextContains')" value="textContains" />
                    <el-option :label="t('uiAutomation.testCase.assertTextEquals')" value="textEquals" />
                    <el-option :label="t('uiAutomation.testCase.assertIsVisible')" value="isVisible" />
                    <el-option :label="t('uiAutomation.testCase.assertExists')" value="exists" />
                    <el-option :label="t('uiAutomation.testCase.assertIsNotVisible')" value="isNotVisible" />
                    <el-option :label="t('uiAutomation.testCase.assertHasAttribute')" value="hasAttribute" />
                    <el-option :label="t('uiAutomation.testCase.assertUrlContains')" value="urlContains" />
                  </el-select>
                </el-form-item>
                <!-- 不可见断言无需期望值；属性断言提示属性存在与精确值两种写法。 -->
                <el-form-item v-if="element.assert_type !== 'isNotVisible'" :class="needsElement(element) ? 'field-span-two' : 'field-last'" :label="t('uiAutomation.stepEditor.assertValue')" label-position="top">
                  <div class="input-with-helpers">
                    <el-input v-model="element.assert_value" size="default" :placeholder="element.assert_type === 'hasAttribute' ? t('uiAutomation.stepEditor.attributeValue') : undefined" @input="emitSteps" />
                    <el-button v-if="helperActions" plain type="primary" size="default" :icon="MagicStick" :title="t('uiAutomation.stepEditor.selectFactoryData')" :aria-label="t('uiAutomation.stepEditor.selectFactoryData')" @click="emit('helper', { step: element, field: 'assert_value' })" />
                    <el-button v-if="helperActions" plain type="success" size="default" :icon="MagicStick" :title="t('uiAutomation.testCase.insertVariable')" :aria-label="t('uiAutomation.testCase.insertVariable')" @click="emit('variable', { step: element, field: 'assert_value' })" />
                  </div>
                </el-form-item>
              </template>
            </div>

            <!-- 跳过选项跟随点击目标，窄栏下允许复选框换行。 -->
            <div v-if="element.action_type === 'click'" class="click-options" role="group" :aria-label="t('uiAutomation.stepEditor.clickOptions')">
              <el-checkbox
                v-for="option in clickOptions"
                :key="option.key"
                :model-value="Boolean(element.action_params?.[option.key])"
                @change="checked => setClickOption(element, option.key, checked)"
              >
                {{ t(`uiAutomation.stepEditor.${option.label}`) }}
              </el-checkbox>
              <span class="click-options-engine">{{ t('uiAutomation.stepEditor.clickOptionsPlaywright') }}</span>
            </div>

            <!-- 条件关闭时只保留开关，启用后使用和动作参数相同的列宽。 -->
            <div class="condition-editor">
              <div class="condition-toggle">
                <el-switch
                  :model-value="hasCondition(element)"
                  :aria-label="t('uiAutomation.stepEditor.executionCondition')"
                  @change="enabled => toggleCondition(element, enabled)"
                />
                <span aria-hidden="true">{{ t('uiAutomation.stepEditor.executionCondition') }}</span>
                <el-checkbox v-if="hasCondition(element)" v-model="element.action_params.condition.negate" class="condition-negate" @change="emitSteps">
                  {{ t('uiAutomation.stepEditor.conditionNegate') }}
                </el-checkbox>
              </div>
              <div v-if="hasCondition(element)" class="step-fields">
                <el-form-item :label="t('uiAutomation.stepEditor.assertType')" label-position="top">
                  <el-select v-model="element.action_params.condition.assert_type" size="default" :placeholder="t('uiAutomation.stepEditor.conditionAssertType')" @change="onConditionAssertTypeChange(element)">
                    <el-option :label="t('uiAutomation.testCase.assertTextContains')" value="textContains" />
                    <el-option :label="t('uiAutomation.testCase.assertTextEquals')" value="textEquals" />
                    <el-option :label="t('uiAutomation.testCase.assertIsVisible')" value="isVisible" />
                    <el-option :label="t('uiAutomation.testCase.assertExists')" value="exists" />
                    <el-option :label="t('uiAutomation.testCase.assertIsNotVisible')" value="isNotVisible" />
                    <el-option :label="t('uiAutomation.testCase.assertHasAttribute')" value="hasAttribute" />
                    <el-option :label="t('uiAutomation.testCase.assertUrlContains')" value="urlContains" />
                  </el-select>
                </el-form-item>
                <template v-if="conditionNeedsElement(element)">
                  <el-form-item v-if="pages.length" :label="t('uiAutomation.stepEditor.page')" label-position="top">
                    <ElementPageSelect
                      :model-value="getConditionPageId(element)"
                      :options="pages"
                      size="default"
                      :placeholder="t('uiAutomation.testCase.selectPage')"
                      @change="(id, name) => onConditionPageChange(element, id, name)"
                    />
                  </el-form-item>
                  <el-form-item :class="pages.length ? 'field-last' : 'field-span-two'" :label="t('uiAutomation.stepEditor.conditionElement')" label-position="top">
                    <el-select
                      :model-value="getConditionElementId(element)"
                      class="element-selector"
                      size="default"
                      filterable
                      fit-input-width
                      popper-class="element-selector-popper"
                      clearable
                      :loading="elementsLoading"
                      :placeholder="t('uiAutomation.testCase.selectElement')"
                      @visible-change="visible => onConditionSelectorVisible(element, visible)"
                      @change="id => onConditionElementChange(element, id)"
                    >
                      <el-option v-for="item in getElementsForCondition(element)" :key="item.id" :label="elementOptionLabel(item)" :value="item.id" />
                    </el-select>
                  </el-form-item>
                </template>
                <el-form-item
                  v-if="!['isVisible', 'isNotVisible', 'exists'].includes(element.action_params.condition.assert_type)"
                  :class="conditionNeedsElement(element) ? 'field-full-width' : 'field-span-two'"
                  :label="t('uiAutomation.stepEditor.conditionAssertValue')"
                  label-position="top"
                >
                  <el-input v-model="element.action_params.condition.assert_value" size="default" @input="emitSteps" />
                </el-form-item>
              </div>
            </div>
          </div>
        </section>
      </template>
    </draggable>
    <el-empty v-if="!modelValue.length && !prerequisites.length" :description="t('uiAutomation.stepEditor.empty')" :image-size="48" />
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import draggable from 'vuedraggable'
import { Rank, MagicStick, ArrowDown, ArrowUp, Lock, Delete } from '@element-plus/icons-vue'
import ElementPageSelect from './ElementPageSelect.vue'
import { getElementPageId } from '@/utils/ui-automation'

const props = defineProps({
  modelValue: { type: Array, default: () => [] },
  prerequisites: { type: Array, default: () => [] },
  elements: { type: Array, default: () => [] },
  pages: { type: Array, default: () => [] },
  storageStates: { type: Array, default: () => [] },
  elementsLoading: { type: Boolean, default: false },
  title: { type: String, default: '' },
  helperActions: { type: Boolean, default: false },
  showToolbar: { type: Boolean, default: true }
})
const emit = defineEmits(['update:modelValue', 'update:prerequisites', 'change', 'helper', 'variable', 'page-change', 'open-element-selector'])
// 与后端 LocatorStrategy 名称保持一致，保证步骤编辑和代码生成使用同一套值。
const strategies = ['role', 'label', 'placeholder', 'text', 'test-id', 'title', 'alt-text', 'css', 'xpath']
const { t } = useI18n()
// 只更新主用例的引用草稿，不删除源用例或改动普通步骤。
const unlinkPrerequisite = id => {
  emit('update:prerequisites', props.prerequisites.filter(item => item.id !== id))
}

// 动作标识保持不变，仅展示文案随当前语言即时更新。
const actionTypes = ['click', 'fill', 'press', 'select', 'check', 'uncheck', 'hover', 'getText', 'readClipboard', 'waitFor', 'scroll', 'screenshot', 'assert', 'wait', 'switchTab', 'navigate', 'setVariable', 'storageState']
const actions = computed(() => actionTypes.map(value => ({
  value,
  // 登录态复用管理模块的统一文案，避免维护重复翻译键。
  label: t(value === 'storageState' ? 'uiAutomation.storageState.label' : `uiAutomation.testCase.action${value[0].toUpperCase()}${value.slice(1)}`)
})))
const clickOptions = [
  { key: 'optional', label: 'clickOptional' },
  { key: 'skip_if_disabled', label: 'clickSkipDisabled' }
]
// 使用 computed 代理 v-model，让拖拽排序和字段修改统一向父组件同步。
const localSteps = computed({
  get: () => props.modelValue,
  set: value => { emit('update:modelValue', value); emit('change', value) }
})
// 编辑器临时键与数据库 ID 分离，新增步骤提交时不携带伪造的 ID。
const getStepKey = step => step.id ?? step._clientKey
const emitSteps = () => { emit('update:modelValue', props.modelValue); emit('change', props.modelValue) }
const addStep = () => localSteps.value = [...localSteps.value, {
  _clientKey: `new-${Date.now()}-${Math.random()}`, action_type: 'click', element_id: '', element_page: '', locator_strategy: 'role', locator_value: '',
  locator_name: '', locator_options: {}, locator_options_json: '{}', input_value: '', action_params: {}, wait_time: 1000, assert_type: 'textContains', assert_value: '', description: ''
}]
const removeStep = index => { localSteps.value = localSteps.value.filter((_, i) => i !== index) }
const needsInput = action => ['fill', 'press', 'select'].includes(action)
const needsElement = step => !['wait', 'switchTab', 'screenshot', 'navigate', 'setVariable', 'storageState', 'readClipboard'].includes(step.action_type) && !(step.action_type === 'assert' && step.assert_type === 'urlContains')
const hasElement = step => Boolean(step.element_id)
const locatorOptionsText = options => JSON.stringify(options || {})
// 关闭的选择器只保留已选项，避免每个步骤都创建整份元素库的选项组件。
const activeElementStep = ref(null)
const conditionPageIds = ref(new Map())
const elementsById = computed(() => new Map(props.elements.map(item => [String(item.id), item])))
const elementsByPage = computed(() => {
  const groups = new Map()
  props.elements.forEach(item => {
    const id = getElementPageId(item)
    const key = id == null ? null : String(id)
    if (!groups.has(key)) groups.set(key, [])
    groups.get(key).push(item)
  })
  return groups
})
// 按 ID 从实际候选项中查找已选元素，标签由 el-select 匹配 el-option 后生成。
const selectedElement = step => elementsById.value.get(String(step.element_id))
const getCondition = step => step.action_params?.condition
const hasCondition = step => Boolean(getCondition(step))
const getConditionElementId = step => getCondition(step)?.element_id || ''
const selectedConditionElement = step => elementsById.value.get(String(getConditionElementId(step)))
const conditionKey = step => `${getStepKey(step)}-condition`
const conditionNeedsElement = step => getCondition(step)?.assert_type !== 'urlContains'
const getConditionPageId = step => (
  getElementPageId(selectedConditionElement(step))
  ?? conditionPageIds.value.get(conditionKey(step))
  ?? null
)
// 优先回显元素所属页面，旧元素未分组时使用用户为步骤选定的页面。
const getStepPageId = step => getElementPageId(selectedElement(step) || step.target_element) ?? step.element_group_id ?? null
const getElementsForStep = step => {
  const selected = selectedElement(step)
  if (activeElementStep.value !== getStepKey(step)) return selected ? [selected] : []
  const pageId = getStepPageId(step)
  const elements = pageId == null
    ? props.elements.filter(item => !step.element_page || item.page === step.element_page)
    : elementsByPage.value.get(String(pageId)) || []
  return selected && !elements.includes(selected) ? [selected, ...elements] : elements
}
const getElementsForCondition = step => {
  const selected = selectedConditionElement(step)
  if (activeElementStep.value !== conditionKey(step)) return selected ? [selected] : []
  const pageId = getConditionPageId(step)
  const elements = pageId == null
    ? props.elements
    : elementsByPage.value.get(String(pageId)) || []
  return selected && !elements.includes(selected) ? [selected, ...elements] : elements
}
const onElementSelectorVisible = (step, visible) => {
  if (visible) {
    activeElementStep.value = getStepKey(step)
    // 已保存的步骤已有页面，首次展开候选时也需要加载该页。
    emit('open-element-selector', step, getStepPageId(step))
  } else if (activeElementStep.value === getStepKey(step)) {
    activeElementStep.value = null
  }
}
const onConditionSelectorVisible = (step, visible) => {
  if (visible) {
    activeElementStep.value = conditionKey(step)
    // 条件元素按用户选择的页面分组加载，避免首屏加载整个元素库。
    emit('open-element-selector', step, getConditionPageId(step), 'condition')
  } else if (activeElementStep.value === conditionKey(step)) {
    activeElementStep.value = null
  }
}
const elementOptionLabel = item => {
  const strategy = item.locator_strategy?.name || item.locator_strategy || ''
  const locator = strategy && item.locator_value
    ? `${strategy}=${item.locator_value}`
    : item.locator_value || strategy
  return locator ? `${item.name} (${locator})` : item.name
}
const clearElement = step => {
  step.element_id = ''
  // 录制步骤还可能带有旧元素快照和定位器，清空后不能在保存时回填。
  if (step.target_element) step.target_element = null
  if (step.action_params?.locator) delete step.action_params.locator
  step.locator_strategy = 'role'
  step.locator_value = ''
  step.locator_name = ''
  step.locator_options = {}
  step.locator_options_json = '{}'
}
const onPageChange = (step, id, name) => {
  const currentPageId = getStepPageId(step)
  const selected = selectedElement(step) || step.target_element
  // 代码解析可能保留了定位信息，却没有匹配到元素库记录。页面选择用于补充分组，保留这条步骤的元素和定位信息。
  // 元素树节点可能带有 group_id=null，字段存在不能代表元素已经关联页面。
  const selectedGroupId = selected
    ? getElementPageId(selected)
    : getElementPageId(step.target_element, step.element_group_id)
  const unmatchedElement = hasElement(step) && selectedGroupId == null
  const pageChanged = (currentPageId == null ? null : String(currentPageId)) !== (id == null ? null : String(id))
  if (hasElement(step) && pageChanged && !unmatchedElement) clearElement(step)
  step.element_group_id = id
  step.element_page = name
  emitSteps()
  emit('page-change', { step, refresh: !unmatchedElement })
}
const setClickOption = (step, key, checked) => {
  step.action_params ||= {}
  if (checked) step.action_params[key] = true
  else delete step.action_params[key]
  emitSteps()
}
const onActionChange = (step, action) => {
  // “等待元素”也使用 optional，切换到或离开点击时清除旧动作的跳过选项。
  if (step.action_params && (step.action_type === 'click' || action === 'click')) {
    for (const { key } of clickOptions) delete step.action_params[key]
  }
  step.action_type = action
  if (!['fill', 'press', 'select', 'navigate', 'switchTab', 'setVariable'].includes(step.action_type)) step.input_value = ''
  if (!['wait', 'waitFor', 'readClipboard'].includes(step.action_type)) step.wait_time = 1000
  if (step.action_type !== 'assert') { step.assert_type = 'textContains'; step.assert_value = '' }
  if (!needsElement(step)) {
    clearElement(step)
    step.element_group_id = null
    step.element_page = ''
  }
  if (step.action_type === 'storageState') step.action_params = { operation: 'save', mode: 'save_as', name: '', storage_state_id: null }
  if (step.action_type === 'readClipboard') step.action_params = {}
  emitSteps()
}
// 覆盖时沿用目标登录态名称，兼容保存校验并避免隐藏的旧名称重命名目标。
const onStorageStateSaveChange = step => {
  if (step.action_params.mode === 'overwrite') {
    const selected = props.storageStates.find(state => state.id === step.action_params.storage_state_id)
    step.action_params.name = selected?.name || ''
  }
  emitSteps()
}
const onLocatorChange = step => {
  if (!['role', 'label', 'placeholder'].includes(step.locator_strategy)) {
    step.locator_name = ''
    if (step.locator_options?.name) {
      const { name, ...options } = step.locator_options
      step.locator_options = options
      step.locator_options_json = locatorOptionsText(options)
    }
  }
  if (!hasElement(step)) {
    step.locator_options = {}
    step.locator_options_json = '{}'
  }
  emitSteps()
}
const onLocatorNameInput = step => {
  const options = { ...(step.locator_options || {}) }
  if (step.locator_name) options.name = step.locator_name
  else delete options.name
  step.locator_options = options
  step.locator_options_json = locatorOptionsText(options)
  emitSteps()
}
// 选择元素后回填其页面、定位器及可读描述，避免用户重复录入。
const onElementChange = (step, id) => {
  const selected = elementsById.value.get(String(id))
  if (selected) {
    step.element_id = selected.id
    step.element_group_id = getElementPageId(selected)
    step.locator_value = selected.locator_value
    // 紧凑列表返回策略字符串，解析结果仍返回带 name 的对象，两种格式统一回填。
    const strategy = selected.locator_strategy?.name || selected.locator_strategy
    step.locator_strategy = strategy?.toLowerCase() || step.locator_strategy
    step.locator_options = { ...(selected.locator_options || {}) }
    step.locator_options_json = locatorOptionsText(step.locator_options)
    step.locator_name = step.locator_options.name || ''
    step.element_page = selected.page || ''
    // 只为尚未填写的描述生成当前语言文案，切换语言不改写已保存的描述。
    step.description ||= t('uiAutomation.stepEditor.elementDescription', {
      action: actions.value.find(item => item.value === step.action_type)?.label || '', name: selected.name
    })
  } else {
    // 单独清除元素时保留原页面，便于在同一页面下重新选择。
    step.element_group_id = getStepPageId(step)
    clearElement(step)
  }
  emitSteps()
}
const toggleCondition = (step, enabled) => {
  if (!step.action_params || typeof step.action_params !== 'object') step.action_params = {}
  if (enabled) {
    step.action_params.condition = {
      element_id: '',
      assert_type: 'exists',
      assert_value: '',
      negate: false
    }
  } else {
    delete step.action_params.condition
    conditionPageIds.value.delete(conditionKey(step))
  }
  emitSteps()
}
const onConditionAssertTypeChange = step => {
  const condition = getCondition(step)
  if (!condition) return
  if (condition.assert_type === 'urlContains') {
    condition.element_id = ''
    conditionPageIds.value.delete(conditionKey(step))
  }
  if (condition.assert_type === 'isVisible' || condition.assert_type === 'isNotVisible' || condition.assert_type === 'exists') {
    condition.assert_value = ''
  }
  emitSteps()
}
const onConditionPageChange = (step, id) => {
  const condition = getCondition(step)
  if (!condition) return
  const selected = selectedConditionElement(step)
  const currentPageId = getConditionPageId(step)
  const pageChanged = (currentPageId == null ? null : String(currentPageId)) !== (id == null ? null : String(id))
  if (selected && pageChanged) condition.element_id = ''
  conditionPageIds.value.set(conditionKey(step), id)
  emitSteps()
  emit('page-change', { step, refresh: !selected || pageChanged, condition: true, pageId: id })
}
const onConditionElementChange = (step, id) => {
  const condition = getCondition(step)
  if (!condition) return
  const selected = elementsById.value.get(String(id))
  condition.element_id = selected ? selected.id : ''
  if (selected) conditionPageIds.value.set(conditionKey(step), getElementPageId(selected))
  emitSteps()
}
</script>

<style scoped>
.structured-step-editor {
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  height: 100%;
  overflow: auto;
  padding: 10px;
  container: step-editor / inline-size;
}

.steps-toolbar, .step-header, .condition-toggle {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.steps-toolbar { flex-wrap: wrap; justify-content: space-between; margin-bottom: 10px; font-weight: 600; }

.step-row {
  min-width: 0;
  border: 1px solid var(--el-border-color);
  border-radius: 8px;
  background: var(--el-bg-color);
  margin-bottom: 8px;
}

.step-row:focus-within { border-color: var(--el-color-primary-light-5); }
.step-header { padding: 8px 12px; flex-wrap: wrap; }

.step-row.expanded .step-header {
  border-radius: 7px 7px 0 0;
  border-bottom: 1px solid var(--el-border-color-lighter);
  background: var(--el-fill-color-lighter);
}

.step-header > .description-field { flex: 1 1 112px; min-width: min(112px, 100%); }
.step-header > .el-button { flex: 0 0 auto; margin: 0; }
.drag-handle { flex: 0 0 auto; cursor: grab; color: var(--el-text-color-secondary); }

.step-number {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 24px;
  height: 24px;
  flex: 0 0 auto;
  border-radius: 6px;
  background: var(--el-color-primary-light-9);
  color: var(--el-color-primary-dark-2);
  font-size: 12px;
  font-weight: 600;
}

.prerequisite-step { background: var(--el-fill-color-light); font-size: 14px; }
.prerequisite-step .step-number { background: var(--el-color-info-light-8); color: var(--el-text-color-regular); }
.step-lock { color: var(--el-text-color-secondary); }
.prerequisite-step .step-header { flex-wrap: nowrap; }
.prerequisite-source { min-width: 0; margin-right: auto; padding: 2px 7px; border-radius: 4px; color: var(--el-color-primary-dark-2); background: var(--el-color-primary-light-9); font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

.step-content { padding: 10px 12px 8px; }

/* 短字段共用左侧列宽，元素和较长的输入优先使用右侧空间。 */
.step-fields {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr)) minmax(0, 2fr);
  gap: 10px 12px;
  align-items: end;
}

.step-fields > .el-form-item { min-width: 0; margin: 0; }
.step-fields :deep(.el-form-item__label) {
  height: auto;
  line-height: 16px;
  margin-bottom: 4px;
  font-size: 14px;
  font-weight: 500;
  color: var(--el-text-color-regular);
}

.field-span-two { grid-column: span 2; }
.field-full-width { grid-column: 1 / -1; }
.step-fields :deep(.el-input-number) { width: 100%; }

.input-with-helpers { display: flex; align-items: center; gap: 6px; min-width: 0; width: 100%; }
.input-with-helpers > .el-input { min-width: 0; }
.input-with-helpers > .el-button { flex: 0 0 32px; width: 32px; margin: 0; padding: 0; }
.variable-field :deep(.el-input__inner) { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }

.click-options {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0 16px;
  margin-top: 6px;
  color: var(--el-text-color-regular);
  font-size: 14px;
}

.click-options :deep(.el-checkbox) { margin: 0; height: auto; min-height: 28px; max-width: 100%; }
.click-options :deep(.el-checkbox__input) { flex-shrink: 0; }
.click-options :deep(.el-checkbox__label) { font-size: 14px; white-space: normal; }
.click-options-engine { margin-inline-start: auto; color: var(--el-text-color-secondary); }

.condition-editor {
  display: grid;
  gap: 6px;
  margin-top: 10px;
  padding-top: 6px;
  border-top: 1px solid var(--el-border-color-lighter);
}

.condition-toggle { flex-wrap: wrap; min-height: 28px; color: var(--el-text-color-regular); font-size: 14px; }
.condition-toggle :deep(.el-switch), .condition-negate { height: 28px; }
.condition-negate { margin: 0 0 0 auto; }

.element-selector :deep(.el-select__selected-item),
.element-selector :deep(.el-select__selected-item span),
:deep(.element-selector-popper .el-select-dropdown__item) {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.storage-state-mode { display: flex; flex-wrap: nowrap; width: 100%; }
.storage-state-mode :deep(.el-radio-button) { flex: 1 1 auto; }
.storage-state-mode :deep(.el-radio-button__inner) { width: 100%; padding-inline: 6px; }
.storage-state-option-name, .storage-state-option-note { display: inline-block; width: 50%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.storage-state-option-note { color: var(--el-text-color-secondary); font-size: 12px; text-align: right; }

/* 按编辑器实际宽度换列，侧栏拖宽时也能及时重排。 */
@container step-editor (max-width: 580px) {
  .step-fields { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .field-span-two { grid-column: auto; }
  .field-last { grid-column: 1 / -1; }
}

@container step-editor (max-width: 380px) {
  .step-fields { grid-template-columns: minmax(0, 1fr); }
}
</style>
