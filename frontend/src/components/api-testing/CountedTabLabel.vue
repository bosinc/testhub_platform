<template>
  <span class="counted-tab-label">
    <span>{{ label }}</span>
    <span v-if="count > 0" class="tab-count">{{ count }}</span>
  </span>
</template>

<script setup>
// 请求编辑器和响应面板共用数量样式；零值不占用页签空间。
defineProps({
  label: { type: String, required: true },
  count: { type: Number, default: 0 }
})
</script>

<style scoped>
/* 数量紧贴标题，避免徽标额外撑大页签之间的留白。 */
.counted-tab-label { display: inline-flex; align-items: center; gap: 3px; white-space: nowrap; }
.tab-count {
  display: inline-flex; align-items: center; justify-content: center; box-sizing: border-box;
  min-width: 16px; height: 16px; padding: 0 4px; border-radius: 8px;
  background: var(--el-fill-color-light); color: var(--el-color-success);
  font-size: 12px; font-weight: 400; line-height: 16px; font-variant-numeric: tabular-nums;
}
</style>
