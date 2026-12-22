<template>
  <div class="element-manager page-container">
    <div class="element-layout">
      <ResizableSplitPane v-model="sidebarWidth" :min-size="240" :max-size="520" :second-min-size="480" :storage-key="'ui-automation.elements.sidebar-width'">
        <template #first>
      <!-- 左侧页面树 -->
          <div class="sidebar">
        <div class="sidebar-header">
          <el-select v-model="selectedProject" :placeholder="$t('common.selectProject')" @change="onProjectChange">
            <el-option
              v-for="project in projects"
              :key="project.id"
              :label="project.name"
              :value="project.id"
            />
          </el-select>
          <div class="header-actions">
            <el-input
              class="element-search"
              v-model="searchKeyword"
              :placeholder="$t('uiAutomation.element.treeSearchPlaceholder')"
              clearable
            >
              <template #prefix>
                <el-icon><Search /></el-icon>
              </template>
            </el-input>
            <el-button type="primary" size="small" :disabled="treeMoveLoading" @click="showCreatePageDialog = true" :title="$t('uiAutomation.element.createPage')">
              <el-icon><Folder /></el-icon>
            </el-button>
            <el-button type="success" size="small" @click="createEmptyElement" :title="$t('uiAutomation.element.addElement')">
              <el-icon><Plus /></el-icon>
            </el-button>
          </div>
        </div>

          <SortableResourceTree
            ref="treeRef"
            :key="treeKey"
            panel-class="page-tree"
            v-loading="treeLoading || treeMoveLoading"
            :nodes="visibleTreeData"
            :expanded-keys="expandedKeys"
            :disabled="!canDragElementTree"
            :move="persistElementTreeMove"
            :can-drop="canDropElementTreeNode"
            :allow-drag="allowTreeDrag"
            :expand-on-click-node="false"
            :empty-text="hasElementSearch ? $t('uiAutomation.element.treeNoResults') : $t('uiAutomation.common.noData')"
            @drag-start="showContextMenu = false"
            @node-click="onNodeClick"
            @node-contextmenu="onNodeRightClick"
            @node-expand="onNodeExpand"
            @node-collapse="onNodeCollapse"
          >
            <template #default="{ node, data }">
              <div class="tree-node">
                <el-icon v-if="data.type === 'page'">
                  <Folder />
                </el-icon>
                <el-icon v-else>
                  <Document />
                </el-icon>

                <!-- 页面名称编辑 -->
                <div v-if="data.type === 'page' && editingNodeId === data.id" class="node-edit">
                  <el-input
                    v-model="editingNodeName"
                    size="small"
                    @blur="savePageName"
                    @keyup.enter="savePageName"
                    @keyup.esc="cancelEdit"
                    ref="editInputRef"
                  />
                </div>

                <!-- 普通显示模式 -->
                <span v-else class="node-label" :title="node.label">{{ node.label }}</span>

                <span v-if="data.type === 'element'" class="element-type-tag" :class="data.element_type?.toLowerCase()">
                  {{ getElementTypeLabel(data.element_type) }}
                </span>
                <span v-if="data.type === 'element'" class="node-actions">
                  <el-button text size="small" @click.stop="copyElementNode(data)" :title="$t('uiAutomation.element.copyElement')">
                    <el-icon><DocumentCopy /></el-icon>
                  </el-button>
                  <el-button text size="small" type="danger" @click.stop="deleteElementNode(data)" :title="$t('uiAutomation.element.deleteElement')">
                    <el-icon><Delete /></el-icon>
                  </el-button>
                </span>
              </div>
            </template>
          </SortableResourceTree>
          </div>
        </template>

        <template #second>
          <!-- 右侧元素详情 -->
          <div class="main-content">
        <div v-if="!selectedElement" class="empty-state">
          <el-empty :description="$t('uiAutomation.element.emptyElementTip')">
            <el-button type="primary" @click="createEmptyElement">{{ $t('uiAutomation.element.createNewElement') }}</el-button>
          </el-empty>
        </div>

        <div v-else class="element-detail">
          <!-- 元素基本信息 -->
          <div class="element-header">
            <div class="element-info">
              <el-form ref="elementHeaderFormRef" :model="selectedElement" :rules="elementHeaderRules" inline>
                <el-form-item prop="name" :label="$t('uiAutomation.element.elementName')" required>
                  <el-input
                    v-model="selectedElement.name"
                    :placeholder="$t('uiAutomation.element.elementNamePlaceholder')"
                    style="width: 300px"
                    @blur="validateHeaderField('name')"
                  />
                </el-form-item>
                <el-form-item :label="$t('uiAutomation.element.elementType')">
                  <el-select v-model="selectedElement.element_type" :placeholder="$t('uiAutomation.element.elementType')" style="width: 120px;">
                    <el-option :label="$t('uiAutomation.element.elementTypes.button')" value="BUTTON" />
                    <el-option :label="$t('uiAutomation.element.elementTypes.input')" value="INPUT" />
                    <el-option :label="$t('uiAutomation.element.elementTypes.link')" value="LINK" />
                    <el-option :label="$t('uiAutomation.element.elementTypes.dropdown')" value="DROPDOWN" />
                    <el-option :label="$t('uiAutomation.element.elementTypes.checkbox')" value="CHECKBOX" />
                    <el-option :label="$t('uiAutomation.element.elementTypes.radio')" value="RADIO" />
                    <el-option :label="$t('uiAutomation.element.elementTypes.text')" value="TEXT" />
                    <el-option :label="$t('uiAutomation.element.elementTypes.image')" value="IMAGE" />
                    <el-option :label="$t('uiAutomation.element.elementTypes.table')" value="TABLE" />
                    <el-option :label="$t('uiAutomation.element.elementTypes.form')" value="FORM" />
                    <el-option :label="$t('uiAutomation.element.elementTypes.modal')" value="MODAL" />
                  </el-select>
                </el-form-item>
                <el-form-item :label="$t('uiAutomation.element.usageCount')">
                  <span class="usage-count">{{ selectedElement.usage_count ?? 0 }}</span>
                </el-form-item>
                <el-form-item>
                  <el-button type="primary" @click="saveElement" :disabled="treeMoveLoading" :loading="saving" ref="saveButtonRef">
                    {{ $t('uiAutomation.common.save') }}
                  </el-button>
                </el-form-item>
              </el-form>
            </div>
          </div>

          <!-- 元素配置 -->
          <div class="element-form">
            <el-form ref="elementFormRef" :key="formKey" :model="selectedElement" :rules="elementRules" label-width="100px">
              <el-row :gutter="20">
                <el-col :span="12">
                  <el-form-item :label="$t('uiAutomation.element.page')">
                    <ElementPageSelect
                      v-model="selectedElement.group_id"
                      :options="pageOptions"
                      :disabled="treeMoveLoading || saving"
                      :placeholder="$t('uiAutomation.element.selectPage')"
                      style="width: 100%"
                      @change="(_, name) => selectedElement.page = name"
                    />
                  </el-form-item>
                </el-col>
                <el-col :span="12">
                  <el-form-item :label="$t('uiAutomation.element.componentName')">
                    <el-input v-model="selectedElement.component_name" :placeholder="$t('uiAutomation.element.componentNamePlaceholder')" />
                  </el-form-item>
                </el-col>
              </el-row>

              <el-row :gutter="20">
                <el-col :span="12">
                  <el-form-item :label="$t('uiAutomation.element.locatorStrategy')" prop="locator_strategy_id" required>
                    <el-select
                      v-model="selectedElement.locator_strategy_id"
                      :key="`strategy-${formKey}-${selectedElement.locator_strategy_id || 'null'}`"
                      :placeholder="$t('uiAutomation.element.rules.strategyRequired')"
                      value-key="id"
                      @blur="validateField('locator_strategy_id')"
                    >
                      <el-option
                        v-for="strategy in locatorStrategies"
                        :key="strategy.id"
                        :label="strategy.name"
                        :value="strategy.id"
                      />
                    </el-select>
                  </el-form-item>
                </el-col>
                <el-col :span="12">
                  <el-form-item :label="$t('uiAutomation.element.waitTimeout') + '(' + $t('uiAutomation.element.waitTimeoutUnit') + ')'">
                    <el-input-number v-model="selectedElement.wait_timeout" :min="1" :max="60" style="width: 100%" />
                  </el-form-item>
                </el-col>
              </el-row>

              <el-row :gutter="20">
                <el-col :span="12">
                  <el-form-item :label="$t('uiAutomation.element.forceAction')">
                    <el-switch
                      v-model="selectedElement.force_action"
                      :active-text="$t('uiAutomation.element.forceActionEnabled')"
                      :inactive-text="$t('uiAutomation.element.forceActionDisabled')"
                    />
                    <div class="form-help-text" style="margin-top: 5px;">
                      {{ $t('uiAutomation.element.forceActionTip') }}
                    </div>
                  </el-form-item>
                </el-col>
              </el-row>

              <el-form-item :label="$t('uiAutomation.element.locatorExpression')" prop="locator_value" required>
                <el-input v-model="selectedElement.locator_value" :placeholder="$t('uiAutomation.element.locatorExpressionPlaceholder')" @blur="validateField('locator_value')" />
                <div class="form-help-text">
                  {{ $t('uiAutomation.element.locatorTip.title') }}<br>
                  - {{ $t('uiAutomation.element.locatorTip.id') }}<br>
                  - {{ $t('uiAutomation.element.locatorTip.css') }}<br>
                  - {{ $t('uiAutomation.element.locatorTip.xpath') }}<br>
                  - {{ $t('uiAutomation.element.locatorTip.other') }}
                </div>
              </el-form-item>

              <el-form-item :label="$t('uiAutomation.element.locatorOptions')">
                <el-input v-model="selectedElement.locator_options_json" type="textarea" :rows="4" :placeholder="$t('uiAutomation.element.locatorOptionsPlaceholder')" @blur="validateLocatorOptions" />
              </el-form-item>

              <el-form-item :label="$t('uiAutomation.common.description')">
                <el-input v-model="selectedElement.description" type="textarea" :rows="3" :placeholder="$t('uiAutomation.element.descriptionPlaceholder')" />
              </el-form-item>
            </el-form>
          </div>
        </div>
          </div>
        </template>
      </ResizableSplitPane>
    </div>

    <!-- 创建页面对话框 -->
    <el-dialog v-model="showCreatePageDialog" :title="$t('uiAutomation.element.createPageTitle')" width="500px" :close-on-click-modal="false">
      <el-form ref="pageFormRef" :model="pageForm" :rules="pageRules" label-width="100px">
        <el-form-item :label="$t('uiAutomation.element.pageName')" prop="name">
          <el-input v-model="pageForm.name" :placeholder="$t('uiAutomation.element.pageNamePlaceholder')" />
        </el-form-item>
        <el-form-item :label="$t('uiAutomation.element.parentPage')">
          <el-select v-model="pageForm.parent_page" :placeholder="$t('uiAutomation.element.selectParentPage')" clearable>
            <el-option
              v-for="page in getAllPages()"
              :key="page.id"
              :label="page.name"
              :value="page.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item :label="$t('uiAutomation.common.description')" prop="description">
          <el-input v-model="pageForm.description" type="textarea" :rows="3" :placeholder="$t('uiAutomation.element.descriptionPlaceholder')" />
        </el-form-item>
      </el-form>

      <template #footer>
        <el-button @click="showCreatePageDialog = false">{{ $t('uiAutomation.common.cancel') }}</el-button>
        <el-button type="primary" @click="createPage">{{ $t('uiAutomation.common.confirm') }}</el-button>
      </template>
    </el-dialog>

    <!-- 右键菜单 -->
    <ul v-show="showContextMenu" class="context-menu" :style="{ left: contextMenuX + 'px', top: contextMenuY + 'px' }">
      <li @click="addContextElement">{{ $t('uiAutomation.element.contextMenu.addElement') }}</li>
      <!-- 只有在普通页面节点下才显示"新增子页面"选项 -->
      <li v-if="rightClickedNode && rightClickedNode.type === 'page' && rightClickedNode.id !== 'unassigned'" @click="addSubPage">
        {{ $t('uiAutomation.element.contextMenu.addSubPage') }}
      </li>
      <!-- "未关联页面"节点不显示编辑和删除选项 -->
      <li v-if="rightClickedNode && rightClickedNode.id !== 'unassigned'" @click="editNode">
        {{ $t('uiAutomation.element.contextMenu.edit') }}
      </li>
      <li v-if="rightClickedNode && rightClickedNode.id !== 'unassigned'" @click="deleteNode">
        {{ $t('uiAutomation.element.contextMenu.delete') }}
      </li>
    </ul>

    <!-- 编辑页面对话框 -->
    <el-dialog v-model="showEditPageDialog" :title="$t('uiAutomation.element.editPageTitle')" width="500px" :close-on-click-modal="false">
      <el-form ref="editPageFormRef" :model="editPageForm" :rules="pageRules" label-width="100px">
        <el-form-item :label="$t('uiAutomation.element.pageName')" prop="name">
          <el-input v-model="editPageForm.name" :placeholder="$t('uiAutomation.element.pageNamePlaceholder')" />
        </el-form-item>
        <el-form-item :label="$t('uiAutomation.element.parentPage')">
          <el-select v-model="editPageForm.parent_page" :placeholder="$t('uiAutomation.element.selectParentPage')" clearable>
            <el-option
              v-for="page in getAllPagesExceptCurrent(editPageForm.id)"
              :key="page.id"
              :label="page.name"
              :value="page.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item :label="$t('uiAutomation.common.description')" prop="description">
          <el-input v-model="editPageForm.description" type="textarea" :rows="3" :placeholder="$t('uiAutomation.element.descriptionPlaceholder')" />
        </el-form-item>
      </el-form>

      <template #footer>
        <el-button @click="showEditPageDialog = false">{{ $t('uiAutomation.common.cancel') }}</el-button>
        <el-button type="primary" @click="updatePage">{{ $t('uiAutomation.common.save') }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import ResizableSplitPane from '@/components/ResizableSplitPane.vue'
import SortableResourceTree from '@/components/SortableResourceTree.vue'
import ElementPageSelect from '@/components/ui-automation/ElementPageSelect.vue'
import { ref, reactive, computed, onMounted, onBeforeUnmount, watch } from 'vue'
import { getPreferredProjectId, useRememberedProject } from '@/utils/projectSelection'
import { useI18n } from 'vue-i18n'
import { buildElementPageOptions, canDropElementTreeNode, filterElementTree, getElementLibraryNodes } from '@/utils/ui-automation'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  Plus, FolderAdd, Document, Search, Edit, Delete,
  Folder, Document as DocumentIcon, Operation, DocumentCopy, ArrowDown
} from '@element-plus/icons-vue'
import {
  getUiProjectOptions,
  createElement,
  getElementDetail,
  updateElement,
  deleteElement,
  getElementTree,
  getProjectElementLocators,
  moveElementTreeNode,
  getElementGroupDetail,
  createElementGroup,
  updateElementGroup,
  deleteElementGroup,
  getLocatorStrategies,
  validateElementLocator,
  generateElementSuggestions
} from '@/api/ui_automation'

// 国际化
const { t } = useI18n()
const sidebarWidth = ref(300)

// 响应式数据
const projects = ref([])
const selectedProject = ref('')
useRememberedProject(selectedProject, projects, 'ui-automation')
const pages = ref([])
const locatorStrategies = ref([])
const treeData = ref([])
// 使用完整树，左侧的元素搜索不应限制表单可选的页面。
const pageOptions = computed(() => buildElementPageOptions(treeData.value))
const searchKeyword = ref('')
const treeLoading = ref(true)
const treeMoveLoading = ref(false)
const detailLoading = ref(false)
let elementTreeRequestId = 0
let elementDetailRequestId = 0
let treeProjectGeneration = 0
let elementLocators = new Map()
onBeforeUnmount(() => {
  treeProjectGeneration++
  elementTreeRequestId++
  elementDetailRequestId++
})
const selectedElement = ref(null)
const expandedKeys = ref([])
const treeKey = ref(0) // 用于强制重新渲染树组件
const formKey = ref(0) // 用于强制重新渲染表单组件

// 表单引用
const treeRef = ref(null)
const pageFormRef = ref(null)
const editPageFormRef = ref(null)
const elementFormRef = ref(null)
const elementHeaderFormRef = ref(null)

// 对话框控制
const showCreatePageDialog = ref(false)
const showEditPageDialog = ref(false)

// 右键菜单
const showContextMenu = ref(false)
const contextMenuX = ref(0)
const contextMenuY = ref(0)
const rightClickedNode = ref(null)

// 表单数据
const pageForm = reactive({
  name: '',
  description: '',
  parent_page: null
})

const editPageForm = reactive({
  id: null,
  name: '',
  description: '',
  parent_page: null
})

// 搜索只过滤展示树，原始树仍用于拖拽排序、复制及详情编辑。
const hasElementSearch = computed(() => Boolean(searchKeyword.value.trim()))
const visibleTreeData = computed(() => filterElementTree(treeData.value, searchKeyword.value))

// 搜索命中深层元素时展开其所在页面/分组，保证结果可见。
watch(visibleTreeData, tree => {
  if (!hasElementSearch.value) return
  const pageKeys = []
  const collect = nodes => nodes.forEach(node => {
    if (node.type !== 'page') return
    pageKeys.push(node.key)
    collect(node.children || [])
  })
  collect(tree)
  expandedKeys.value = [...new Set([...expandedKeys.value, ...pageKeys])]
})

// 表单验证规则
const pageRules = computed(() => ({
  name: [
    { required: true, message: t('uiAutomation.element.rules.pageNameRequired'), trigger: 'blur' }
  ]
}))

// 元素表单头部验证规则（元素名称）
const elementHeaderRules = computed(() => ({
  name: [
    { required: true, message: t('uiAutomation.element.rules.nameRequired'), trigger: 'blur' },
    { min: 1, max: 200, message: t('uiAutomation.element.rules.nameLength'), trigger: 'blur' }
  ]
}))

// 元素表单验证规则
const elementRules = computed(() => ({
  locator_strategy_id: [
    { required: true, message: t('uiAutomation.element.rules.strategyRequired'), trigger: 'change' }
  ],
  locator_value: [
    { required: true, message: t('uiAutomation.element.rules.locatorRequired'), trigger: 'blur' },
    { min: 1, max: 500, message: t('uiAutomation.element.rules.locatorLength'), trigger: 'blur' }
  ]
}))

// 获取元素类型标签
const getElementTypeLabel = (type) => {
  const typeKey = type?.toLowerCase()
  const typeMap = {
    'button': t('uiAutomation.element.elementTypes.button'),
    'input': t('uiAutomation.element.elementTypes.input'),
    'link': t('uiAutomation.element.elementTypes.link'),
    'dropdown': t('uiAutomation.element.elementTypes.dropdown'),
    'checkbox': t('uiAutomation.element.elementTypes.checkbox'),
    'radio': t('uiAutomation.element.elementTypes.radio'),
    'text': t('uiAutomation.element.elementTypes.text'),
    'image': t('uiAutomation.element.elementTypes.image'),
    'table': t('uiAutomation.element.elementTypes.table'),
    'form': t('uiAutomation.element.elementTypes.form'),
    'modal': t('uiAutomation.element.elementTypes.modal')
  }
  return typeMap[typeKey] || type
}

// 获取所有页面
const getAllPages = () => {
  const allPages = []

  const traverse = (nodes) => {
    nodes.forEach(node => {
      if (node.type === 'page' && !node.synthetic) {
        allPages.push({
          id: node.id,
          name: node.name
        })
      }
      if (node.children) {
        traverse(node.children)
      }
    })
  }

  traverse(treeData.value)
  return allPages
}

// 获取所有页面（除了指定ID的页面）
const getAllPagesExceptCurrent = (currentId) => {
  const allPages = []

  const traverse = (nodes) => {
    nodes.forEach(node => {
      if (node.type === 'page' && !node.synthetic && node.id !== currentId) {
        allPages.push({
          id: node.id,
          name: node.name
        })
      }
      if (node.children) {
        traverse(node.children)
      }
    })
  }

  traverse(treeData.value)
  return allPages
}

// 页面名称编辑相关
const editingNodeId = ref(null)
const editingNodeName = ref('')
const editInputRef = ref(null)

// 状态
const saving = ref(false)
const validating = ref(false)
const generating = ref(false)
const suggestions = ref([])

// 将关键变量暴露到window对象，方便在控制台调试
const exposeToWindow = () => {
  if (typeof window !== 'undefined') {
    window.ELEMENTS_DEBUG = {
      treeData,
      projects,
      selectedElement,
      loadElementTree,
      treeRef: typeof treeRef !== 'undefined' ? treeRef : null,
      expandedKeys,
      pages,
      $vm: { // 当前组件实例
        treeData: treeData.value,
        projects: projects.value,
        pages: pages.value,
        expandedKeys: expandedKeys.value
      }
    }
    console.log('=== Vue组件调试信息已暴露 ===')
    console.log('Window可用调试变量已设置')
    console.log('控制台可直接访问:')
    console.log('  window.ELEMENTS_DEBUG.treeData')
    console.log('  window.ELEMENTS_DEBUG.projects')
    console.log('  window.ELEMENTS_DEBUG.selectedElement')
    console.log('==============================')
  }
}

// 组件挂载
onMounted(async () => {
  console.log('=== 组件挂载开始 ===')

  await loadProjects()
  void loadLocatorStrategies()

  console.log('项目数量:', projects.value.length)
  console.log('定位策略:', locatorStrategies.value.length)

  if (projects.value.length > 0) {
    const preferredProjectId = getPreferredProjectId(projects.value, projects.value[0].id)
    console.log('设置初始项目为:', preferredProjectId)
    selectedProject.value = preferredProjectId
    await onProjectChange()
    console.log('onProjectChange完成')
  } else treeLoading.value = false

  // 暴露调试信息
  exposeToWindow()

  console.log('=== 组件挂载完成 ===')
})

// 加载项目列表
const loadProjects = async () => {
  try {
    projects.value = await getUiProjectOptions()
  } catch (error) {
    console.error('获取项目列表失败:', error)
  }
}

// 提供控制台调试帮助函数
const debugTree = () => {
  if (typeof window !== 'undefined') {
    console.log('=== 树数据调试 ===')
    console.log('treeData:', treeData.value)
    console.log('页面对象:',
      treeData.value.map(p => ({
        id: p.id,
        name: p.name,
        type: p.type,
        children: p.children?.length || 0,
        elementChildren: p.children?.filter(c => c.type === 'element').map(e => e.name) || []
      }))
    )

    // 找出所有元素
    const allElements = []
    const findElements = (nodes, parent) => {
      nodes.forEach(node => {
        if (node.type === 'element') {
          allElements.push({
            name: node.name,
            id: node.id,
            parent: parent
          })
        } else if (node.type === 'page' && node.children) {
          findElements(node.children, node.name)
        }
      })
    }
    findElements(treeData.value, null)
    console.log('所有元素:', allElements)

    // 暴露到window
    window.debugTreeData = debugTree
    console.log('调试函数已挂载到 window.debugTreeData()')
    console.log('===============================')
  }
}

// 加载定位策略
const loadLocatorStrategies = async () => {
  try {
    const response = await getLocatorStrategies()
    locatorStrategies.value = response.data?.results || response.data || []
  } catch (error) {
    console.error('获取定位策略失败:', error)
  }
}

const setElementTree = (data) => {
  const hadUnassigned = treeData.value.some(node => node.synthetic)
  treeData.value = data
  pages.value = getElementLibraryNodes(data, 'page')
  const pageKeys = new Set(pages.value.map(page => page.key))
  // 虚拟分组首次出现时展开；之后尊重用户的折叠状态，不将它加入表单选项。
  if (data.some(node => node.synthetic)) {
    pageKeys.add('group:unassigned')
    if (!hadUnassigned) expandedKeys.value.push('group:unassigned')
  }
  expandedKeys.value = expandedKeys.value.filter(key => pageKeys.has(key))
}

const loadElementTree = async () => {
  const requestId = ++elementTreeRequestId
  const requestedProject = selectedProject.value
  if (!requestedProject) {
    treeData.value = []
    pages.value = []
    treeLoading.value = false
    return
  }

  treeLoading.value = true
  try {
    const { data } = await getElementTree({ project: requestedProject })
    if (requestId !== elementTreeRequestId || String(selectedProject.value) !== String(requestedProject)) return
    setElementTree(data)
  } catch (error) {
    if (requestId !== elementTreeRequestId) return
    // 同项目刷新失败时保留上次已确认的树，拖拽组件会丢弃临时副本。
    console.error('获取元素树失败:', error)
  } finally {
    if (requestId === elementTreeRequestId) treeLoading.value = false
  }
}

// 项目切换
const onProjectChange = async () => {
  const generation = ++treeProjectGeneration
  const project = selectedProject.value
  elementLocators = new Map()
  elementDetailRequestId++
  detailLoading.value = false
  treeMoveLoading.value = false
  showContextMenu.value = false
  setElementTree([])
  selectedElement.value = null
  suggestions.value = []
  searchKeyword.value = ''

  console.log('=== 项目切换调试 ===')
  console.log('当前项目ID:', selectedProject.value)

  await loadElementTree()
  if (generation !== treeProjectGeneration) return

  console.log('项目切换完成，检查treeData:', treeData.value)
  console.log('treeData长度:', treeData.value.length)
  if (treeData.value.length > 0) {
    console.log('第一页信息:', {
      id: treeData.value[0].id,
      name: treeData.value[0].name,
      type: treeData.value[0].type,
      children: treeData.value[0].children?.length || 0
    })
  }

  // 项目切换时强制刷新树
  treeKey.value += 1
  // 左侧树可先操作，项目定位器返回后供右侧详情复用。
  if (project) {
    void getProjectElementLocators(project).then(({ data }) => {
      if (generation !== treeProjectGeneration) return
      elementLocators = new Map(data.map(locator => [locator.id, locator]))
    }).catch(error => console.error('获取项目元素定位器失败:', error))
  }
}

// 创建空元素
const createEmptyElement = () => {
  elementDetailRequestId++
  detailLoading.value = false
  selectedElement.value = {
    name: '',
    element_type: 'BUTTON',
    group_id: null,
    page: '',
    component_name: '',
    locator_strategy_id: null, // 使用null而不是空字符串
    locator_value: '',
    locator_options: {},
    locator_options_json: '{}',
    wait_timeout: 5,
    force_action: false,  // 强制操作选项，默认禁用
    description: ''
  }
}

// 验证单个字段（用于失焦验证）
const validateField = async (field) => {
  if (!elementFormRef.value) return
  try {
    await elementFormRef.value.validateField(field)
  } catch (error) {
    // 验证失败，不需要做任何处理，错误会自动显示
  }
}

// 验证头部表单字段（元素名称）
const validateHeaderField = async (field) => {
  if (!elementHeaderFormRef.value) return
  try {
    await elementHeaderFormRef.value.validateField(field)
  } catch (error) {
    // 验证失败，不需要做任何处理，错误会自动显示
  }
}

// 验证整个元素表单
const validateElementForm = async () => {
  const results = await Promise.allSettled([
    elementHeaderFormRef.value?.validate() ?? Promise.resolve(),
    elementFormRef.value?.validate() ?? Promise.resolve()
  ])

  // 检查是否有验证失败的情况
  const hasFailed = results.some(result => result.status === 'rejected')
  return !hasFailed
}

// 创建页面
const createPage = async () => {
  const validate = await pageFormRef.value.validate()
  if (!validate) return

  try {
    // 构建创建页面的参数，正确处理父页面参数
    const pageData = {
      name: pageForm.name,
      description: pageForm.description,
      project: selectedProject.value
    }

    // 只有当父页面ID存在且不为空时才添加parent_group字段
    if (pageForm.parent_page) {
      pageData.parent_group = pageForm.parent_page
    }

    await createElementGroup(pageData)

    ElMessage.success(t('uiAutomation.element.messages.pageCreateSuccess'))
    showCreatePageDialog.value = false

    // 重置表单
    Object.assign(pageForm, {
      name: '',
      description: '',
      parent_page: null
    })

    // 重新加载页面和树
    await loadElementTree()

    // 强制刷新树组件
    treeKey.value += 1
  } catch (error) {
    console.error('创建页面失败:', error)
    ElMessage.error(t('uiAutomation.element.messages.pageCreateFailed'))
  }
}

// 详情接口返回嵌套的 group，树选择器和写入接口使用同一个数值 ID。
const setElementDetail = data => {
  selectedElement.value = {
    ...data,
    group_id: data.group?.id ?? data.group_id ?? null,
    locator_options: data.locator_options || {},
    locator_options_json: JSON.stringify(data.locator_options || {}, null, 2)
  }
  formKey.value += 1
}

const fetchElementDetail = async id => {
  const locator = elementLocators.get(id)
  const { data } = await getElementDetail(id, locator ? { locator_version: locator.locator_version } : undefined)
  // 详情在定位器版本变化时自带最新字段，优先使用服务端这次返回的内容。
  return { ...locator, ...data }
}

// 节点点击
const onNodeClick = async (data) => {
  if (data.type === 'element') {
    const requestId = ++elementDetailRequestId
    detailLoading.value = true
    try {
      const detail = await fetchElementDetail(data.id)
      if (requestId !== elementDetailRequestId) return
      setElementDetail(detail)
    } catch (error) {
      if (requestId !== elementDetailRequestId) return
      console.error('获取元素详情失败:', error)
      ElMessage.error(t('uiAutomation.element.messages.getDetailFailed'))
    } finally {
      if (requestId === elementDetailRequestId) detailLoading.value = false
    }
  }
}

const validateLocatorOptions = () => {
  if (!selectedElement.value) return true
  try {
    const parsed = JSON.parse(selectedElement.value.locator_options_json || '{}')
    if (!parsed || Array.isArray(parsed) || typeof parsed !== 'object') throw new Error()
    selectedElement.value.locator_options = parsed
    selectedElement.value.locator_options_json = JSON.stringify(parsed, null, 2)
    return true
  } catch {
    ElMessage.error(t('uiAutomation.element.locatorOptionsInvalid'))
    return false
  }
}

// 过滤结果缺少部分同级节点；详情、保存及移动请求进行中也不能开始新拖拽。
const canDragElementTree = computed(() => Boolean(selectedProject.value) && !hasElementSearch.value &&
  !treeLoading.value && !treeMoveLoading.value && !detailLoading.value && !saving.value)
const allowTreeDrag = node => canDragElementTree.value && !node.data.synthetic

const syncMovedElement = source => {
  const selected = selectedElement.value
  if (!selected?.id || source !== `element:${selected.id}`) return
  const moved = getElementLibraryNodes(treeData.value, 'element').find(node => node.key === source)
  if (!moved || moved.group_id === (selected.group?.id ?? null)) return
  // 仅同步实际变化的归属，不能用树的轻量字段覆盖正在编辑的表单。
  selected.group = moved.group_id == null ? null : { id: moved.group_id, name: moved.page }
  selected.group_id = moved.group_id
  selected.page = moved.page
}

const persistElementTreeMove = async (source, target, position) => {
  const project = selectedProject.value
  const generation = treeProjectGeneration
  const isCurrentProject = () => generation === treeProjectGeneration && project === selectedProject.value
  treeMoveLoading.value = true
  try {
    const { data } = await moveElementTreeNode({ project, source, target, position })
    if (!isCurrentProject()) return
    setElementTree(data.tree)
    syncMovedElement(source)
    if (data.parent !== null || source.startsWith('element:')) {
      onNodeExpand({ key: `group:${data.parent ?? 'unassigned'}` })
    }
    ElMessage.success(t('uiAutomation.element.messages.orderSaveSuccess'))
  } catch (error) {
    if (!isCurrentProject()) return
    ElMessage.error(error.response?.data?.detail || t('uiAutomation.element.messages.orderSaveFailed'))
    // 断网前移动可能已提交，重新读取服务端确认实际归属。
    await loadElementTree()
    if (isCurrentProject()) syncMovedElement(source)
  } finally {
    if (isCurrentProject()) treeMoveLoading.value = false
  }
}

const getCopyName = (name) => {
  const baseName = `${name || t('uiAutomation.element.elementName')}_copy`
  const names = new Set()
  const collect = (nodes) => nodes.forEach(node => {
    if (node.type === 'element') names.add(node.name)
    if (node.children) collect(node.children)
  })
  collect(treeData.value)
  if (!names.has(baseName)) return baseName
  let index = 2
  while (names.has(`${baseName}_${index}`)) index += 1
  return `${baseName}_${index}`
}

const copyElementNode = async (node) => {
  try {
    const response = await getElementDetail(node.id)
    const source = response.data
    await createElement({
      project_id: selectedProject.value,
      group_id: node.group_id || null,
      name: getCopyName(source.name),
      page: source.page || node.page || '',
      component_name: source.component_name || '',
      description: source.description || '',
      element_type: source.element_type || 'BUTTON',
      locator_strategy_id: source.locator_strategy_id || source.locator_strategy?.id,
      locator_value: source.locator_value || '',
      locator_options: source.locator_options || {},
      wait_timeout: source.wait_timeout || 5,
      force_action: Boolean(source.force_action),
      is_unique: Boolean(source.is_unique),
      is_visible: source.is_visible !== false,
      is_enabled: source.is_enabled !== false,
      order: (source.order || 0) + 1
    })
    ElMessage.success(t('uiAutomation.element.messages.copySuccess'))
    await loadElementTree()
    treeKey.value += 1
  } catch (error) {
    console.error('复制元素失败:', error)
    ElMessage.error(t('uiAutomation.element.messages.copyFailed'))
  }
}

const deleteElementNode = async (node) => {
  rightClickedNode.value = node
  await deleteNode()
}

// 节点右键点击
const onNodeRightClick = (event, data) => {
  if (data.type === 'element') {
    showContextMenu.value = false
    return
  }

  console.log('Node right click event:', event, 'Data:', data)
  event.preventDefault()

  // 隐藏现有菜单
  showContextMenu.value = false

  // 设置右键点击的节点
  rightClickedNode.value = data
  console.log('Set right clicked node:', data)

  // 设置菜单位置
  contextMenuX.value = event.clientX
  contextMenuY.value = event.clientY

  // 显示菜单
  showContextMenu.value = true
  console.log('Show context menu at:', contextMenuX.value, contextMenuY.value)

  // 添加全局点击监听器以隐藏菜单
  const hideMenu = () => {
    console.log('Hide context menu')
    showContextMenu.value = false
    document.removeEventListener('click', hideMenu)
  }

  // 延迟添加监听器，避免立即触发
  setTimeout(() => {
    document.addEventListener('click', hideMenu)
  }, 100)
}

// 节点展开
const onNodeExpand = (data) => {
  if (!expandedKeys.value.includes(data.key)) {
    expandedKeys.value.push(data.key)
  }
}

// 节点收起
const onNodeCollapse = (data) => {
  const index = expandedKeys.value.indexOf(data.key)
  if (index > -1) {
    expandedKeys.value.splice(index, 1)
  }
}

// 保存元素
const saveElement = async () => {
  if (!selectedElement.value) return

  // 验证表单
  const isValid = await validateElementForm()
  if (!isValid) {
    ElMessage.error(t('uiAutomation.element.messages.saveFailed'))
    return
  }
  if (!validateLocatorOptions()) return

  try {
    saving.value = true
    const element = selectedElement.value
    const generation = treeProjectGeneration
    // 新建和编辑均按 ID 提交；清空时必须显式传 null，避免后端按页面名重新分组。
    const payload = {
      project_id: selectedProject.value,
      group_id: element.group_id ?? null,
      page: element.page,
      name: element.name,
      element_type: element.element_type,
      component_name: element.component_name,
      description: element.description,
      locator_strategy_id: element.locator_strategy_id,
      locator_value: element.locator_value,
      locator_options: element.locator_options || {},
      wait_timeout: element.wait_timeout,
      force_action: element.force_action
    }
    const response = element.id ? await updateElement(element.id, payload) : await createElement(payload)
    if (generation !== treeProjectGeneration) return
    const { data } = await getElementDetail(element.id ?? response.data.id)
    if (generation !== treeProjectGeneration) return
    if (selectedElement.value === element) setElementDetail(data)
    ElMessage.success(t(element.id ? 'uiAutomation.element.messages.saveSuccess' : 'uiAutomation.element.messages.createSuccess'))
    await loadElementTree()
    if (generation !== treeProjectGeneration) return
    // 选择深层页面后，左侧树也展开到该页面。
    const byId = new Map(pages.value.map(page => [page.id, page]))
    let page = byId.get(data.group?.id ?? data.group_id)
    while (page) {
      onNodeExpand(page)
      page = byId.get(page.parent_group)
    }
    treeKey.value += 1
  } catch (error) {
    console.error('保存元素失败:', error)
    ElMessage.error(t('uiAutomation.element.messages.saveFailed') + ': ' + (error.response?.data?.message || error.message || t('uiAutomation.messages.error.unknown')))
  } finally {
    saving.value = false
  }
}

// 验证元素
const validateElement = async () => {
  if (!selectedElement.value) return

  try {
    validating.value = true
    const response = await validateElementLocator(selectedElement.value.id)
    const result = response.data

    if (result.is_valid) {
      ElMessage.success(t('uiAutomation.element.messages.validateSuccess'))
    } else {
      ElMessage.error(`${t('uiAutomation.element.messages.validateFailed')}: ${result.validation_message}`)
    }
  } catch (error) {
    ElMessage.error(t('uiAutomation.element.messages.validateFailed'))
    console.error('验证元素失败:', error)
  } finally {
    validating.value = false
  }
}

// 生成建议
const generateSuggestions = async () => {
  if (!selectedElement.value) return

  try {
    generating.value = true
    const response = await generateElementSuggestions(selectedElement.value.id)
    suggestions.value = response.data.suggestions
  } catch (error) {
    console.error('生成建议失败:', error)
  } finally {
    generating.value = false
  }
}

// 保存页面名称
const savePageName = () => {
  // TODO: 实现页面名称保存
  editingNodeId.value = null
}

// 取消编辑
const cancelEdit = () => {
  editingNodeId.value = null
}

// 右键菜单操作函数
// 新增元素
const addContextElement = () => {
  console.log('Add context element clicked')
  showContextMenu.value = false
  createEmptyElement()

  // 如果右键点击的是页面节点，设置元素的页面
  if (rightClickedNode.value && rightClickedNode.value.type === 'page') {
    // 特殊处理：如果是"未关联页面"节点，不设置page和group_id
    if (rightClickedNode.value.id === 'unassigned') {
      console.log('在未关联页面节点下添加元素，不设置page和group_id')
      return
    }

    if (selectedElement.value) {
      selectedElement.value.page = rightClickedNode.value.name
      // 同时设置group_id，确保元素能正确关联到页面
      selectedElement.value.group_id = rightClickedNode.value.id
    }
  }
}

// 新增子页面
const addSubPage = () => {
  console.log('Add sub page clicked')
  showContextMenu.value = false

  // 禁止在"未关联页面"节点下创建子页面
  if (rightClickedNode.value && rightClickedNode.value.id === 'unassigned') {
    ElMessage.warning('未关联页面节点下不能创建子页面')
    return
  }

  showCreatePageDialog.value = true

  // 如果右键点击的是页面节点，设置父页面
  if (rightClickedNode.value && rightClickedNode.value.type === 'page') {
    pageForm.parent_page = rightClickedNode.value.id
  }
}

// 编辑节点
const editNode = async () => {
  console.log('Edit node clicked, rightClickedNode:', rightClickedNode.value)
  showContextMenu.value = false

  if (!rightClickedNode.value) {
    console.log('No right clicked node')
    return
  }

  console.log('Editing node:', rightClickedNode.value)
  console.log('Node type:', rightClickedNode.value.type)

  // 禁止编辑"未关联页面"节点
  if (rightClickedNode.value.id === 'unassigned') {
    ElMessage.warning('未关联页面节点不能编辑')
    return
  }

  if (rightClickedNode.value.type === 'page') {
    // 树不携带描述正文，编辑分组前读取详情，防止将未加载的描述清空。
    const project = selectedProject.value
    const groupId = rightClickedNode.value.id
    try {
      const { data } = await getElementGroupDetail(groupId)
      if (project !== selectedProject.value || groupId !== rightClickedNode.value?.id) return
      editPageForm.id = data.id
      editPageForm.name = data.name
      editPageForm.description = data.description || ''
      editPageForm.parent_page = data.parent_group || null
      showEditPageDialog.value = true
    } catch (error) {
      ElMessage.error(t('uiAutomation.element.messages.getDetailFailed'))
    }
  } else if (rightClickedNode.value.type === 'element') {
    await onNodeClick(rightClickedNode.value)
  } else {
    console.log('Unknown node type:', rightClickedNode.value.type)
  }
}

// 删除节点
const deleteNode = async () => {
  console.log('Delete node clicked, rightClickedNode:', rightClickedNode.value)
  showContextMenu.value = false

  if (!rightClickedNode.value) return

  // 禁止删除"未关联页面"节点
  if (rightClickedNode.value.id === 'unassigned') {
    ElMessage.warning('未关联页面节点不能删除')
    return
  }

  try {
    await ElMessageBox.confirm(
      t('uiAutomation.element.messages.confirmDeleteNode', { name: rightClickedNode.value.name }),
      t('uiAutomation.common.confirmDelete'),
      {
        type: 'warning',
        confirmButtonText: t('uiAutomation.common.confirm'),
        cancelButtonText: t('uiAutomation.common.cancel')
      }
    )

    console.log('Deleting node:', rightClickedNode.value)

    if (rightClickedNode.value.type === 'page') {
      // 删除页面（分组）
      console.log('Calling deleteElementGroup with id:', rightClickedNode.value.id)
      await deleteElementGroup(rightClickedNode.value.id)
      ElMessage.success(t('uiAutomation.element.messages.pageDeleteSuccess'))
    } else if (rightClickedNode.value.type === 'element') {
      // 删除元素
      console.log('Calling deleteElement with id:', rightClickedNode.value.id)
      await deleteElement(rightClickedNode.value.id)
      ElMessage.success(t('uiAutomation.element.messages.deleteSuccess'))
      // 如果当前选中的是被删除的元素，清空选中
      if (selectedElement.value && selectedElement.value.id === rightClickedNode.value.id) {
        selectedElement.value = null
      }
    }

    console.log('Reload data after deletion')

    // 重新加载数据
    await loadElementTree()

    // 强制刷新树组件
    treeKey.value += 1
  } catch (error) {
    if (error !== 'cancel') {
      console.error('删除失败:', error)
      ElMessage.error(t('uiAutomation.element.messages.deleteFailed'))
    }
  }
}

// 更新页面
const updatePage = async () => {
  console.log('Update page function called')
  console.log('Edit page form ref:', editPageFormRef.value)

  if (!editPageFormRef.value) {
    console.log('No edit page form ref')
    return
  }

  const validate = await editPageFormRef.value.validate()
  console.log('Validation result:', validate)
  if (!validate) {
    console.log('Validation failed')
    return
  }

  console.log('Updating page with data:', editPageForm)

  try {
    // 构建更新页面的参数，正确处理父页面参数
    const pageData = {
      name: editPageForm.name,
      description: editPageForm.description,
      project: selectedProject.value
    }

    // 只有当父页面ID存在且不为空时才添加parent_group字段
    // 如果父页面ID为null，表示取消父页面关联
    if (editPageForm.parent_page !== undefined) {
      pageData.parent_group = editPageForm.parent_page
    }

    await updateElementGroup(editPageForm.id, pageData)

    ElMessage.success(t('uiAutomation.element.messages.pageUpdateSuccess'))
    showEditPageDialog.value = false

    // 重新加载页面和树
    await loadElementTree()

    // 强制刷新树组件
    treeKey.value += 1
  } catch (error) {
    console.error('更新页面失败:', error)
    ElMessage.error(t('uiAutomation.element.messages.pageUpdateFailed'))
  }
}
</script>

<style scoped>
.element-manager {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.element-layout {
  display: flex;
  flex: 1;
  min-height: 0;
  overflow: hidden;
}

.sidebar {
  width: 100%;
  border-right: 1px solid #e4e7ed;
  display: flex;
  flex-direction: column;
  background: white;
}

.sidebar-header {
  padding: 10px;
  border-bottom: 1px solid #e4e7ed;
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 10px;
  flex-wrap: nowrap;
}

/* 与接口管理页面保持一致：项目选择和搜索/操作分两行，侧栏变窄时搜索框自动收缩。 */
.sidebar-header > .el-select {
  width: 100%;
  flex: 1 1 auto;
  min-width: 0;
}

.page-container .header-actions {
  display: flex;
  align-items: center;
  flex: 1 1 auto;
  min-width: 0;
  gap: 6px;
  margin-left: 0;
  white-space: nowrap;

  :deep(.el-button) {
    flex: 0 0 auto;
  }

  :deep(.el-button + .el-button) {
    margin-left: 0;
  }
}

.element-search {
  flex: 1 1 0;
  min-width: 0;
}

.page-tree {
  flex: 1;
  overflow-y: auto;
  padding: 10px;
}

.tree-node {
  display: flex;
  align-items: center;
  min-width: 0;
  gap: 5px;
  padding: 5px 0;
}

.tree-node > .el-icon {
  flex: 0 0 auto;
}

.node-label {
  flex: 1 1 0;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.element-type-tag {
  flex: 0 0 auto;
  font-size: 12px;
  padding: 2px 6px;
  border-radius: 4px;
  background-color: #ecf5ff;
  color: #409eff;
}

.node-actions {
  display: none;
  align-items: center;
  margin-left: auto;
}

.tree-node:hover .node-actions {
  display: inline-flex;
}

.node-actions .el-button {
  margin-left: 2px;
  padding: 2px;
}

.main-content {
  flex: 1;
  min-width: 0;
  overflow: auto;
  padding: 20px;
  background: white;
}

.empty-state {
  display: flex;
  align-items: center;
  justify-content: center;
  height: 100%;
}

.element-header {
  margin-bottom: 20px;
  border-bottom: 1px solid #e4e7ed;
}

.element-info {
  display: flex;
  align-items: center;
  gap: 10px;
}

.usage-count {
  min-width: 24px;
  color: #606266;
  text-align: center;
}

.element-form {
  margin-top: 20px;
}

.form-help-text {
  font-size: 12px;
  color: #909399;
  margin-top: 5px;
}

/* 右键菜单样式 */
.context-menu {
  position: fixed;
  z-index: 9999;
  background: white;
  border: 1px solid #e4e7ed;
  border-radius: 4px;
  box-shadow: 0 2px 12px 0 rgba(0, 0, 0, 0.1);
  padding: 5px 0;
  margin: 0;
  list-style: none;
  min-width: 120px;
}

.context-menu li {
  padding: 8px 15px;
  cursor: pointer;
  font-size: 14px;
  color: #606266;
}

.context-menu li:hover {
  background-color: #f5f7fa;
  color: #409eff;
}
</style>
