<template>
  <div class="database-debug-result" :class="{ 'is-fill-height': fillHeight }">
    <el-alert
      v-if="error"
      type="error"
      :closable="false"
      show-icon
      :title="error"
    />
    <template v-if="result && (!error || result.columns)">
      <!-- 先展示执行语句和提取变量，再展示完整结果集。 -->
      <div v-if="result.sql" class="result-section executed-sql">
        <div class="result-section-label">{{ $t('apiTesting.database.executedSql') }}</div>
        <pre>{{ result.sql }}</pre>
      </div>

      <div v-if="result.extraction_results?.length" class="result-section extraction-results">
        <div class="result-section-label">{{ $t('apiTesting.database.extractedVariables') }}</div>
        <div v-for="(item, index) in result.extraction_results" :key="`${item.name}-${index}`" class="extraction-row">
          <span class="extraction-name">{{ item.name }}</span>
          <el-tag size="small" :type="item.success ? 'success' : 'danger'">
            {{ item.success ? cell(item.value) : item.error }}
          </el-tag>
        </div>
      </div>

      <div class="result-section result-table-section">
        <div class="result-meta">
          <span v-if="result.columns?.length">{{ $t('apiTesting.database.resultMeta', {
            kept: result.row_count, displayed: visibleRows.length,
            total: result.total_row_count ?? (result.truncated ? $t('apiTesting.database.unknownTotal') : result.row_count)
          }) }}</span>
          <el-tag v-if="result.truncated" size="small" type="warning">
            {{ $t('apiTesting.database.truncated', { limit: 1000 }) }}
          </el-tag>
          <span v-if="!result.columns?.length">{{ $t('apiTesting.database.affectedRows') }}：{{ result.affected_rows }}</span>
          <span v-if="result.last_insert_id">{{ $t('apiTesting.database.insertId') }}：{{ result.last_insert_id }}</span>
          <span>{{ result.elapsed_ms }} ms</span>
        </div>

        <div v-if="result.columns?.length" ref="tableViewport" class="result-table-viewport">
          <el-table
            :data="visibleRows"
            size="small"
            border
            :max-height="fillHeight ? tableMaxHeight : 240"
          >
            <el-table-column
              v-for="column in result.columns"
              :key="column"
              :prop="column"
              :label="column"
              min-width="120"
              show-overflow-tooltip
            >
              <template #default="{ row }">{{ cell(row[column]) }}</template>
            </el-table-column>
          </el-table>
        </div>
        <el-empty v-else :image-size="50" :description="$t('apiTesting.database.noRows')" />
      </div>
    </template>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'

/**
 * Row/limit/extraction view for a database dry run and for the result drawer.
 */

const props = defineProps({
  result: { type: Object, default: null },
  error: { type: String, default: '' },
  // 与 HTTP 响应面板一致，详情抽屉使用剩余高度，行内调试保留紧凑展示。
  fillHeight: { type: Boolean, default: false }
})
// The table shows at most 200 rows in debugging and 100 in saved records.
const visibleRows = computed(() => (props.result?.rows || []).slice(0, 200))
const tableViewport = ref(null)
const tableMaxHeight = ref()
let tableResizeObserver = null

// 观察独立的剩余空间容器，避免表格自身高度变化反复影响测量结果。
watch([() => props.fillHeight, tableViewport], ([fillHeight, viewport]) => {
  tableResizeObserver?.disconnect()
  tableResizeObserver = null
  tableMaxHeight.value = undefined
  if (!fillHeight || !viewport) return
  const updateHeight = () => {
    // clientHeight 会四舍五入，向下取实际高度避免小数像素撑出外层滚动条。
    tableMaxHeight.value = Math.max(1, Math.floor(viewport.getBoundingClientRect().height))
  }
  updateHeight()
  tableResizeObserver = new ResizeObserver(updateHeight)
  tableResizeObserver.observe(viewport)
}, { flush: 'post' })

onBeforeUnmount(() => tableResizeObserver?.disconnect())

function cell(value) {
  if (value === null || value === undefined) return ''
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}
</script>

<style scoped>
.database-debug-result { margin-top: 12px; }
/* 短结果按内容展开，长结果只在表格内滚动；上方内容过多时允许详情整体滚动。 */
.database-debug-result.is-fill-height { display: flex; flex: 1 1 auto; flex-direction: column; min-height: 0; overflow: auto; }
.is-fill-height > .result-section,
.is-fill-height > .el-alert { flex: 0 0 auto; }
.is-fill-height > .result-table-section { display: flex; flex: 1 1 0; flex-direction: column; min-height: 120px; }
.is-fill-height .result-meta { flex: 0 0 auto; }
.is-fill-height .result-table-viewport { flex: 1 1 0; min-height: 0; min-width: 0; }
.result-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; margin-bottom: 8px; color: #909399; font-size: 12px; }
.result-section + .result-section { margin-top: 14px; }
.result-section-label { margin-bottom: 4px; color: #909399; font-size: 12px; }
.executed-sql pre {
  margin: 0; padding: 10px 12px; border-radius: 6px; background: #f5f7fa; color: #303133;
  font-size: 12px; white-space: pre-wrap; overflow-wrap: anywhere;
}
.extraction-row { display: flex; align-items: center; gap: 10px; padding: 6px 0; border-bottom: 1px solid #f0f2f5; font-size: 13px; }
.extraction-name { min-width: 120px; color: #606266; }
</style>
