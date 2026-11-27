<template>
  <el-table :data="data" v-loading="loading" style="width: 100%">
    <el-table-column prop="name" :label="$t('apiTesting.database.name')" min-width="150" show-overflow-tooltip />
    <el-table-column :label="$t('apiTesting.database.type')" width="110">
      <template #default="{ row }">
        <el-tag size="small" :type="row.db_type === 'postgresql' ? 'success' : 'primary'">
          {{ row.db_type === 'postgresql' ? 'PostgreSQL' : 'MySQL' }}
        </el-tag>
      </template>
    </el-table-column>
    <el-table-column prop="host" :label="$t('apiTesting.database.host')" min-width="160" show-overflow-tooltip />
    <el-table-column prop="port" :label="$t('apiTesting.database.port')" width="80" />
    <el-table-column prop="database" :label="$t('apiTesting.database.databaseName')" min-width="120" show-overflow-tooltip />
    <!-- 与环境列表保持一致，用标签区分连接的作用域。 -->
    <el-table-column prop="scope" :label="$t('apiTesting.database.scope')" min-width="120">
      <template #default="{ row }">
        <el-tag size="small" :type="row.scope === 'GLOBAL' ? 'primary' : 'success'">
          {{ row.scope === 'GLOBAL' ? $t('apiTesting.database.scopeGlobal') : $t('apiTesting.database.scopeProject') }}
        </el-tag>
      </template>
    </el-table-column>
    <el-table-column v-if="showProject" prop="project_name" :label="$t('apiTesting.environment.relatedProject')" width="140" show-overflow-tooltip />
    <el-table-column v-if="canManage" :label="$t('apiTesting.component.environmentTable.operation')" width="140" fixed="right">
      <template #default="{ row }">
        <el-button link type="primary" @click="emit('edit', row)">
          {{ $t('apiTesting.component.environmentTable.edit') }}
        </el-button>
        <el-button link type="danger" @click="emit('delete', row)">
          {{ $t('apiTesting.common.delete') }}
        </el-button>
      </template>
    </el-table-column>
  </el-table>
</template>

<script setup>
defineProps({
  data: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  showProject: { type: Boolean, default: false },
  canManage: { type: Boolean, default: false }
})
const emit = defineEmits(['edit', 'delete'])
</script>
