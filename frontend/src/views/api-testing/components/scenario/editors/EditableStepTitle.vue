<template>
  <div class="step-title-row">
    <span class="step-reference">#{{ referenceId }}</span>
    <el-input
      :model-value="name"
      class="name-input"
      maxlength="255"
      :placeholder="placeholder"
      @update:model-value="$emit('update:name', $event)"
    />
    <slot name="tags" />
    <el-button class="save-step-button" :loading="saving" @click="$emit('save')">
      {{ $t('apiTesting.common.save') }}
    </el-button>
  </div>
</template>

<script setup>
/**
 * The "步骤编号 / 名称 / 保存" row shared by step editors that are named by the user.
 *
 * StepEditorPanel hides its generic header for these types, so every such editor
 * must render its own title row.
 */
defineProps({
  referenceId: { type: [Number, String], default: null },
  name: { type: String, default: '' },
  placeholder: { type: String, default: '' },
  saving: { type: Boolean, default: false }
})
defineEmits(['update:name', 'save'])
</script>

<style scoped>
.step-title-row { display: flex; align-items: center; gap: 10px; margin-bottom: 10px; }
.step-reference {
  color: var(--el-text-color-secondary); font-size: 14px;
  text-align: left; white-space: nowrap;
}
.name-input { max-width: 360px; }
.save-step-button { margin-left: auto; flex: none; }
</style>
