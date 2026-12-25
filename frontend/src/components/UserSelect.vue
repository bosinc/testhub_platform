<template>
  <el-select
    v-bind="$attrs"
    :model-value="modelValue"
    :filterable="filterable"
    @update:model-value="onUpdate"
  >
    <template #label="{ label, value }">
      <span>{{ currentUserOption && value === currentUserOption[valueKey] ? optionLabel(currentUserOption) : label }}</span>
    </template>
    <el-option
      v-for="user in orderedOptions"
      :key="user.id"
      :label="user === currentUserOption ? selfOptionLabel : optionLabel(user)"
      :value="user[valueKey]"
    >
      <div class="user-select-option">
        <span class="user-select-option__name">{{ user === currentUserOption ? t('common.self') : optionLabel(user) }}</span>
        <span class="user-select-option__detail">{{ user === currentUserOption ? t('common.currentAccount') : user.email || '-' }}</span>
      </div>
    </el-option>
  </el-select>
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { useUserStore } from '@/stores/user'

defineOptions({ inheritAttrs: false })

const props = defineProps({
  modelValue: { type: [String, Number, Array], default: null },
  options: { type: Array, default: () => [] },
  valueKey: { type: String, default: 'id' },
  labelKey: { type: String, default: 'username' },
  filterable: { type: Boolean, default: true }
})

const emit = defineEmits(['update:modelValue'])

const { t } = useI18n()
const userStore = useUserStore()
const options = computed(() => props.options || [])

// 仅置顶候选列表中的当前账号，保留项目成员等场景的候选范围。
const currentUserOption = computed(() => {
  const currentUserId = userStore.user?.id
  if (!userStore.isAuthenticated || currentUserId == null) return

  return options.value.find(user => (
    String(user.id) === String(currentUserId) && user[props.valueKey] != null && user[props.valueKey] !== ''
  ))
})

const orderedOptions = computed(() => {
  const self = currentUserOption.value
  return self ? [self, ...options.value.filter(user => user !== self)] : options.value
})

const optionLabel = (user) => user?.[props.labelKey] || user?.username || user?.name || user?.email || ''

// Element Plus 按 label 搜索，因此同时保留原账号名称和「自己」作为搜索词。
const selfOptionLabel = computed(() => `${optionLabel(currentUserOption.value)} ${t('common.self')} ${t('common.currentAccount')}`)

const onUpdate = (value) => emit('update:modelValue', value)
</script>

<style scoped>
.user-select-option {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 24px;
  width: 100%;
}

.user-select-option__name {
  overflow: hidden;
  color: var(--el-text-color-primary);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.user-select-option__detail {
  flex: 0 0 auto;
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
</style>
