<template>
  <div class="test-case-manager page-container" @click="showFolderContextMenu = false">
    <div class="page-header">
      <h1 class="page-title">{{ t('uiAutomation.testCase.title') }}</h1>
      <div class="header-actions">
        <el-select v-model="projectId" :placeholder="t('uiAutomation.project.selectProject')" class="project-selector" @change="onProjectChange()">
          <el-option v-for="project in projects" :key="project.id" :label="project.name" :value="project.id" />
        </el-select>
        <el-button :disabled="!projectId" @click="openStorageStateManager">
          {{ t('uiAutomation.storageState.title') }}
          <span v-if="storageStateTotal" class="header-count">{{ storageStateTotal }}</span>
        </el-button>
        <el-tooltip :content="t('uiAutomation.variables.selectProject')" :disabled="!!projectId">
          <span>
            <el-button :disabled="!projectId || projectVariablesLoading" :loading="projectVariablesLoading" @click="openVariablesDialog">
              <el-icon><Setting /></el-icon>
              {{ t('uiAutomation.variables.title') }}
              <span v-if="currentVariables.length" class="header-count">{{ currentVariables.length }}</span>
            </el-button>
          </span>
        </el-tooltip>
        <el-button type="primary" @click="showCreateDialog = true">
          <el-icon><Plus /></el-icon>
          {{ t('uiAutomation.testCase.newTestCase') }}
        </el-button>
      </div>
    </div>

    <div class="main-content">
      <ResizableSplitPane v-model="leftPanelWidth" :min-size="240" :max-size="520" :second-min-size="480" :storage-key="'ui-automation.test-cases.sidebar-width'">
        <template #first>
      <!-- 左侧：测试用例列表 -->
          <div class="left-panel">
        <div class="panel-header">
          <!-- 搜索框随侧栏伸缩，新建目录按钮固定在右侧。 -->
            <el-input
              class="case-search"
              v-model="searchKeyword"
              :placeholder="t('uiAutomation.testCase.searchPlaceholder')"
              clearable
              @click.stop
              @clear="clearCaseSearch"
            >
              <template #prefix>
                <el-icon><Search /></el-icon>
              </template>
            </el-input>
            <el-button text class="case-filter-button" :title="t(showCaseFilters ? 'uiAutomation.testCase.hideFilters' : 'uiAutomation.testCase.showFilters')" @click.stop="showCaseFilters = !showCaseFilters">
              <el-icon><Filter /></el-icon>
            </el-button>
            <el-button
              text
              class="tree-toggle-button"
              :disabled="!testCaseFolders.length"
              :aria-label="t(allFoldersExpanded ? 'uiAutomation.testCase.foldAll' : 'uiAutomation.testCase.expandAll')"
              @click.stop="toggleAllFolders"
            >
              <el-icon><Fold v-if="allFoldersExpanded" /><Expand v-else /></el-icon>
            </el-button>
            <el-button
              text
              class="folder-create-button"
              :disabled="!projectId"
              :title="t('uiAutomation.testCase.folder.create')"
              @click.stop="createFolder()"
            >
              <el-icon><FolderAdd /></el-icon>
            </el-button>
        </div>
        <div v-if="showCaseFilters" class="case-filter-row">
          <UserSelect v-model="caseFilters.created_by" :options="projectMembers" clearable :placeholder="t('uiAutomation.testCase.createdBy')" />
          <el-select v-model="caseFilters.priority" clearable :placeholder="t('uiAutomation.testCase.priority')">
            <el-option :label="t('uiAutomation.testCase.priorityHigh')" value="high" />
            <el-option :label="t('uiAutomation.testCase.priorityMedium')" value="medium" />
            <el-option :label="t('uiAutomation.testCase.priorityLow')" value="low" />
          </el-select>
          <el-button @click="resetCaseFilters">{{ t('uiAutomation.common.reset') }}</el-button>
        </div>

        <div v-if="hasCaseTreeFilters" class="tree-drag-hint">{{ t('uiAutomation.testCase.treeDrag.filtered') }}</div>
        <SortableResourceTree
          :key="projectId"
          panel-class="test-case-list"
          v-loading="testCaseTreeLoading || treeMoveLoading"
          :nodes="testCaseTree"
          :expanded-keys="[...expandedFolderKeys]"
          :disabled="!canDragCaseTree"
          :move="persistCaseTreeMove"
          @drag-start="showFolderContextMenu = false"
          @node-expand="onFolderNodeExpand"
          @node-collapse="onFolderNodeCollapse"
          @node-contextmenu="onFolderNodeContextMenu"
        >
            <template #default="{ data }">
              <div
                class="test-case-tree-node"
                :class="{ active: data.type === 'testCase' && selectedTestCase?.id === data.id }"
                @click.stop="data.type === 'testCase' && selectTestCase(data)"
              >
                <el-icon v-if="data.type === 'folder'"><Folder /></el-icon>
                <el-icon v-else><Document /></el-icon>
                <div class="test-case-tree-content">
                  <div class="test-case-tree-title">
                    <!-- 长名称省略显示，悬停时提示完整的目录或用例名称。 -->
                    <span class="test-case-tree-name" :title="data.name">{{ data.name }}</span>
                    <div v-if="data.type === 'testCase'" class="case-actions">
                      <el-button size="small" text :title="t('uiAutomation.testCase.copy.title')" @click.stop="copyTestCase(data)"><el-icon><CopyDocument /></el-icon></el-button>
                      <el-button size="small" text type="danger" :title="t('uiAutomation.testCase.delete.title')" @click.stop="deleteTestCase(data)"><el-icon><Delete /></el-icon></el-button>
                    </div>
                    <span v-if="data.type === 'testCase'" class="case-step-count">{{ data.steps_count }}</span>
                    <el-tag
                      v-if="data.type === 'testCase'"
                      class="case-status-tag"
                      size="small"
                      :type="getStatusTag(data.status)"
                    >
                      {{ getStatusText(data.status) }}
                    </el-tag>
                  </div>
                </div>
              </div>
            </template>
          <template #footer>
            <el-empty v-if="!testCaseTreeLoading && !testCaseTree.length" :description="t('uiAutomation.common.noData')" />
          </template>
        </SortableResourceTree>
        <ul
          ref="folderContextMenuRef"
          v-show="showFolderContextMenu"
          class="folder-context-menu"
          :style="{ left: folderContextMenuX + 'px', top: folderContextMenuY + 'px' }"
          @click.stop
        >
          <template v-if="contextTreeNode?.type === 'folder'">
            <li @click="createFolder(contextTreeNode)">{{ t('uiAutomation.testCase.folder.createSubfolder') }}</li>
            <li v-if="contextTreeNode.id" @click="renameFolder(contextTreeNode)">{{ t('uiAutomation.testCase.folder.rename') }}</li>
            <li v-if="contextTreeNode.id" class="danger" @click="deleteFolder(contextTreeNode)">{{ t('uiAutomation.common.delete') }}</li>
          </template>
          <li v-else-if="contextTreeNode?.type === 'testCase'" @click="openMoveTestCaseDialog(contextTreeNode)">{{ t('uiAutomation.testCase.folder.move') }}</li>
        </ul>
          </div>
        </template>

        <template #second>
          <!-- 右侧：测试用例详情和步骤编辑 -->
          <div class="right-panel" v-loading="testCaseDetailLoading">
        <div v-if="selectedTestCase" class="test-case-detail">
          <div class="detail-header">
            <div class="detail-title-row">
              <span class="detail-id">ID {{ selectedTestCase.id }}</span>
              <el-input
                v-model="selectedTestCase.name"
                class="detail-title-input"
                :placeholder="t('uiAutomation.testCase.caseNamePlaceholder')"
                :aria-label="t('uiAutomation.testCase.caseName')"
              />
              <div class="detail-title-actions">
                <el-dropdown trigger="click" @command="updatePriority">
                  <el-tag class="detail-priority-tag" :type="getPriorityTag(selectedTestCase.priority)" aria-label="优先级">
                    {{ getPriorityText(selectedTestCase.priority) }}
                    <el-icon><ArrowDown /></el-icon>
                  </el-tag>
                  <template #dropdown>
                    <el-dropdown-menu>
                      <el-dropdown-item v-for="option in priorityOptions" :key="option.value" :command="option.value">
                        <el-tag :type="getPriorityTag(option.value)">{{ getPriorityText(option.value) }}</el-tag>
                      </el-dropdown-item>
                    </el-dropdown-menu>
                  </template>
                </el-dropdown>
                <el-button
                  v-if="linkedTestCases.length"
                  class="linked-test-case-button"
                  :icon="Link"
                  @click="openLinkedTestCases"
                >
                  {{ t('testcase.title') }}
                </el-button>
                <el-button v-else :icon="Plus" @click="openFunctionalCaseSelector">
                  {{ t('uiAutomation.testCase.linkCases') }}
                </el-button>
              </div>
            </div>
            <el-input
              v-model="selectedTestCase.description"
              class="detail-description-input"
              type="textarea"
              :autosize="{ minRows: 1, maxRows: 3 }"
              :placeholder="t('uiAutomation.testCase.caseDescPlaceholder')"
              :aria-label="t('uiAutomation.testCase.caseDescription')"
            />
            <div class="detail-meta">
              <span
                v-if="!creatorEditing"
                class="detail-creator-label"
                @mouseenter="enterCreatorEditing"
                @click.stop="enterCreatorEditing"
              >{{ selectedTestCase.created_by_name || '-' }}</span>
              <UserSelect
                v-else
                ref="creatorSelectRef"
                v-model="selectedTestCase.created_by"
                :options="projectMembers"
                class="detail-creator-select"
                size="small"
                :aria-label="t('uiAutomation.testCase.createdBy')"
                @change="onCreatorChange"
                @blur="exitCreatorEditing"
                @visible-change="onCreatorDropdownVisibleChange"
              />
              <span v-if="selectedTestCase.updated_at">{{ t('uiAutomation.testCase.updatedAt', { time: formatTime(selectedTestCase.updated_at) }) }}</span>
              <span v-if="selectedTestCase.created_at">{{ t('uiAutomation.testCase.createdAt', { time: formatTime(selectedTestCase.created_at) }) }}</span>
            </div>
            <!-- 工具栏控件统一使用中等尺寸，与步骤编排区域保持一致。 -->
            <div class="detail-actions">
              <el-dropdown trigger="click" @command="handleStepCommand">
                <el-button size="default" :icon="Plus">
                  {{ t('uiAutomation.testCase.addStep') }}
                  <el-icon class="el-icon--right"><ArrowDown /></el-icon>
                </el-button>
                <template #dropdown>
                  <el-dropdown-menu>
                    <el-dropdown-item command="prerequisites" :icon="Link">
                      {{ t('uiAutomation.testCase.prerequisite.title') }}
                    </el-dropdown-item>
                    <el-dropdown-item command="step" :icon="Plus">
                      {{ t('uiAutomation.testCase.addStep') }}
                    </el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
              <el-select v-model="selectedEngine" :placeholder="t('uiAutomation.testCase.selectEngine')" size="default" style="width: 130px; margin-right: 10px">
                <el-option label="Playwright" value="playwright" />
                <el-option label="Selenium" value="selenium" />
              </el-select>
              <el-select v-model="selectedBrowser" :placeholder="t('uiAutomation.testCase.selectBrowser')" size="default" style="width: 120px; margin-right: 10px">
                <el-option label="Chrome" value="chrome" />
                <el-option label="Firefox" value="firefox" />
                <el-option label="Safari" value="safari" />
                <el-option label="Edge" value="edge" />
              </el-select>
              <el-select v-model="headlessMode" :placeholder="t('uiAutomation.testCase.runModeLabel')" size="default" style="width: 120px; margin-right: 10px">
                <el-option :label="t('uiAutomation.testCase.headedMode')" :value="false" />
                <el-option :label="t('uiAutomation.testCase.headlessMode')" :value="true" />
              </el-select>
              <!-- 运行前选择可选的初始登录态，清空即使用干净上下文。 -->
              <el-select v-model="selectedStorageStateId" clearable :placeholder="t('uiAutomation.stepEditor.selectStorageState')" size="default" style="width: 160px; margin-right: 10px" :disabled="selectedEngine !== 'playwright'">
                <el-option v-for="state in storageStates" :key="state.id" :label="state.name" :value="state.id">
                  <template #default>
                    <span class="storage-state-option-name">{{ state.name }}</span>
                    <span class="storage-state-option-note">{{ state.note || '' }}</span>
                  </template>
                </el-option>
              </el-select>
              <el-button size="default" type="success" @click="runTestCase(selectedTestCase)" :loading="isRunning">
                <el-icon v-if="!isRunning"><CaretRight /></el-icon>
                {{ isRunning ? t('uiAutomation.testCase.running') : t('uiAutomation.testCase.runLabel') }}
              </el-button>
              <el-button v-if="remoteSessionId" @click="openRemoteDesktop(remoteSessionId)">{{ t('uiAutomation.remote.liveView') }}</el-button>
              <el-button size="default" type="primary" :disabled="treeMoveLoading" :loading="savingTestCase" @click="saveTestCase">
                <el-icon><Check /></el-icon>
                {{ t('uiAutomation.testCase.saveTestCase') }}
              </el-button>
              <el-button size="default" v-if="executionResult" @click="toggleView">
                <el-icon><component :is="showSteps ? 'View' : 'Edit'" /></el-icon>
                {{ showSteps ? t('uiAutomation.testCase.viewResult') : t('uiAutomation.testCase.editSteps') }}
              </el-button>
              <el-button
                size="default"
                v-if="executionResult && !showSteps"
                type="success"
                @click="runTestCase(selectedTestCase)"
                :loading="isRunning"
              >
                <el-icon v-if="!isRunning"><Refresh /></el-icon>
                {{ t('uiAutomation.testCase.rerun') }}
              </el-button>
            </div>
          </div>

          <!-- 测试步骤编辑 -->
          <div class="steps-container" v-show="showSteps">
            <div class="steps-header">
              <h4>{{ t('uiAutomation.testCase.testSteps') }}</h4>
              <el-button v-if="currentSteps.length" size="small" text @click="expandAllSteps">
                {{ allStepsExpanded ? t('uiAutomation.testCase.foldAll') : t('uiAutomation.testCase.expandAll') }}
              </el-button>
            </div>

            <div class="steps-scroll-container">
              <StructuredStepEditor
                :key="selectedTestCase.id"
                v-model="currentSteps"
                v-model:prerequisites="selectedTestCase.prerequisites"
                :elements="availableElements"
                :pages="pages"
                :storage-states="storageStates"
                :elements-loading="elementsLoading"
                :elements-ready="elementLibraryLoaded"
                :helper-actions="true"
                :show-toolbar="false"
                @helper="({ step, field }) => openDataFactorySelector(step, field)"
                @variable="({ step, field }) => openVariableHelper(step, field)"
                @open-element-selector="loadElementsForStep"
                @search-elements="searchElementsForStep"
                @change="onStepsReorder"
              />
            </div>
          </div>

          <!-- 执行结果 -->
          <div v-if="executionResult" class="execution-result" v-show="!showSteps">
            <div class="result-header">
              <h4>{{ t('uiAutomation.testCase.executionResult') }}</h4>
              <el-tag :type="executionResult.success ? 'success' : 'danger'">
                {{ executionResult.success ? t('uiAutomation.testCase.executionSuccess') : t('uiAutomation.testCase.executionFailed') }}
              </el-tag>
            </div>
            <div class="result-content">
              <el-tabs v-model="resultActiveTab">
                <el-tab-pane :label="t('uiAutomation.testCase.executionLogs')" name="logs">
                  <div class="logs-container">
                    <div v-if="parsedExecutionLogs.length > 0">
                      <div v-for="(step, index) in parsedExecutionLogs" :key="index" class="log-item">
                        <!-- 非结构化纯文本日志（环境检查失败、执行异常等）按原文展示 -->
                        <pre v-if="step.raw_text" class="log-text">{{ step.description }}</pre>
                        <template v-else>
                          <ExecutionStepHeader :step="step" />
                          <div v-if="step.error" class="log-error">
                            <el-icon><WarningFilled /></el-icon>
                            <pre class="error-message">{{ step.error }}</pre>
                          </div>
                        </template>
                      </div>
                    </div>
                    <el-empty v-else :description="t('uiAutomation.testCase.noLogs')" />
                  </div>
                </el-tab-pane>
                <el-tab-pane :label="t('uiAutomation.testCase.failedScreenshots')" name="screenshots" v-if="executionResult.screenshots && executionResult.screenshots.length > 0">
                  <div class="screenshots-container">
                    <div
                      v-for="(screenshot, index) in executionResult.screenshots"
                      :key="index"
                      class="screenshot-item"
                      @click="previewScreenshot(screenshot)"
                    >
                      <div class="screenshot-wrapper">
                        <img
                          :src="screenshot.url"
                          :alt="`${t('uiAutomation.testCase.screenshot')} ${index + 1}`"
                          :data-index="index"
                          @error="handleImageError"
                          @load="handleImageLoad"
                        />
                        <div class="screenshot-placeholder" v-if="!screenshot.loaded">
                          <el-icon><Picture /></el-icon>
                          <span>{{ t('uiAutomation.testCase.loadingImage') }}</span>
                        </div>
                        <div class="screenshot-error" v-if="screenshot.error">
                          <el-icon><Warning /></el-icon>
                          <span>{{ t('uiAutomation.testCase.imageLoadFailed') }}</span>
                        </div>
                        <div class="screenshot-overlay">
                          <el-icon class="zoom-icon"><ZoomIn /></el-icon>
                        </div>
                      </div>
                      <div class="screenshot-info">
                        <p class="screenshot-description">{{ screenshot.description || t('uiAutomation.testCase.screenshot') + ' ' + (index + 1) }}</p>
                        <p class="screenshot-meta" v-if="screenshot.step_number">{{ t('uiAutomation.testCase.step') }} {{ screenshot.step_number }}</p>
                        <p class="screenshot-time" v-if="screenshot.timestamp">{{ formatTime(screenshot.timestamp) }}</p>
                      </div>
                    </div>
                  </div>
                </el-tab-pane>
                <el-tab-pane :label="t('uiAutomation.testCase.errorInfo')" name="errors" v-if="executionResult.errors && executionResult.errors.length > 0">
                  <div class="errors-container">
                    <div
                      v-for="(error, index) in executionResult.errors"
                      :key="index"
                      class="error-item"
                    >
                      <div class="error-header">
                        <el-tag type="danger" class="error-message-tag">
                          <span class="error-message-content">
                            <el-icon class="error-message-icon"><WarningFilled /></el-icon>
                            <span class="error-message-text">{{ error.message || error }}</span>
                          </span>
                        </el-tag>
                        <span v-if="error.step_number" class="error-step">
                          {{ t('uiAutomation.testCase.step') }} {{ error.step_number }}
                        </span>
                      </div>

                      <div v-if="error.action_type || error.element || error.description" class="error-meta">
                        <div v-if="error.action_type" class="meta-item">
                          <span class="meta-label">{{ t('uiAutomation.testCase.operationType') }}</span>
                          <span class="meta-value">{{ error.action_type }}</span>
                        </div>
                        <div v-if="error.element" class="meta-item">
                          <span class="meta-label">{{ t('uiAutomation.testCase.targetElement') }}</span>
                          <span class="meta-value">{{ error.element }}</span>
                        </div>
                        <div v-if="error.description" class="meta-item">
                          <span class="meta-label">{{ t('uiAutomation.testCase.stepDesc') }}</span>
                          <span class="meta-value">{{ error.description }}</span>
                        </div>
                      </div>

                      <div v-if="error.details || error.stack" class="error-details">
                        <div class="details-header">{{ t('uiAutomation.testCase.detailErrorInfo') }}</div>
                        <pre class="details-content">{{ error.details || error.stack }}</pre>
                      </div>
                    </div>
                  </div>
                </el-tab-pane>
              </el-tabs>
            </div>
          </div>
        </div>

        <div v-else class="no-selection">
          <el-empty :description="t('uiAutomation.testCase.selectTestCase')" />
        </div>
          </div>
        </template>
      </ResizableSplitPane>
    </div>

    <el-dialog
      v-model="showVariablesDialog"
      :title="t('uiAutomation.variables.title')"
      width="min(1040px, calc(100vw - 40px))"
      top="6vh"
      :close-on-click-modal="false"
      :close-on-press-escape="!savingVariables"
      :show-close="!savingVariables"
      destroy-on-close
      class="project-variables-dialog"
    >
      <div class="variables-case-heading">
        <span>{{ t('uiAutomation.variables.currentProject') }}</span>
        <strong>{{ projects.find(project => String(project.id) === String(projectId))?.name }}</strong>
        <el-tag size="small" type="info">{{ variableDraft.length }}</el-tag>
      </div>
      <div class="variables-dialog-body">
        <VariableEditor v-model="variableDraft" />
      </div>
      <template #footer>
        <el-button :disabled="savingVariables" @click="showVariablesDialog = false">{{ t('uiAutomation.common.cancel') }}</el-button>
        <el-button type="primary" :loading="savingVariables" @click="saveVariables">{{ t('uiAutomation.variables.save') }}</el-button>
      </template>
    </el-dialog>

    <!-- 登录态管理支持上传文件、手工编辑和项目内资源操作。 -->
    <el-dialog
      v-model="showStorageStateDialog"
      :title="t('uiAutomation.storageState.title')"
      width="min(1040px, calc(100vw - 40px))"
      top="6vh"
      :close-on-click-modal="false"
      :close-on-press-escape="true"
      :show-close="true"
      destroy-on-close
      class="project-variables-dialog"
    >
      <div class="storage-state-toolbar">
        <el-button :icon="Plus" @click="openStorageStateEditor()">{{ t('common.add') }}</el-button>
        <el-upload :show-file-list="false" accept=".json,application/json" :http-request="uploadStorageState">
          <el-button type="primary" :icon="Upload" :disabled="!projectId">{{ t('common.upload') }}</el-button>
        </el-upload>
      </div>
      <div class="variables-dialog-body storage-state-dialog-body">
        <el-table :data="storageStates" size="small" v-loading="loadingStorageStates">
          <el-table-column prop="name" :label="t('uiAutomation.common.name')" width="160" show-overflow-tooltip />
          <el-table-column prop="note" :label="t('uiAutomation.storageState.note')" min-width="180" show-overflow-tooltip />
          <el-table-column prop="source_url" :label="t('uiAutomation.storageState.sourcePage')" min-width="150" show-overflow-tooltip />
          <el-table-column :label="t('uiAutomation.storageState.size')" width="100"><template #default="scope">{{ formatStorageSize(scope.row.file_size) }}</template></el-table-column>
          <el-table-column :label="t('uiAutomation.common.createTime')" width="150"><template #default="scope">{{ formatStorageStateTime(scope.row.created_at) }}</template></el-table-column>
          <el-table-column :label="t('uiAutomation.common.operation')" width="200"><template #default="scope">
            <el-button link @click="downloadStorageStateFile(scope.row)">{{ t('common.download') }}</el-button>
            <el-button link @click="openStorageStateEditor(scope.row)">{{ t('uiAutomation.common.edit') }}</el-button>
            <el-button link type="danger" @click="removeStorageState(scope.row)">{{ t('uiAutomation.common.delete') }}</el-button>
          </template></el-table-column>
        </el-table>
      </div>
    </el-dialog>
    <el-dialog v-model="showStorageStateEditor" :title="t(editingStorageState ? 'uiAutomation.storageState.edit' : 'uiAutomation.storageState.create')" width="720px">
      <el-form label-width="100px">
        <el-form-item :label="t('uiAutomation.common.name')"><el-input v-model="storageStateDraft.name" /></el-form-item>
        <el-form-item :label="t('uiAutomation.storageState.note')"><el-input v-model="storageStateDraft.note" /></el-form-item>
        <el-form-item :label="t('uiAutomation.storageState.sourcePage')"><el-input v-model="storageStateDraft.source_url" /></el-form-item>
        <el-form-item label="JSON"><el-input v-model="storageStateDraft.content" type="textarea" :rows="16" /></el-form-item>
      </el-form>
      <template #footer><el-button @click="showStorageStateEditor = false">{{ t('uiAutomation.common.cancel') }}</el-button><el-button type="primary" @click="saveStorageStateEditor">{{ t('uiAutomation.common.save') }}</el-button></template>
    </el-dialog>

    <!-- 复用正式测试用例的公共选择弹窗，保持项目树、筛选和已选回显一致。 -->
    <TestCaseSelectorDialog
      v-model="showFunctionalCaseSelector"
      :projects="functionalCaseSelectorProjects"
      :selected-ids="linkedFunctionalCaseIds"
      :selected-cases="linkedTestCases"
      :title="t('uiAutomation.testCase.linkCases')"
      @confirm="onFunctionalCasesSelected"
    />

    <!-- 新建/编辑测试用例对话框 -->
    <el-dialog
      v-model="showCreateDialog"
      :title="editingTestCase ? t('uiAutomation.testCase.editTestCase') : t('uiAutomation.testCase.createTestCase')"
      :close-on-click-modal="false"
      width="500px"
    >
      <el-form :model="testCaseForm" label-width="100px">
        <el-form-item :label="t('uiAutomation.testCase.caseName')" required>
          <el-input v-model="testCaseForm.name" :placeholder="t('uiAutomation.testCase.caseNamePlaceholder')" />
        </el-form-item>
        <el-form-item :label="t('uiAutomation.testCase.caseDescription')">
          <el-input
            v-model="testCaseForm.description"
            type="textarea"
            :rows="3"
            :placeholder="t('uiAutomation.testCase.caseDescPlaceholder')"
          />
        </el-form-item>
        <el-form-item :label="t('uiAutomation.testCase.priority')">
          <el-select v-model="testCaseForm.priority" style="width: 100%">
            <el-option :label="t('uiAutomation.testCase.priorityHigh')" value="high" />
            <el-option :label="t('uiAutomation.testCase.priorityMedium')" value="medium" />
            <el-option :label="t('uiAutomation.testCase.priorityLow')" value="low" />
          </el-select>
        </el-form-item>
        <el-form-item :label="t('uiAutomation.testCase.folder.label')">
          <el-select v-model="testCaseForm.folder" filterable allow-create clearable style="width: 100%" :placeholder="t('uiAutomation.testCase.folder.selectOrInputPath')">
          <el-option v-for="folder in folderOptions" :key="folder.id" :label="folder.label" :value="folder.id" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <span class="dialog-footer">
          <el-button @click="showCreateDialog = false">{{ t('uiAutomation.common.cancel') }}</el-button>
          <el-button type="primary" @click="saveTestCaseForm">{{ t('uiAutomation.common.confirm') }}</el-button>
        </span>
      </template>
    </el-dialog>

    <el-dialog v-model="showMoveTestCaseDialog" :title="t('uiAutomation.testCase.folder.moveTitle')" width="420px">
      <el-form label-width="90px">
        <el-form-item :label="t('uiAutomation.testCase.folder.target')">
          <el-select v-model="moveTargetFolder" clearable style="width: 100%" :placeholder="t('uiAutomation.testCase.folder.selectTarget')">
            <el-option v-for="folder in moveFolderOptions" :key="folder.id" :label="folder.label" :value="folder.id" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="showMoveTestCaseDialog = false">{{ t('uiAutomation.common.cancel') }}</el-button>
        <el-button type="primary" :loading="movingTestCase" @click="moveTestCaseToFolder">{{ t('uiAutomation.testCase.folder.move') }}</el-button>
      </template>
    </el-dialog>

    <!-- 截图预览对话框 -->
    <ScreenshotPreviewDialog
      v-model="showScreenshotPreview"
      :screenshot="currentScreenshot"
      :fallback-title="t('uiAutomation.testCase.screenshot')"
    />

    <!-- 变量助手对话框 -->
    <el-dialog
      :close-on-press-escape="false"
      :modal="true"
      :destroy-on-close="false"
      v-model="showVariableHelper"
      :title="t('uiAutomation.testCase.variableHelper')"
      :close-on-click-modal="false"
      width="900px"
    >
      <el-tabs v-loading="loading" tab-position="left" style="height: 450px">
        <el-tab-pane
          v-for="(category, index) in variableCategoriesComputed"
          :key="index"
          :label="category.label"
        >
          <div style="height: 450px; overflow-y: auto; padding: 10px;">
            <el-table :data="category.variables" style="width: 100%" @row-click="insertVariable" highlight-current-row>
              <el-table-column prop="name" :label="t('uiAutomation.testCase.functionName')" width="150" show-overflow-tooltip>
                <template #default="{ row }">
                  <el-tag size="small">{{ row.name }}</el-tag>
                </template>
              </el-table-column>
              <el-table-column prop="desc" :label="t('uiAutomation.testCase.description')" min-width="150" />
              <el-table-column prop="syntax" :label="t('uiAutomation.testCase.syntax')" min-width="200" show-overflow-tooltip />
              <el-table-column prop="example" :label="t('uiAutomation.testCase.example')" min-width="200" show-overflow-tooltip />
              <el-table-column :label="t('uiAutomation.testCase.operation')" width="80" fixed="right">
                <template #default="{ row }">
                  <el-button link type="primary" size="small">{{ t('uiAutomation.testCase.insert') }}</el-button>
                </template>
              </el-table-column>
            </el-table>
          </div>
        </el-tab-pane>
      </el-tabs>
    </el-dialog>
    
    <PrerequisiteDialog
      v-if="selectedTestCase"
      :key="selectedTestCase.id"
      ref="prerequisiteDialogRef"
      :model-value="selectedTestCase.prerequisites"
      @update:model-value="applyPrerequisites"
      :case-id="selectedTestCase.id"
      :project="projectId"
      :dependents="selectedTestCase.dependents"
    />

    <!-- 与接口场景复用关联详情抽屉，详情数据仍随 UI 用例接口返回。 -->
    <LinkedTestCaseDrawer
      v-model="showLinkedTestCases"
      :test-cases="linkedTestCases"
      @link="openFunctionalCaseSelector"
      @unlink="unlinkActiveFunctionalCase"
      @saved="onLinkedTestCaseEdited"
    />

    <DataFactorySelector
      v-model="showDataFactorySelector"
      @select="handleDataFactorySelect"
    />
  </div>
</template>

<script setup>
import ResizableSplitPane from '@/components/ResizableSplitPane.vue'
import PrerequisiteDialog from './PrerequisiteDialog.vue'
import LinkedTestCaseDrawer from '@/components/testcases/LinkedTestCaseDrawer.vue'
import TestCaseSelectorDialog from '@/components/testcases/TestCaseSelectorDialog.vue'
import StructuredStepEditor from '@/components/ui-automation/StructuredStepEditor.vue'
import VariableEditor from '@/components/ui-automation/VariableEditor.vue'
import ExecutionStepHeader from '@/components/ui-automation/ExecutionStepHeader.vue'
import ScreenshotPreviewDialog from '@/components/ui-automation/ScreenshotPreviewDialog.vue'
import { serializeUiCaseSteps, loadUiVariables, formatUiVariables, closeReservedUiRemoteWindow, loadUiRemoteCapabilities, openUiRemoteSession, reserveUiRemoteWindow, buildElementPageOptions, getElementLibraryNodes, filterTestCaseTree, getTestCaseTreeNodes } from '@/utils/ui-automation'
import { ref, reactive, computed, onMounted, onBeforeUnmount, watch, nextTick } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  Search, Plus, Edit, Delete, Check, CaretRight, Picture, Warning, View, ZoomIn, Refresh, WarningFilled, MagicStick, Setting, Upload, Folder, FolderAdd, Document, CopyDocument, Expand, Fold, Link, ArrowDown, Filter
} from '@element-plus/icons-vue'
import DataFactorySelector from '@/components/DataFactorySelector.vue'
import { useI18n } from 'vue-i18n'
import { useRoute, useRouter } from 'vue-router'
import api from '@/utils/api'
import UserSelect from '@/components/UserSelect.vue'
import { createTestCaseAutomationLink, deleteTestCaseAutomationLink } from '@/api/testcases'

const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const leftPanelWidth = ref(350)

import {
  getUiProjectOptions,
  invalidateUiProjectOptions,
  getUiProjectDetail,
  updateUiProject,
  getElements,
  createTestCase,
  updateTestCase,
  deleteTestCase as deleteTestCaseApi,
  getTestCaseTree,
  moveTestCaseTreeNode,
  createTestCaseFolder,
  updateTestCaseFolder,
  deleteTestCaseFolder,
  getTestCaseDetail,
  runTestCase as runTestCaseApi,
  copyTestCase as copyTestCaseApi,
  getLocatorStrategies,
  getElementTree,
  getProjectElementLocators,
  getStorageStates, createStorageState, createStorageStateFromContent, updateStorageState, deleteStorageState, downloadStorageState, updateStorageStateContent, linkFunctionalTestCase
} from '@/api/ui_automation'
import { getVariableFunctions } from '@/api/data-factory'

import { getPreferredProjectId, getRememberedModuleProjectId, useRememberedProject } from '@/utils/projectSelection'
import SortableResourceTree from '@/components/SortableResourceTree.vue'
import { applyCaseTreeMove } from '@/utils/uiCaseTree.mjs'

// 响应式数据
const projects = ref([])
const projectId = ref('')
useRememberedProject(projectId, projects, 'ui-automation')
let initialTreeController = null
let projectVariablesRequestId = 0
// 以服务端树为唯一列表数据源，平铺视图仅用于目录选项和按 id 查找。
const testCaseTreeData = ref([])
const testCases = computed(() => getTestCaseTreeNodes(testCaseTreeData.value, 'testCase'))
const testCaseFolders = computed(() => getTestCaseTreeNodes(testCaseTreeData.value, 'folder'))
const testCaseTreeLoading = ref(true)
let testCaseTreeRequestId = 0
const treeMoveLoading = ref(false)
const savingTestCase = ref(false)
let treeProjectGeneration = 0
const expandedFolderKeys = ref(new Set())
const selectedTestCase = ref(null)
const prerequisiteDialogRef = ref(null)
const testCaseDetailLoading = ref(false)
const priorityOptions = [
  { value: 'high' },
  { value: 'medium' },
  { value: 'low' }
]
const getPriorityTag = priority => ({ high: 'danger', medium: 'warning', low: 'info' }[priority] || 'info')
const getPriorityText = priority => t(`uiAutomation.priority.${priority || 'medium'}`)
const updatePriority = priority => {
  if (selectedTestCase.value) selectedTestCase.value.priority = priority
}
// 用例切换或项目切换后忽略过期详情，避免错误回显和覆盖当前编辑内容。
let testCaseDetailRequestId = 0
const showLinkedTestCases = ref(false)
const linkedTestCases = computed(() => selectedTestCase.value?.linked_test_cases || [])

const openLinkedTestCases = () => {
  if (!linkedTestCases.value.length) return
  showLinkedTestCases.value = true
}

// 仅合并功能用例详情，保留关联 ID 和当前 UI 用例尚未保存的编辑内容。
const onLinkedTestCaseEdited = detail => {
  if (!detail?.id || !selectedTestCase.value) return
  selectedTestCase.value.linked_test_cases = linkedTestCases.value.map(testCase =>
    String(testCase.id) === String(detail.id) ? { ...testCase, ...detail } : testCase
  )
}

const unlinkActiveFunctionalCase = async testCase => {
  const linkId = testCase?.automation_link_id
  if (!selectedTestCase.value || !linkId) return
  try {
    await deleteTestCaseAutomationLink(testCase.id, linkId)
    const { data } = await getTestCaseDetail(selectedTestCase.value.id)
    // 刷新关联信息时保留尚未提交的前置顺序及编辑内容。
    if (selectedTestCase.value?.id === data.id) selectedTestCase.value.linked_test_cases = data.linked_test_cases
    ElMessage.success(t('uiAutomation.testCase.unlinkCaseSuccess'))
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || t('uiAutomation.testCase.unlinkCaseFailed'))
  }
}

// 切换 UI 用例后关闭抽屉，避免展示上一个用例的数据。
watch(() => selectedTestCase.value?.id, () => {
  showLinkedTestCases.value = false
})
const currentSteps = ref([])
const currentVariables = ref([])
const projectVariablesLoading = ref(false)
const storageStates = ref([])
// 登录态总数取自分页响应的 count，列表只取前 200 条也能显示真实数量。
const storageStateTotal = ref(0)
const selectedStorageStateId = ref(null)
const loadingStorageStates = ref(false)
const showStorageStateDialog = ref(false)
const showStorageStateEditor = ref(false)
const editingStorageState = ref(null)
const storageStateDraft = reactive({ name: '', note: '', source_url: '', content: '' })
const showVariablesDialog = ref(false)
const variableDraft = ref([])
const savingVariables = ref(false)
const availableElements = ref([])
const elementLibraryLoading = ref(false)
const elementLibraryLoaded = ref(false)
let elementLibraryRequestId = 0
const elementSearchCache = new Set()
const elementSearchInFlight = reactive(new Set())
const elementsLoading = computed(() => elementLibraryLoading.value || elementSearchInFlight.size > 0)
const elementSearchTimers = new Map()
const pages = ref([])
const searchKeyword = ref('')
const showCaseFilters = ref(false)
const caseFilters = reactive({ created_by: '', priority: '' })
const projectMembers = ref([])
const creatorEditing = ref(false)
const creatorSelectRef = ref(null)
const showFunctionalCaseSelector = ref(false)
const functionalCaseSelectorProjects = computed(() => {
  const workspaceId = selectedTestCase.value?.workspace_project_id
  return workspaceId ? [{ id: workspaceId, name: selectedTestCase.value?.project_name || '' }] : []
})
const linkedFunctionalCaseIds = computed(() => linkedTestCases.value.map(testCase => testCase.id))
const showFolderContextMenu = ref(false)
const folderContextMenuX = ref(0)
const folderContextMenuY = ref(0)
const folderContextMenuRef = ref(null)
const contextTreeNode = ref(null)
const showMoveTestCaseDialog = ref(false)
const moveTargetFolder = ref('')
const movingTestCase = ref(false)
const showCreateDialog = ref(false)
const editingTestCase = ref(null)
const executionResult = ref(null)
const resultActiveTab = ref('logs')
// 从当前步骤推导按钮状态，切换用例、保存回填和单步折叠时均自动更新。
// 空步骤列表按未展开处理，避免 every() 对空数组返回 true。
const allStepsExpanded = computed(() => currentSteps.value.length > 0 && currentSteps.value.every(step => step.expanded))
const showSteps = ref(true)
const showScreenshotPreview = ref(false)
const currentScreenshot = ref(null)
const isRunning = ref(false)
const remoteSessionId = ref(null)
const openRemoteDesktop = (id, target = null) => openUiRemoteSession(router, id, target)
const selectedEngine = ref('playwright')  // 默认使用Playwright
const selectedBrowser = ref('chrome')  // 默认使用Chrome
const headlessMode = ref(true)  // 默认使用无头模式
const showVariableHelper = ref(false)
const currentEditingStep = ref(null)
const currentEditingField = ref('')
const showDataFactorySelector = ref(false)
const currentStepForDataFactory = ref(null)
const currentFieldForDataFactory = ref('')
const variableCategories = ref([])
const loading = ref(false)


// 表单数据
const testCaseForm = reactive({
  name: '',
  description: '',
  priority: 'medium',
  folder: null
})

// 计算属性
const folderOptions = computed(() => {
  const byId = new Map(testCaseFolders.value.map(folder => [String(folder.id), folder]))
  const getLabel = (folder, seen = new Set()) => {
    if (!folder || seen.has(String(folder.id))) return folder?.name || ''
    const nextSeen = new Set(seen).add(String(folder.id))
    const parent = byId.get(String(folder.parent))
    return parent ? `${getLabel(parent, nextSeen)} / ${folder.name}` : folder.name
  }
  return testCaseFolders.value
    .map(folder => ({ id: folder.id, label: getLabel(folder) }))
    .sort((a, b) => a.label.localeCompare(b.label, 'zh', { numeric: true }))
})

const moveFolderOptions = computed(() => folderOptions.value.filter(
  folder => String(folder.id) !== String(contextTreeNode.value?.folder)
))

// 目录层级由接口直接提供；本地检索同步应用名称、维护人和优先级条件，保留目录层级。
const hasCaseTreeFilters = computed(() => Boolean(searchKeyword.value.trim() || caseFilters.created_by || caseFilters.priority))
const canDragCaseTree = computed(() => Boolean(projectId.value) && !hasCaseTreeFilters.value && !testCaseTreeLoading.value && !treeMoveLoading.value && !savingTestCase.value && !testCaseDetailLoading.value)
const testCaseTree = computed(() => filterTestCaseTree(
  testCaseTreeData.value,
  searchKeyword.value,
  hasCaseTreeFilters.value ? node => {
    const creatorMatches = !caseFilters.created_by || String(node.created_by) === String(caseFilters.created_by)
    const priorityMatches = !caseFilters.priority || node.priority === caseFilters.priority
    return creatorMatches && priorityMatches
  } : null
))

// 搜索/筛选命中深层用例时自动展开其所在目录，确保结果可见；清空条件后保留用户原有展开状态。
watch(testCaseTree, tree => {
  if (!hasCaseTreeFilters.value) return
  const folderKeys = []
  const collect = nodes => nodes.forEach(node => {
    if (node.type !== 'folder') return
    folderKeys.push(node.key)
    collect(node.children || [])
  })
  collect(tree)
  if (folderKeys.length) {
    expandedFolderKeys.value = new Set([...expandedFolderKeys.value, ...folderKeys])
  }
})

const persistCaseTreeMove = async (source, target, position) => {
  const project = projectId.value
  const generation = treeProjectGeneration
  const isCurrentProject = () => generation === treeProjectGeneration && project === projectId.value
  treeMoveLoading.value = true
  try {
    const { data } = await moveTestCaseTreeNode({
      project,
      source,
      target,
      position
    })
    if (!isCurrentProject()) return
    // 先应用确认结果，后续刷新失败也保留已保存的位置；绝不合并完整详情覆盖编辑内容。
    testCaseTreeData.value = applyCaseTreeMove(testCaseTreeData.value, data)
    if (data.key === `case:${selectedTestCase.value?.id}`) selectedTestCase.value.folder = data.parent
    if (data.parent !== null) expandedFolderKeys.value = new Set([...expandedFolderKeys.value, `folder:${data.parent}`])
    await loadTestCaseTree(project)
    if (isCurrentProject()) ElMessage.success(t('uiAutomation.testCase.treeDrag.saved'))
  } catch (error) {
    if (!isCurrentProject()) return
    ElMessage.error(error.response?.data?.detail || t('uiAutomation.testCase.treeDrag.failed'))
    // 网络中断时请求可能已保存，重新读取服务端；刷新失败仍能从未被拖拽修改的原树恢复。
    await loadTestCaseTree(project)
  } finally {
    if (isCurrentProject()) treeMoveLoading.value = false
  }
}

// 目录树的展开状态统一由 expandedFolderKeys 维护，默认全部折叠。
const folderNodeKeys = computed(() => testCaseFolders.value.map(folder => `folder:${folder.id}`))

watch(testCaseFolders, folders => {
  const folderKeys = new Set(folders.map(folder => `folder:${folder.id}`))
  // 只清理已被删除目录的残留 key，不做任何自动展开：默认状态始终是全部折叠。
  const nextExpandedKeys = new Set([...expandedFolderKeys.value].filter(key => folderKeys.has(key)))
  if (nextExpandedKeys.size !== expandedFolderKeys.value.size) {
    expandedFolderKeys.value = nextExpandedKeys
  }
})

// 新建目录后只展开它的父目录，让新目录直接可见（不影响其他目录的折叠状态）。
const revealFolderParent = folder => {
  if (!folder?.parent) return
  const parentKey = `folder:${folder.parent}`
  if (!testCaseFolders.value.some(item => `folder:${item.id}` === parentKey)) return
  expandedFolderKeys.value = new Set([...expandedFolderKeys.value, parentKey])
}

// 路由定位时展开用例所属目录及所有祖先目录，确保嵌套目录中的用例在树中可见。
const revealTestCaseFolders = testCase => {
  if (!testCase?.folder) return
  const foldersById = new Map(testCaseFolders.value.map(folder => [String(folder.id), folder]))
  const keysToExpand = []
  const visited = new Set()
  let folderId = testCase.folder
  while (folderId != null && !visited.has(String(folderId))) {
    const folder = foldersById.get(String(folderId))
    if (!folder) break
    visited.add(String(folderId))
    keysToExpand.push(`folder:${folder.id}`)
    folderId = folder.parent
  }
  if (keysToExpand.length) {
    expandedFolderKeys.value = new Set([...expandedFolderKeys.value, ...keysToExpand])
  }
}

const allFoldersExpanded = computed(() => (
  testCaseFolders.value.length > 0 &&
  testCaseFolders.value.every(folder => expandedFolderKeys.value.has(`folder:${folder.id}`))
))

const expandAllFolders = () => {
  expandedFolderKeys.value = new Set(folderNodeKeys.value)
}

const collapseAllFolders = () => {
  expandedFolderKeys.value = new Set()
}

const onFolderNodeExpand = data => {
  if (data.type !== 'folder') return
  expandedFolderKeys.value = new Set([...expandedFolderKeys.value, data.key])
}

const onFolderNodeCollapse = data => {
  if (data.type !== 'folder') return
  const keys = new Set(expandedFolderKeys.value)
  keys.delete(data.key)
  expandedFolderKeys.value = keys
}

const toggleAllFolders = () => {
  if (allFoldersExpanded.value) collapseAllFolders()
  else expandAllFolders()
}

// 解析执行日志：后端正常返回步骤数组 JSON 字符串；环境检查失败、执行异常等场景
// 会写入纯文本日志，此时按单条原文日志展示，避免“有日志却显示暂无执行日志”。
const parsedExecutionLogs = computed(() => {
  const logs = executionResult.value?.logs
  if (!logs) return []
  if (Array.isArray(logs)) return logs
  if (typeof logs === 'object') return [logs]
  const text = String(logs).trim()
  if (!text) return []
  let parsed = null
  try {
    parsed = JSON.parse(text)
  } catch (e) {
    parsed = null // 非 JSON 文本，走下面的纯文本分支
  }
  if (Array.isArray(parsed)) return parsed
  if (parsed && typeof parsed === 'object') return [parsed]
  return [{ raw_text: true, success: executionResult.value?.success !== false, description: text }]
})

// 方法定义
const loadProjects = async () => {
  try {
    projects.value = await getUiProjectOptions()
    return true
  } catch (error) {
    ElMessage.error('获取项目列表失败')
    console.error('获取项目列表失败:', error)
    return false
  }
}

const requestTestCaseTree = (project, signal) => getTestCaseTree({ project, include_sort_order: 1 }, { signal })

// 一个请求读取完整目录及用例树，项目切换或后续刷新会淘汰较早的响应。
const loadTestCaseTree = async (project = projectId.value, prefetchedTree = null) => {
  const requestId = ++testCaseTreeRequestId
  testCaseTreeLoading.value = Boolean(project)
  if (!project) {
    testCaseTreeData.value = []
    return
  }
  try {
    // 始终缓存完整树，筛选仅在本地进行，清除筛选后不会拿残缺数据参与排序。
    const { data } = (prefetchedTree && await prefetchedTree) || await requestTestCaseTree(project)
    if (requestId !== testCaseTreeRequestId || String(projectId.value) !== String(project)) return
    testCaseTreeData.value = data
    const current = getTestCaseTreeNodes(data, 'testCase').find(node => node.id === selectedTestCase.value?.id)
    if (current) selectedTestCase.value.folder = current.folder
  } catch (error) {
    if (requestId !== testCaseTreeRequestId || String(projectId.value) !== String(project)) return
    console.error('获取测试用例树失败:', error)
    ElMessage.error(t('uiAutomation.suite.messages.loadCasesFailed'))
  } finally {
    if (requestId === testCaseTreeRequestId) testCaseTreeLoading.value = false
  }
}

const resetCaseFilters = () => {
  caseFilters.created_by = ''
  caseFilters.priority = ''
}

// 清空搜索词后仅重置本地筛选条件，避免重复请求用例树。
const clearCaseSearch = () => {
  searchKeyword.value = ''
}

const onCreatorChange = creatorId => {
  const creator = projectMembers.value.find(item => String(item.id) === String(creatorId))
  if (creator && selectedTestCase.value) selectedTestCase.value.created_by_name = creator.username
}

// 悬停进入编辑态后主动聚焦，否则 el-select 没有焦点，未改变选项时不会触发 blur。
const enterCreatorEditing = () => {
  creatorEditing.value = true
  nextTick(() => creatorSelectRef.value?.focus?.())
}

const exitCreatorEditing = () => {
  creatorEditing.value = false
}

// 点击下拉框外部时，Element Plus 会关闭下拉层但不一定触发组件 blur。
const onCreatorDropdownVisibleChange = visible => {
  if (!visible) nextTick(exitCreatorEditing)
}

const openFunctionalCaseSelector = () => {
  if (!selectedTestCase.value) return
  showFunctionalCaseSelector.value = true
}

const onFunctionalCasesSelected = async selectedIds => {
  const functionalCaseIds = [...new Set((selectedIds || []).filter(Boolean))]
  const caseId = selectedTestCase.value?.id
  if (!caseId || !functionalCaseIds.length) return
  try {
    // 公共选择弹窗支持多选，逐条创建关联，避免只提交首个用例。
    for (const functionalCaseId of functionalCaseIds) {
      await linkFunctionalTestCase(caseId, { test_case_id: functionalCaseId })
    }
    const { data } = await getTestCaseDetail(caseId)
    // 关联功能用例后仅刷新关联列表，不覆盖尚未保存的前置编排。
    if (selectedTestCase.value?.id === caseId) selectedTestCase.value.linked_test_cases = data.linked_test_cases
    ElMessage.success(t('uiAutomation.testCase.functionalCaseLinked'))
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || t('uiAutomation.testCase.functionalCaseLinkFailed'))
  }
}

const onFolderNodeContextMenu = async (event, data) => {
  event.preventDefault()
  if (treeMoveLoading.value) return
  contextTreeNode.value = data
  showFolderContextMenu.value = true
  folderContextMenuX.value = event.clientX
  folderContextMenuY.value = event.clientY
  await nextTick()
  const menu = folderContextMenuRef.value
  if (!menu) return
  const { width, height } = menu.getBoundingClientRect()
  const margin = 8
  folderContextMenuX.value = Math.max(margin, Math.min(event.clientX, window.innerWidth - width - margin))
  folderContextMenuY.value = Math.max(margin, Math.min(event.clientY, window.innerHeight - height - margin))
}

const createFolder = async (parentFolder = null) => {
  if (!projectId.value) return
  showFolderContextMenu.value = false
  try {
    const { value: name } = await ElMessageBox.prompt(
      t('uiAutomation.testCase.folder.inputName'),
      t('uiAutomation.testCase.folder.create'),
      {
        inputPattern: /^[^/\\]+$/,
        inputErrorMessage: t('uiAutomation.testCase.folder.invalidName'),
        confirmButtonText: t('uiAutomation.common.confirm'),
        cancelButtonText: t('uiAutomation.common.cancel')
      }
    )
    const response = await createTestCaseFolder({ project: projectId.value, name: name.trim(), parent: parentFolder?.id || null })
    await loadTestCaseTree()
    revealFolderParent(response.data)
    ElMessage.success(t('uiAutomation.testCase.folder.created'))
  } catch (error) {
    if (error !== 'cancel') ElMessage.error(error.response?.data?.name?.[0] || t('uiAutomation.testCase.folder.createFailed'))
  }
}

const renameFolder = async folder => {
  if (!folder?.id) return
  showFolderContextMenu.value = false
  try {
    const { value: name } = await ElMessageBox.prompt(
      t('uiAutomation.testCase.folder.inputNewName'),
      t('uiAutomation.testCase.folder.rename'),
      {
        inputValue: folder.name,
        inputPattern: /^[^/\\]+$/,
        inputErrorMessage: t('uiAutomation.testCase.folder.invalidName'),
        confirmButtonText: t('uiAutomation.common.save'),
        cancelButtonText: t('uiAutomation.common.cancel')
      }
    )
    await updateTestCaseFolder(folder.id, { name: name.trim() })
    await loadTestCaseTree()
    ElMessage.success(t('uiAutomation.testCase.folder.renamed'))
  } catch (error) {
    if (error !== 'cancel') ElMessage.error(error.response?.data?.name?.[0] || t('uiAutomation.testCase.folder.renameFailed'))
  }
}

const deleteFolder = async folder => {
  if (!folder?.id) return
  showFolderContextMenu.value = false
  try {
    await ElMessageBox.confirm(
      t('uiAutomation.testCase.folder.confirmDelete', { name: folder.name }),
      t('uiAutomation.common.confirmDelete'),
      {
        confirmButtonText: t('uiAutomation.common.delete'),
        cancelButtonText: t('uiAutomation.common.cancel'),
        type: 'warning'
      }
    )
    await deleteTestCaseFolder(folder.id)
    const folderIds = new Set([
      String(folder.id),
      ...getTestCaseTreeNodes(folder.children || [], 'folder').map(node => String(node.id))
    ])
    await loadTestCaseTree()
    if (selectedTestCase.value && folderIds.has(String(selectedTestCase.value.folder))) {
      selectedTestCase.value = { ...selectedTestCase.value, folder: null }
    }
    ElMessage.success(t('uiAutomation.testCase.folder.deleted'))
  } catch (error) {
    if (error !== 'cancel') ElMessage.error(t('uiAutomation.testCase.folder.deleteFailed'))
  }
}

const openMoveTestCaseDialog = testCase => {
  showFolderContextMenu.value = false
  contextTreeNode.value = testCase
  moveTargetFolder.value = testCase.folder || null
  showMoveTestCaseDialog.value = true
}

const moveTestCaseToFolder = async () => {
  const testCase = contextTreeNode.value
  if (!testCase) return
  movingTestCase.value = true
  const generation = treeProjectGeneration
  try {
    const response = await updateTestCase(testCase.id, { folder: moveTargetFolder.value || null, project: projectId.value })
    if (generation !== treeProjectGeneration) return
    const updatedTestCase = response.data
    await loadTestCaseTree()
    ElMessage.success(t('uiAutomation.testCase.folder.moved'))
    showMoveTestCaseDialog.value = false
    if (selectedTestCase.value?.id === testCase.id) {
      // 移动只同步目录，保留右侧尚未保存的名称、步骤及其他字段。
      selectedTestCase.value.folder = updatedTestCase.folder
    }
  } catch (error) {
    ElMessage.error(error.response?.data?.folder?.[0] || t('uiAutomation.testCase.folder.moveFailed'))
  } finally {
    movingTestCase.value = false
  }
}

const resetElementLibrary = project => {
  availableElements.value = []
  pages.value = []
  elementLibraryLoading.value = Boolean(project)
  elementLibraryLoaded.value = false
  elementSearchCache.clear()
  elementSearchInFlight.clear()
  elementSearchTimers.forEach(timer => clearTimeout(timer))
  elementSearchTimers.clear()
  return ++elementLibraryRequestId
}

const loadElements = async (project, requestId) => {
  const isCurrent = () => requestId === elementLibraryRequestId && String(projectId.value) === project
  // 页面选项可先回显，元素候选只有在拿到对应的定位器后才进入选择器。
  const treeRequest = getElementTree({ project }).then(({ data }) => {
    if (isCurrent()) pages.value = buildElementPageOptions(data)
    return getElementLibraryNodes(data, 'element')
  })
  try {
    const [elements, { data }] = await Promise.all([treeRequest, getProjectElementLocators(project)])
    if (!isCurrent()) return
    const locatorsById = new Map(data.map(locator => [locator.id, locator]))
    const completeElements = []
    for (const element of elements) {
      const locator = locatorsById.get(element.id)
      if (locator) completeElements.push({ ...element, ...locator })
    }
    mergeAvailableElements(completeElements)
    // 两次请求之间新增的元素可能缺少定位器，保留分页搜索作为回退。
    elementLibraryLoaded.value = completeElements.length === elements.length
  } catch (error) {
    if (isCurrent()) console.error('获取元素库失败:', error)
  } finally {
    if (isCurrent()) elementLibraryLoading.value = false
  }
}

const mergeAvailableElements = (elements = []) => {
  const byId = new Map(availableElements.value.map(element => [String(element.id), element]))
  elements.forEach(element => byId.set(String(element.id), element))
  availableElements.value = [...byId.values()]
}

const elementSearchKey = (step, keyword = '') => `${step.element_group_id ?? ''}\u0000${step.element_page || ''}\u0000${String(keyword).trim().toLowerCase()}`

const fetchElementsForStep = async (step, keyword = '') => {
  if (!projectId.value) return
  // 批量请求进行中或已有完整候选时，打开选择器不再发起请求。
  if (elementLibraryLoading.value || elementLibraryLoaded.value) return
  const project = projectId.value
  const requestId = elementLibraryRequestId
  const normalizedKeyword = String(keyword || '').trim()
  const cacheKey = elementSearchKey(step, normalizedKeyword)
  if (elementSearchCache.has(cacheKey) || elementSearchInFlight.has(cacheKey)) return

  elementSearchInFlight.add(cacheKey)
  try {
    const response = await getElements({
      project,
      group: step.element_group_id ?? undefined,
      page_name: step.element_group_id ? undefined : step.element_page || undefined,
      search: normalizedKeyword || undefined,
      page_size: 50
    })
    // 项目变化后，旧的兜底搜索不能覆盖当前元素库。
    if (requestId !== elementLibraryRequestId || project !== projectId.value || elementLibraryLoaded.value) return
    mergeAvailableElements(response.data.results || response.data)
    elementSearchCache.add(cacheKey)
  } catch (error) {
    if (requestId !== elementLibraryRequestId) return
    console.error('按需获取元素失败:', error)
  } finally {
    if (requestId === elementLibraryRequestId) elementSearchInFlight.delete(cacheKey)
  }
}

const getStepElementId = step => {
  const value = step?.element ?? step?.element_id
  return value && typeof value === 'object' ? value.id : value
}

const loadElementsForStep = step => fetchElementsForStep(step)

const searchElementsForStep = ({ step, keyword }) => {
  const timerKey = String(step.id ?? step._clientKey)
  const oldTimer = elementSearchTimers.get(timerKey)
  if (oldTimer) clearTimeout(oldTimer)
  const timer = setTimeout(() => {
    elementSearchTimers.delete(timerKey)
    fetchElementsForStep(step, keyword)
  }, 180)
  elementSearchTimers.set(timerKey, timer)
}

const onProjectChange = async (prefetchedTree = null) => {
  treeProjectGeneration += 1
  treeMoveLoading.value = false
  testCaseDetailRequestId += 1
  testCaseDetailLoading.value = false
  selectedTestCase.value = null
  currentSteps.value = []
  const requestedProjectId = String(projectId.value || '')
  const elementRequestId = resetElementLibrary(requestedProjectId)
  const variablesRequestId = ++projectVariablesRequestId
  projectVariablesLoading.value = Boolean(requestedProjectId)
  testCaseTreeData.value = []
  testCaseTreeLoading.value = Boolean(requestedProjectId)
  currentVariables.value = []
  projectMembers.value = []
  executionResult.value = null

  const treeRequest = loadTestCaseTree(requestedProjectId, prefetchedTree)

  if (requestedProjectId) {
    getUiProjectDetail(requestedProjectId)
      .then(response => {
        if (variablesRequestId === projectVariablesRequestId) {
          currentVariables.value = loadUiVariables(response.data.variables || [])
          const members = response.data.members || []
          const owner = response.data.owner ? [response.data.owner] : []
          projectMembers.value = [...new Map([...owner, ...members].map(member => [String(member.id), member])).values()]
        }
      })
      .catch(async error => {
        if (variablesRequestId !== projectVariablesRequestId) return
        const status = error.response?.status
        if (status !== 403 && status !== 404) {
          console.error('获取项目变量失败:', error)
          return
        }
        // 选择器数据仍在有效期内时，项目也可能已删除或失去访问权限。
        invalidateUiProjectOptions()
        const loaded = await loadProjects()
        if (!loaded || variablesRequestId !== projectVariablesRequestId) return
        if (projects.value.some(project => String(project.id) === requestedProjectId)) return
        projectId.value = getPreferredProjectId(projects.value, projects.value[0]?.id ?? '')
        await onProjectChange()
      })
      .finally(() => {
        if (variablesRequestId === projectVariablesRequestId) projectVariablesLoading.value = false
      })
  }
  void loadStorageStates()
  await treeRequest
  // 首屏用例树先完成，再后台加载步骤编辑器的页面与定位器。
  if (requestedProjectId && elementRequestId === elementLibraryRequestId) {
    void loadElements(requestedProjectId, elementRequestId)
  }
}

const loadStorageStates = async () => {
  // 项目切换后刷新可用登录态，保证选择器和管理列表使用同一数据源。
  if (!projectId.value) { storageStates.value = []; storageStateTotal.value = 0; loadingStorageStates.value = false; return }
  const generation = treeProjectGeneration
  loadingStorageStates.value = true
  try {
    const response = await getStorageStates({ project: projectId.value, page_size: 200 })
    if (generation !== treeProjectGeneration) return
    storageStates.value = response.data.results || response.data
    storageStateTotal.value = response.data.count ?? storageStates.value.length
  } catch {
    if (generation === treeProjectGeneration) { storageStates.value = []; storageStateTotal.value = 0 }
  } finally {
    if (generation === treeProjectGeneration) loadingStorageStates.value = false
  }
}
const openStorageStateManager = () => { showStorageStateDialog.value = true; void loadStorageStates() }
const formatStorageSize = size => size < 1024 ? `${size} B` : `${(size / 1024).toFixed(1)} KB`
// 列表时间只保留到分钟，避免后端微秒和时区信息撑开表格。
const formatStorageStateTime = timestamp => {
  if (!timestamp) return ''
  const date = new Date(timestamp)
  if (Number.isNaN(date.getTime())) return timestamp
  const pad = value => String(value).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}
// 自定义上传请求直接使用 Element Plus 提供的原始 File，确保请求包含文件字节。
const uploadStorageState = async ({ file, onSuccess, onError }) => {
  if (!(file instanceof File)) {
    const error = new Error(t('uiAutomation.storageState.invalidFile'))
    onError(error)
    ElMessage.error(error.message)
    return
  }
  const form = new FormData(); form.append('file', file); form.append('project', projectId.value)
  form.append('name', file.name.replace(/\.json$/i, '')); form.append('browser', 'chromium')
  try {
    const response = await createStorageState(form)
    await loadStorageStates()
    ElMessage.success(t('uiAutomation.common.createSuccess'))
    onSuccess(response.data)
  } catch (error) {
    onError(error)
    ElMessage.error(error.response?.data?.file?.[0] || error.response?.data?.error || t('uiAutomation.storageState.uploadFailed'))
  }
}
// 打开新增或编辑表单；编辑已有资源时先读取其当前 JSON 内容。
const openStorageStateEditor = async state => {
  editingStorageState.value = state || null
  Object.assign(storageStateDraft, { name: state?.name || '', note: state?.note || '', source_url: state?.source_url || '', content: '{\n  "cookies": [],\n  "origins": []\n}' })
  if (state) { const response = await downloadStorageState(state.id); storageStateDraft.content = await response.data.text() }
  showStorageStateEditor.value = true
}
const saveStorageStateEditor = async () => {
  // 手工编辑先在前端校验标准 JSON，再分别调用元数据和内容接口。
  let content
  try { content = JSON.parse(storageStateDraft.content) } catch { ElMessage.error(t('uiAutomation.storageState.invalidJson')); return }
  if (!Array.isArray(content.cookies || []) || !Array.isArray(content.origins || [])) { ElMessage.error(t('uiAutomation.storageState.invalidArrays')); return }
  try {
    if (editingStorageState.value) {
      await updateStorageState(editingStorageState.value.id, { name: storageStateDraft.name, note: storageStateDraft.note, source_url: storageStateDraft.source_url })
      await updateStorageStateContent(editingStorageState.value.id, content)
    } else {
      await createStorageStateFromContent({
        project: projectId.value,
        name: storageStateDraft.name,
        note: storageStateDraft.note,
        source_url: storageStateDraft.source_url,
        content
      })
    }
    showStorageStateEditor.value = false; await loadStorageStates()
  } catch (error) { ElMessage.error(error.response?.data?.content?.[0] || error.message || t('uiAutomation.common.saveFailed')) }
}
const downloadStorageStateFile = async state => {
  const response = await downloadStorageState(state.id); const url = URL.createObjectURL(response.data)
  const anchor = document.createElement('a'); anchor.href = url; anchor.download = `${state.name}.json`; anchor.click(); URL.revokeObjectURL(url)
}
const removeStorageState = async state => {
  // 确认框复用通用标题和按钮文案，资源名称通过参数传入。
  try {
    await ElMessageBox.confirm(t('uiAutomation.storageState.deleteConfirm', { name: state.name }), t('uiAutomation.common.confirmDelete'), {
      type: 'warning', confirmButtonText: t('uiAutomation.common.confirm'), cancelButtonText: t('uiAutomation.common.cancel')
    })
    await deleteStorageState(state.id)
    await loadStorageStates()
  } catch {}
}

// 将接口返回的测试步骤转换为结构化步骤组件所需的编辑字段。
const hydrateTestCaseSteps = (steps = []) => steps.map(step => {
  const elementId = getStepElementId(step)
  const element = availableElements.value.find(item => String(item.id) === String(elementId)) || (
    elementId
      ? {
          id: elementId,
          name: step.element_name || `元素 #${elementId}`,
          page: step.element_page || '',
          locator_value: step.element_locator || '',
          locator_strategy: step.element_locator_strategy || '',
          locator_options: step.element_locator_options || {}
        }
      : null
  )
  if (element) mergeAvailableElements([element])
  const strategy = element?.locator_strategy?.name || element?.locator_strategy || step.element_locator_strategy || ''
  const locatorOptions = element?.locator_options || step.element_locator_options || {}
  return {
    ...step,
    element_id: elementId || '',
    element_group_id: element?.group_id ?? element?.group?.id ?? step.element_group_id ?? null,
    // 优先使用元素库数据，详情接口字段作为元素列表尚未加载时的回退。
    element_page: element?.page || step.element_page || '',
    locator_strategy: strategy.toLowerCase(),
    locator_value: element?.locator_value || step.element_locator || '',
    locator_options: { ...locatorOptions },
    locator_options_json: JSON.stringify(locatorOptions),
    locator_name: locatorOptions.name || step.element_locator_options?.name || '',
    expanded: false
  }
})

const selectTestCase = async (testCase) => {
  if (treeMoveLoading.value) return
  // 如果点击的是同一个用例，不做任何处理
  if (selectedTestCase.value && selectedTestCase.value.id === testCase.id) {
    return
  }

  const requestId = ++testCaseDetailRequestId
  testCaseDetailLoading.value = true
  // 摘要不含步骤，详情失败时保留当前编辑内容，禁止把失败当作空步骤保存。
  const project = projectId.value
  let selected
  try {
    const response = await getTestCaseDetail(testCase.id)
    selected = response.data
  } catch (error) {
    if (requestId !== testCaseDetailRequestId || project !== projectId.value) return
    ElMessage.error(t('uiAutomation.testCase.messages.loadDetailFailed'))
    console.error('获取测试用例详情失败:', error)
    return
  } finally {
    if (requestId === testCaseDetailRequestId) testCaseDetailLoading.value = false
  }
  // 详情自带关联元素信息，直接回显；全量元素选项仍在后台加载。
  if (requestId !== testCaseDetailRequestId || project !== projectId.value) return
  selectedTestCase.value = selected
  // 确保步骤数据格式正确，添加前端需要的字段
  if (selected.steps && selected.steps.length > 0) {
    currentSteps.value = hydrateTestCaseSteps(selected.steps)
  } else {
    currentSteps.value = []
  }
  // 只有在切换到不同用例时才清空执行结果
  rememberSavedCase()
  executionResult.value = null
  showSteps.value = true
}

const handleStepCommand = command => {
  if (command === 'prerequisites') {
    prerequisiteDialogRef.value?.open()
  } else if (command === 'step') {
    showSteps.value = true
    addStep()
  }
}

const applyPrerequisites = prerequisites => {
  selectedTestCase.value.prerequisites = prerequisites
  showSteps.value = true
}

const addStep = () => {
  const newStep = {
    // 新增步骤仅分配编辑器键，保存后使用服务端返回的步骤 ID。
    _clientKey: `new-${Date.now()}-${Math.random()}`,
    action_type: 'click',
    element_id: '',
    element_page: '',
    input_value: '',
    wait_time: 1000,
    assert_type: 'textContains',
    assert_value: '',
    action_params: {},
    description: '',
    locator_strategy: 'role',
    locator_value: '',
    locator_name: '',
    locator_options: {},
    locator_options_json: '{}',
    expanded: true
  }
  currentSteps.value.push(newStep)
}

const onStepsReorder = () => {
  // 步骤重新排序后的处理
  console.log('步骤已重新排序')
}

const expandAllSteps = () => {
  // 先固定本次操作的目标状态，避免遍历时计算属性随单个步骤变化。
  const expanded = !allStepsExpanded.value
  currentSteps.value.forEach(step => {
    step.expanded = expanded
  })
}

const openVariablesDialog = () => {
  if (!projectId.value) return
  variableDraft.value = structuredClone(formatUiVariables(currentVariables.value))
  variableDraft.value = loadUiVariables(variableDraft.value)
  showVariablesDialog.value = true
}

const saveVariables = async () => {
  if (!projectId.value || savingVariables.value) return
  savingVariables.value = true
  try {
    const variables = formatUiVariables(variableDraft.value)
    // 单独 PATCH 项目变量，避免覆盖当前尚未保存的步骤编辑。
    const response = await updateUiProject(projectId.value, { variables })
    currentVariables.value = loadUiVariables(response.data.variables || variables)
    showVariablesDialog.value = false
    ElMessage.success(t('uiAutomation.variables.saved'))
  } catch (error) {
    ElMessage.error(error.response?.data?.variables?.join?.(' / ') || error.message || t('uiAutomation.testCase.save.failed'))
  } finally {
    savingVariables.value = false
  }
}

// 只比较落库字段，展开步骤、加载元素选项等编辑器行为不算未保存修改。
const savedCase = ref(null)
const casePayload = () => {
  const { name, description, priority, created_by, prerequisites = [] } = selectedTestCase.value
  return {
    name, description, priority, created_by, project: projectId.value,
    prerequisite_case_ids: prerequisites.map(item => item.id),
    steps: serializeUiCaseSteps(currentSteps.value)
  }
}
const rememberSavedCase = () => {
  // action_params 在编辑器内原地修改，快照不能持有相同的对象引用。
  savedCase.value = JSON.parse(JSON.stringify(casePayload()))
}
const confirmCaseAction = async message => {
  try {
    await ElMessageBox.confirm(message, t('uiAutomation.testCase.prerequisite.title'), {
      confirmButtonText: t('uiAutomation.common.confirm'), cancelButtonText: t('uiAutomation.common.cancel'), type: 'warning'
    })
    return true
  } catch {
    return false
  }
}

const syncSavedCaseTree = async saved => {
  const node = testCases.value.find(item => item.id === saved.id)
  // 同级旧数据可能共用序号，此时改名后的顺序由服务端确认。
  const needsReorder = node && node.name !== saved.name && testCases.value.some(item =>
    item.id !== node.id && item.folder === node.folder && item.sort_order === node.sort_order
  )
  if (testCaseTreeLoading.value || !node || node.folder !== saved.folder ||
      node.sort_order !== saved.sort_order || needsReorder) {
    await loadTestCaseTree(saved.project)
    return
  }
  Object.assign(node, {
    name: saved.name,
    priority: saved.priority,
    status: saved.status,
    created_by: saved.created_by,
    created_by_name: saved.created_by_name,
    steps_count: saved.steps.length
  })
}

const saveTestCase = async () => {
  if (!selectedTestCase.value || treeMoveLoading.value || savingTestCase.value) return

  savingTestCase.value = true
  try {
    const caseId = selectedTestCase.value.id
    const generation = treeProjectGeneration
    const detailRequestId = testCaseDetailRequestId
    const isSelected = () => generation === treeProjectGeneration && detailRequestId === testCaseDetailRequestId &&
      selectedTestCase.value?.id === caseId
    const updateData = casePayload()
    if (JSON.stringify(updateData.steps) !== JSON.stringify(savedCase.value?.steps)) {
      // 编辑期间可能新增主用例，确认前再读取一次最新引用关系。
      const { data } = await getTestCaseDetail(caseId)
      if (!isSelected()) return
      const affected = data.dependents || []
      selectedTestCase.value.dependents = affected
      if (affected.length && !await confirmCaseAction(t('uiAutomation.testCase.prerequisite.impact', {
        count: affected.length, names: affected.map(item => `${item.name} (#${item.id})`).join('、')
      }))) return
    }

    // 保存响应已包含最新步骤 ID 和元素定位信息，直接用于回显。
    if (!isSelected()) return
    const { data: savedTestCase } = await updateTestCase(caseId, updateData)
    if (generation !== treeProjectGeneration) return
    if (isSelected()) {
      currentSteps.value = hydrateTestCaseSteps(savedTestCase.steps || [])
      // 合并保存结果以保留详情中的正式用例关联。
      selectedTestCase.value = { ...selectedTestCase.value, ...savedTestCase }
      rememberSavedCase()
    }

    ElMessage.success(t('uiAutomation.testCase.save.success'))
    await syncSavedCaseTree(savedTestCase)
  } catch (error) {
    const data = error.response?.data
    const reason = data?.prerequisite_case_ids || data?.steps || data?.variables || data?.detail
    ElMessage.error((Array.isArray(reason) ? reason.join(' / ') : reason) || error.message || t('uiAutomation.testCase.save.failed'))
  } finally {
    savingTestCase.value = false
  }
}

// 异步远程执行完成后，复用现有结果面板。
const remoteCaseFinished = session => {
  remoteSessionId.value = null
  isRunning.value = false
  executionResult.value = session.result || { success: false, logs: session.error || t('uiAutomation.remote.ended'), errors: [], screenshots: [] }
  resultActiveTab.value = 'logs'
  showSteps.value = false
}
const onRemoteFinished = event => {
  if (event.origin !== window.location.origin || event.data?.type !== 'testhub-ui-remote-finished') return
  if (String(event.data.sessionId) !== String(remoteSessionId.value)) return
  remoteCaseFinished(event.data.session)
}
window.addEventListener('message', onRemoteFinished)
onBeforeUnmount(() => {
  initialTreeController?.abort()
  treeProjectGeneration += 1
  testCaseTreeRequestId += 1
  projectVariablesRequestId += 1
  resetElementLibrary('')
  window.removeEventListener('message', onRemoteFinished)
})

const runTestCase = async (testCase) => {
  if (JSON.stringify(casePayload()) !== JSON.stringify(savedCase.value) &&
      !await confirmCaseAction(t('uiAutomation.testCase.prerequisite.runSaved'))) return
  if (selectedTestCase.value?.id !== testCase.id) return
  remoteSessionId.value = null
  isRunning.value = true
  const needsRemoteView = !headlessMode.value && !(selectedEngine.value === 'selenium' && selectedBrowser.value === 'safari')
  const reservedRemoteWindow = needsRemoteView ? reserveUiRemoteWindow(t('uiAutomation.remote.preparing')) : null
  try {
    const modeText = headlessMode.value ? t('uiAutomation.testCase.runMode.headless') : t('uiAutomation.testCase.runMode.headed')
    ElMessage.info(t('uiAutomation.testCase.run.start', { engine: selectedEngine.value.toUpperCase(), browser: selectedBrowser.value.toUpperCase(), mode: modeText }))

    const response = await runTestCaseApi(testCase.id, {
      project_id: projectId.value,
      engine: selectedEngine.value,
      browser: selectedBrowser.value,
      headless: headlessMode.value,
      storage_state_id: selectedEngine.value === 'playwright' ? selectedStorageStateId.value : null
    })

    if (response.data.remote_session_id) {
      remoteSessionId.value = response.data.remote_session_id
      openRemoteDesktop(remoteSessionId.value, reservedRemoteWindow)
      return
    }
    closeReservedUiRemoteWindow(reservedRemoteWindow)
    executionResult.value = response.data
    resultActiveTab.value = 'logs'
    showSteps.value = false  // 自动切换到结果视图

    if (response.data.success) {
      ElMessage.success(t('uiAutomation.testCase.run.success'))
    } else {
      ElMessage.error(t('uiAutomation.testCase.run.failed'))
      // 如果有截图，自动切换到截图标签页
      if (response.data.screenshots && response.data.screenshots.length > 0) {
        resultActiveTab.value = 'screenshots'
      }
    }
  } catch (error) {
    closeReservedUiRemoteWindow(reservedRemoteWindow)
    // 客户端五分钟超时不代表服务端停止执行，不构造虚假的失败结果。
    if (['ECONNABORTED', 'ETIMEDOUT'].includes(error.code) || error.response?.status === 504) {
      executionResult.value = null
      showSteps.value = true
      ElMessage.warning(t('uiAutomation.testCase.prerequisite.timeout'))
      return
    }
    console.error('执行测试用例失败:', error)

    // 即使出错也要设置执行结果,显示错误信息
    const errorMessage = error.response?.data?.error || error.response?.data?.message || error.message || '执行失败'
    const errorLogs = error.response?.data?.logs || `测试用例执行出错\n\n错误信息: ${errorMessage}`

    // 格式化错误信息为统一的对象格式
    const errors = error.response?.data?.errors || [{
      message: errorMessage,
      details: error.stack || '',
      step_number: null,
      action_type: '',
      element: '',
      description: ''
    }]

    executionResult.value = {
      success: false,
      logs: errorLogs,
      screenshots: error.response?.data?.screenshots || [],
      execution_time: 0,
      errors: errors
    }
    resultActiveTab.value = 'logs'
    showSteps.value = false  // 切换到结果视图显示错误

    ElMessage.error(t('uiAutomation.testCase.run.failedWithMessage', { message: errorMessage }))
  } finally {
    if (!remoteSessionId.value) isRunning.value = false
  }
}

const toggleView = () => {
  showSteps.value = !showSteps.value
}

const editTestCase = async (testCase) => {
  const project = projectId.value
  try {
    // 树节点不含描述，编辑前加载详情，避免将未加载的描述覆盖为空。
    const { data } = await getTestCaseDetail(testCase.id)
    if (project !== projectId.value) return
    editingTestCase.value = data
    testCaseForm.name = data.name
    testCaseForm.description = data.description || ''
    testCaseForm.priority = data.priority || 'medium'
    testCaseForm.folder = data.folder || null
    showCreateDialog.value = true
  } catch (error) {
    ElMessage.error(t('uiAutomation.testCase.messages.loadDetailFailed'))
  }
}

const deleteTestCase = async (testCase) => {
  try {
    await ElMessageBox.confirm(
      t('uiAutomation.testCase.delete.confirm', { name: testCase.name }),
      t('uiAutomation.testCase.delete.title'),
      {
        confirmButtonText: t('uiAutomation.common.confirm'),
        cancelButtonText: t('uiAutomation.common.cancel'),
        type: 'warning'
      }
    )

    await deleteTestCaseApi(testCase.id)
    ElMessage.success(t('uiAutomation.testCase.delete.success'))

    await loadTestCaseTree()

    // 如果删除的是当前选中的用例，清空选择
    if (selectedTestCase.value?.id === testCase.id) {
      selectedTestCase.value = null
      currentSteps.value = []
      executionResult.value = null
    }
  } catch (error) {
    if (error !== 'cancel') {
      console.error('删除测试用例失败:', error)
      ElMessage.error(error.response?.data?.detail || t('uiAutomation.testCase.prerequisite.deleteFailed'))
    }
  }
}

const copyTestCase = async (testCase) => {
  try {
    await ElMessageBox.confirm(
      t('uiAutomation.testCase.copy.confirm', { name: testCase.name }),
      t('uiAutomation.testCase.copy.title'),
      {
        confirmButtonText: t('uiAutomation.common.confirm'),
        cancelButtonText: t('uiAutomation.common.cancel'),
        type: 'info'
      }
    )

    await copyTestCaseApi(testCase.id)
    ElMessage.success(t('uiAutomation.testCase.copy.success'))
    await loadTestCaseTree()
  } catch (error) {
    if (error !== 'cancel') {
      console.error('复制测试用例失败:', error)
      ElMessage.error('复制失败')
    }
  }
}

// 加载变量函数
const loadVariableFunctions = async () => {
  try {
    loading.value = true
    console.log('开始加载变量函数...')
    const apiResponse = await getVariableFunctions()
    console.log('变量函数响应:', apiResponse)
    console.log('变量函数响应.data:', apiResponse.data)
    
    // 检查不同可能的数据结构
    let functionsData = []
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
    
    console.log('处理后的函数数据:', functionsData)
    
    // 处理函数数据，按分类组织
    const grouped = {}
    
    if (Array.isArray(functionsData)) {
      // 如果是数组格式
      functionsData.forEach(func => {
        const category = func.category || '未分类'
        if (!grouped[category]) {
          grouped[category] = []
        }
        grouped[category].push({
          name: func.name,
          syntax: func.syntax,
          desc: func.description || func.desc || '',
          example: func.example
        })
      })
    } else if (typeof functionsData === 'object') {
      // 如果是按分类组织的对象格式
      for (const [category, funcs] of Object.entries(functionsData)) {
        if (Array.isArray(funcs)) {
          grouped[category] = funcs.map(func => ({
            name: func.name,
            syntax: func.syntax,
            desc: func.description || func.desc || '',
            example: func.example
          }))
        }
      }
    }
    
    console.log('按分类组织后的函数:', grouped)
    
    // 定义固定的分类顺序
    const categoryOrder = ['随机数', '测试数据', '字符串', '编码转换', '加密', '时间日期', 'Crontab', '未分类']
    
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
    
    // 添加剩余的分类
    for (const [category, funcs] of Object.entries(grouped)) {
      orderedCategories.push({
        label: category,
        variables: funcs
      })
    }
    
    console.log('最终的分类列表:', orderedCategories)
    variableCategories.value = orderedCategories
  } catch (error) {
    console.error('加载变量函数失败:', error)
    ElMessage.error('加载变量函数失败，使用本地数据')
    useLocalVariableCategories()
  } finally {
    loading.value = false
  }
}

// 使用本地变量分类数据作为 fallback
const useLocalVariableCategories = () => {
  variableCategories.value = [
    {
      label: t('uiAutomation.testCase.variableCategories.randomNumber'),
      variables: [
        { name: 'random_int', syntax: '${random_int(min, max, count)}', desc: t('uiAutomation.testCase.variables.randomIntDesc'), example: '${random_int(100, 999, 1)}' },
        { name: 'random_float', syntax: '${random_float(min, max, precision, count)}', desc: t('uiAutomation.testCase.variables.randomFloatDesc'), example: '${random_float(0, 1, 2, 1)}' }
      ]
    },
    {
      label: t('uiAutomation.testCase.variableCategories.randomString'),
      variables: [
        { name: 'random_string', syntax: '${random_string(length, char_type, count)}', desc: t('uiAutomation.testCase.variables.randomStringDesc'), example: '${random_string(8, "all", 1)}' }
      ]
    }
  ]
}

// 计算属性提供变量分类数据
const variableCategoriesComputed = computed(() => {
  return variableCategories.value.length > 0 ? variableCategories.value : [
    {
      label: t('uiAutomation.testCase.variableCategories.randomNumber'),
      variables: []
    }
  ]
})

const openVariableHelper = (step, field) => {
  console.log('TestCaseManager openVariableHelper 被调用, step:', step, 'field:', field)
  console.log('variableCategories.value:', variableCategories.value)
  console.log('variableCategories.value.length:', variableCategories.value.length)
  currentEditingStep.value = step
  currentEditingField.value = field
  showVariableHelper.value = true
  console.log('showVariableHelper.value:', showVariableHelper.value)
}

const openDataFactorySelector = (step, field) => {
  currentStepForDataFactory.value = step
  currentFieldForDataFactory.value = field
  showDataFactorySelector.value = true
}

const handleDataFactorySelect = (record) => {
  const step = currentStepForDataFactory.value
  const field = currentFieldForDataFactory.value
  
  if (record && record.output_data && step && field) {
    let valueToSet = ''
    
    if (typeof record.output_data === 'string') {
      valueToSet = record.output_data
    } else if (record.output_data.result) {
      valueToSet = record.output_data.result
    } else if (record.output_data.output_data) {
      valueToSet = record.output_data.output_data
    } else {
      valueToSet = JSON.stringify(record.output_data)
    }
    
    step[field] = valueToSet
    ElMessage.success(t('uiAutomation.testCase.messages.dataFactorySelected', { toolName: record.tool_name }))
  }
  
  showDataFactorySelector.value = false
}

const insertVariable = (variable) => {
  if (currentEditingStep.value && currentEditingField.value) {
    const example = variable.example
    const currentValue = currentEditingStep.value[currentEditingField.value] || ''
    
    // 简单起见，这里直接追加到末尾，或者如果为空则替换
    if (!currentValue) {
      currentEditingStep.value[currentEditingField.value] = example
    } else {
      currentEditingStep.value[currentEditingField.value] = currentValue + example
    }
    
    ElMessage.success(t('uiAutomation.testCase.messages.variableInserted', { name: variable.name }))
    showVariableHelper.value = false
  }
}

const saveTestCaseForm = async () => {
  if (!testCaseForm.name.trim()) {
    ElMessage.warning(t('uiAutomation.testCase.form.nameRequired'))
    return
  }

  try {
    const generation = treeProjectGeneration
    const data = {
      name: testCaseForm.name,
      description: testCaseForm.description,
      priority: testCaseForm.priority,
      folder: testCaseForm.folder || null,
      project: projectId.value
    }

    let savedAutomationCaseId = editingTestCase.value?.id
    if (editingTestCase.value) {
      const { data: saved } = await updateTestCase(editingTestCase.value.id, data)
      if (generation !== treeProjectGeneration) return
      ElMessage.success(t('uiAutomation.testCase.update.success'))

      if (selectedTestCase.value?.id === saved.id) {
        // 仅合并表单提交的字段，保留右侧尚未保存的步骤。
        const { name, description, priority, folder } = saved
        Object.assign(selectedTestCase.value, { name, description, priority, folder })
        Object.assign(savedCase.value, { name, description, priority })
      }
      await syncSavedCaseTree(saved)
    } else {
      // 创建新用例
      const response = await createTestCase(data)
      if (generation !== treeProjectGeneration) return
      savedAutomationCaseId = response.data.id
      ElMessage.success(t('uiAutomation.testCase.create.success'))
      await loadTestCaseTree()
    }

    if (generation !== treeProjectGeneration) return
    const formalCaseId = route.query.automation_for_test_case_id
    if (formalCaseId && savedAutomationCaseId) {
      try {
        await createTestCaseAutomationLink(formalCaseId, {
          type: 'ui_test_case',
          object_id: savedAutomationCaseId
        })
        if (selectedTestCase.value?.id === savedAutomationCaseId) {
          // 创建关联后刷新只读字段，保留当前尚未保存的步骤和标题编辑。
          const { data: detail } = await getTestCaseDetail(savedAutomationCaseId)
          selectedTestCase.value.linked_test_cases = detail.linked_test_cases || []
        }
        ElMessage.success(t('testcase.automationLinked'))
      } catch (error) {
        editingTestCase.value = testCases.value.find(item => item.id === savedAutomationCaseId) || editingTestCase.value
        ElMessage.error(error.response?.data?.detail || t('testcase.linkAutomationFailed'))
        return
      }
    }

    showCreateDialog.value = false
    editingTestCase.value = null
    resetForm()
  } catch (error) {
    console.error('保存测试用例失败:', error)
    ElMessage.error(t('uiAutomation.testCase.save.failed'))
  }
}

const resetForm = () => {
  testCaseForm.name = ''
  testCaseForm.description = ''
  testCaseForm.priority = 'medium'
  testCaseForm.folder = null
}

// 辅助方法
const getStatusTag = (status) => {
  // 与套件选择用例树的状态标签配色保持一致。
  const tagMap = {
    'draft': 'info',
    'ready': 'primary',
    'running': 'warning',
    'passed': 'success',
    'failed': 'danger'
  }
  return tagMap[status] || 'info'
}

const getStatusText = (status) => {
  const textMap = {
    'draft': t('uiAutomation.testCase.status.draft'),
    'ready': t('uiAutomation.testCase.status.ready'),
    'running': t('uiAutomation.testCase.status.running'),
    'passed': t('uiAutomation.testCase.status.passed'),
    'failed': t('uiAutomation.testCase.status.failed')
  }
  return textMap[status] || t('uiAutomation.testCase.status.unknown')
}

const formatTime = (timestamp) => {
  if (!timestamp) return ''
  const date = new Date(timestamp)
  if (Number.isNaN(date.getTime())) return String(timestamp)
  const pad = value => String(value).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
}

// 图片处理方法
const handleImageError = (event) => {
  const img = event.target
  const screenshotIndex = parseInt(img.dataset.index)
  if (executionResult.value && executionResult.value.screenshots) {
    executionResult.value.screenshots[screenshotIndex].error = true
    executionResult.value.screenshots[screenshotIndex].loaded = true
  }
}

const handleImageLoad = (event) => {
  const img = event.target
  const screenshotIndex = parseInt(img.dataset.index)
  if (executionResult.value && executionResult.value.screenshots) {
    executionResult.value.screenshots[screenshotIndex].loaded = true
    executionResult.value.screenshots[screenshotIndex].error = false
  }
}

const previewScreenshot = (screenshot) => {
  currentScreenshot.value = screenshot
  showScreenshotPreview.value = true
}

// 组件挂载
onMounted(async () => {
  // 登录后预加载可选远程能力，不阻塞用例列表。
  void loadUiRemoteCapabilities()
  console.log('TestCaseManager onMounted 开始执行...')
  const generation = treeProjectGeneration
  const formalCaseId = route.query.automation_for_test_case_id
  const linkedCaseId = route.query.test_case_id
  const projectListRequest = loadProjects()
  // 仅使用该模块记录的项目 ID，并等待选项确认后再显示树数据。
  const rememberedProjectId = !formalCaseId && !linkedCaseId ? getRememberedModuleProjectId('ui-automation') : null
  if (rememberedProjectId) initialTreeController = new AbortController()
  const prefetchedTree = rememberedProjectId
    ? requestTestCaseTree(rememberedProjectId, initialTreeController.signal).catch(() => null)
    : null
  await projectListRequest
  if (generation !== treeProjectGeneration) return
  // 变量函数仅供编辑器辅助使用，不应阻塞用例树首屏加载。
  void loadVariableFunctions()
  if (!projects.value.length) testCaseTreeLoading.value = false

  if (formalCaseId) {
    const workspaceProjectId = route.query.workspace_project_id
    const linkedProject = projects.value.find(project =>
      String(project.workspace_project?.id || project.workspace_project) === String(workspaceProjectId)
    )
    if (!linkedProject) {
      testCaseTreeLoading.value = false
      ElMessage.warning('未找到当前正式用例对应的 UI 自动化项目')
      return
    }
    projectId.value = linkedProject.id
    await onProjectChange()
    resetForm()
    editingTestCase.value = null
    showCreateDialog.value = true
    return
  }

  if (linkedCaseId) {
    try {
      const response = await getTestCaseDetail(linkedCaseId)
      const linkedCase = response.data
      const linkedProjectId = linkedCase.project?.id || linkedCase.project
      const accessibleProject = projects.value.find(project => String(project.id) === String(linkedProjectId))
      if (!accessibleProject) {
        testCaseTreeLoading.value = false
        ElMessage.warning('无权访问该UI自动化项目')
        return
      }
      projectId.value = accessibleProject.id
      await onProjectChange()
      const listedCase = testCases.value.find(testCase => String(testCase.id) === String(linkedCaseId))
      const targetCase = listedCase || linkedCase
      revealTestCaseFolders(targetCase)
      await selectTestCase(targetCase)
      return
    } catch (error) {
      testCaseTreeLoading.value = false
      ElMessage.error('打开关联的UI自动化用例失败')
      return
    }
  }

  const rememberedProject = projects.value.find(project => String(project.id) === rememberedProjectId)
  const preferredProjectId = rememberedProject?.id ?? getPreferredProjectId(projects.value, projects.value[0]?.id ?? '')
  if (!rememberedProject) initialTreeController?.abort()
  if (!preferredProjectId) return
  projectId.value = preferredProjectId
  await onProjectChange(rememberedProject ? prefetchedTree : null)
  initialTreeController = null
})
</script>

<style scoped>
.test-case-manager {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.project-selector { width: 200px; }
.header-actions :deep(.el-button + .el-button) { margin-left: 0; }
.header-count { margin-left: 6px; color: var(--el-color-primary); }
.variables-case-heading { display: flex; align-items: center; gap: 10px; margin-bottom: 18px; }
.variables-case-heading > span { color: var(--el-text-color-secondary); flex-shrink: 0; }
.variables-case-heading strong { overflow-wrap: anywhere; }
.variables-dialog-body { max-height: 65vh; overflow-y: auto; padding-right: 4px; }
.storage-state-toolbar { display: flex; align-items: center; gap: 10px; margin-bottom: 12px; }
.storage-state-dialog-body { padding-right: 0; }

.main-content {
  flex: 1;
  min-height: 0;
  display: flex;
  overflow: hidden;
}

.left-panel {
  width: 100%;
  border-right: 1px solid #e6e6e6;
  background: white;
  display: flex;
  flex-direction: column;
}

.panel-header {
  padding: 10px;
  border-bottom: 1px solid #e6e6e6;
  display: flex;
  justify-content: flex-start;
  align-items: center;
  gap: 2px;
}

.panel-header .case-search {
  flex: 1;
  min-width: 0;
  margin-right: 4px;
}

.panel-header :deep(.el-button + .el-button) { padding: 0; }
.case-filter-row { display: flex; gap: 8px; padding: 5px; border-bottom: 1px solid #e6e6e6; }
.case-filter-row .el-select { flex: 1; min-width: 0; }

.panel-header .case-filter-button {
  flex: 0 0 auto;
  padding: 0;
}

.panel-header .folder-create-button {
  flex: 0 0 auto;
}

.panel-header .tree-toggle-button {
  flex: 0 0 auto;
}

.panel-header .case-filter-button :deep(.el-icon) {
  font-size: 18px;
}

.panel-header .tree-toggle-button :deep(.el-icon) {
  font-size: 18px;
}

.panel-header .folder-create-button :deep(.el-icon) {
  font-size: 18px;
}

.test-case-list {
  flex: 1;
  overflow-y: auto;
  padding: 8px 6px;
}

.tree-drag-hint {
  padding: 6px 12px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
}

.test-case-tree-node {
  display: flex;
  align-items: center;
  width: 100%;
  min-width: 0;
  min-height: 32px;
  padding: 3px 4px;
  border-radius: 4px;
  color: #303133;
}

.test-case-tree-node:hover,
.test-case-tree-node.active {
  background: #f0f8ff;
  color: #409eff;
}

.test-case-tree-content {
  flex: 1;
  min-width: 0;
  margin-left: 5px;
}

.test-case-tree-title {
  display: flex;
  align-items: center;
  min-width: 0;
  gap: 4px;
}

.test-case-tree-name {
  min-width: 0;
  flex: 1 1 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.case-status-tag {
  flex: 0 0 auto;
}

.case-step-count {
  flex: 0 0 auto;
  color: #409eff;
  font-size: 11px;
}

.test-case-tree-node .case-actions {
  display: none;
  flex: 0 0 auto;
  align-items: center;
  margin-left: auto;
  gap: 1px;
}

.test-case-tree-node:hover .case-actions {
  display: inline-flex;
}

.test-case-tree-node .case-actions :deep(.el-button) {
  width: 19px;
  height: 19px;
  /* 清除组件默认的相邻按钮间距，仅保留操作区的 1px gap。 */
  margin-left: 0;
  padding: 0;
}

.folder-context-menu {
  position: fixed;
  z-index: 1000;
  min-width: 150px;
  margin: 0;
  padding: 8px 0;
  list-style: none;
  background: #fff;
  border: 1px solid #e9ecef;
  border-radius: 6px;
  box-shadow: 0 4px 16px rgba(0, 0, 0, 0.15);
}

.folder-context-menu li {
  padding: 9px 14px;
  color: #303133;
  font-size: 13px;
  cursor: pointer;
}

.folder-context-menu li:hover { background: #f5f7fa; }
.folder-context-menu li.danger { color: #f56c6c; }

.test-case-item {
  border: 1px solid #e6e6e6;
  border-radius: 6px;
  margin-bottom: 10px;
  padding: 15px;
  cursor: pointer;
  transition: all 0.3s;
}

.test-case-item:hover {
  border-color: #409eff;
  box-shadow: 0 2px 8px rgba(64, 158, 255, 0.1);
}

.test-case-item.active {
  border-color: #409eff;
  background-color: #f0f8ff;
}

.case-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  margin-bottom: 10px;
}

.case-info {
  flex: 1;
  min-width: 0;
}

.case-name {
  margin: 0 0 5px 0;
  font-size: 16px;
  font-weight: 600;
  overflow-wrap: anywhere;
}

.case-actions {
  display: flex;
  flex: 0 0 auto;
  gap: 2px;
}

.case-actions :deep(.el-button) {
  width: 24px;
  height: 24px;
  padding: 0;
}

.case-meta {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 12px;
  color: #888;
}

.step-count {
  color: #409eff;
  font-weight: 500;
}

.right-panel {
  flex: 1;
  min-width: 0;
  background: white;
  display: flex;
  flex-direction: column;
}

.test-case-detail {
  flex: 1;
  display: flex;
  flex-direction: column;
  padding: 10px;
  overflow: hidden;
  height: 100%;
}

.detail-header {
  display: flex;
  flex-direction: column;
  align-items: stretch;
  margin-bottom: 10px;
  padding-bottom: 10px;
  border-bottom: 1px solid #e6e6e6;
  gap: 2px;
}

.detail-title-row {
  display: flex;
  align-items: center;
  gap: 10px;
}

.detail-title-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  flex: 0 0 auto;
}

.detail-title-input {
  flex: 1;
  min-width: 0;
}

.detail-title-input :deep(.el-input__wrapper) {
  box-shadow: none;
  padding: 0;
}

.detail-title-input :deep(.el-input__inner) {
  color: var(--el-text-color-primary);
  font-size: 18px;
  font-weight: 600;
  line-height: 1.45;
}

.detail-id {
  flex: 0 0 auto;
  color: #909399;
  font-size: 18px;
}

.detail-priority-tag {
  box-sizing: border-box;
  height: 32px;
  padding: 0 10px;
  line-height: 30px;
}

.detail-priority-tag :deep(.el-tag__content) {
  display: inline-flex;
  align-items: center;
  flex-direction: row;
  font-size: 14px;
  gap: 4px;
  white-space: nowrap;
  writing-mode: horizontal-tb;
}

.linked-test-case-button {
  flex: 0 0 auto;
  /* 默认沿用按钮悬停配色，让关联入口始终显示淡蓝色。 */
  --el-button-bg-color: var(--el-button-hover-bg-color);
  --el-button-border-color: var(--el-button-hover-border-color);
  --el-button-text-color: var(--el-button-hover-text-color);
}

.detail-description-input {
  width: 100%;
}

.detail-description-input :deep(.el-textarea__inner) {
  box-shadow: none;
  padding: 2px 0;
  font-size: 14px;
  line-height: 1.45;
  resize: none;
}

.detail-meta {
  display: flex;
  align-items: center;
  flex-wrap: nowrap;
  gap: 8px;
  margin-top: 4px;
  color: #909399;
  font-size: 13px;
  white-space: nowrap;
}

.detail-creator-select {
  min-width: 90px;
  flex: 0 0 90px;
}

.detail-creator-select :deep(.el-select__wrapper) {
  min-height: 24px;
  padding: 0;
  background: transparent;
  box-shadow: none;
  gap: 2px;
  font-size: 13px;
}

.detail-actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  flex-wrap: wrap;
  align-items: center;
}

.detail-actions :deep(.el-button + .el-button) { margin-left: 0; }

.storage-state-option-note {
  display: inline-block;
  width: 50%;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  text-align: right;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.storage-state-option-name {
  display: inline-block;
  width: 50%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.steps-container {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-height: 0;
  border: 1px solid #e6e6e6;
  border-radius: 6px;
  background: #fafafa;
  overflow: hidden;
}

.steps-container.has-steps {
  max-height: 50%;
}

.steps-header {
  display: flex;
  align-items: center;
  padding: 15px 20px 0;
}

.steps-header h4 {
  margin: 0;
}

.steps-list {
  padding: 10px;
  padding-bottom: 20px;
}

.steps-scroll-container {
  overflow-y: auto;
  flex: 1;
  min-height: 0;
  padding: 10px;
  padding-right: 5px;
}

.steps-scroll-container::-webkit-scrollbar {
  width: 6px;
}

.steps-scroll-container::-webkit-scrollbar-track {
  background: #f5f5f5;
  border-radius: 3px;
}

.steps-scroll-container::-webkit-scrollbar-thumb {
  background: #ccc;
  border-radius: 3px;
}

.steps-scroll-container::-webkit-scrollbar-thumb:hover {
  background: #999;
}

.step-item {
  border: 1px solid #e6e6e6;
  border-radius: 6px;
  margin-bottom: 10px;
  background: white;
  transition: all 0.3s;
}

.step-item:hover {
  border-color: #409eff;
}

.step-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 12px 15px;
  background: #fafafa;
  border-radius: 6px 6px 0 0;
}

.step-left {
  display: flex;
  align-items: center;
  gap: 10px;
}

.drag-handle {
  cursor: move;
  color: #999;
}

.step-number {
  background: #409eff;
  color: white;
  width: 24px;
  height: 24px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  font-weight: bold;
}

.step-right {
  display: flex;
  gap: 5px;
}

.step-content {
  padding: 15px;
  border-top: 1px solid #e6e6e6;
}

.step-param {
  display: flex;
  align-items: center;
  margin-bottom: 10px;
  gap: 10px;
}

.step-param label {
  width: 120px;
  font-weight: 500;
  color: #333;
}

.execution-result {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-height: 0;
  border: 1px solid #e6e6e6;
  border-radius: 6px;
  background: white;
  overflow: hidden;
}

.execution-result.with-steps {
  margin-top: 0;
}

.execution-result .result-header {
  padding: 10px;
  border-bottom: 1px solid #e6e6e6;
  background: #fafafa;
  border-radius: 6px 6px 0 0;
  display: flex;
  align-items: center;
  gap: 10px;
}

.execution-result .result-content {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  padding: 0 10px 10px;
}

.result-content {
  flex: 1;
  overflow: hidden;
}

/* 为el-tabs和el-tab-pane添加flex布局支持 */
.result-content :deep(.el-tabs) {
  display: flex;
  flex-direction: column;
  height: 100%;
}

.result-content :deep(.el-tabs__content) {
  flex: 1;
  min-height: 0;
  overflow: hidden;
}

.result-content :deep(.el-tab-pane) {
  height: 100%;
  overflow: auto;
}

/* .result-header 已在 .execution-result 中定义 */

.result-header h4 {
  margin: 0;
}

.logs-container {
  /* 日志铺满标签页的剩余高度，超出内容统一由外层 el-tab-pane 滚动。 */
  min-height: 100%;
  box-sizing: border-box;
  background: #f5f7fa;
  padding: 15px;
  border-radius: 4px;
}

.log-item {
  margin-bottom: 15px;
  padding: 12px;
  background: white;
  border-radius: 4px;
  border-left: 3px solid #409eff;
}

.log-item:last-child {
  margin-bottom: 0;
}

/* 非结构化纯文本日志：保留后端原始换行 */
.log-text {
  margin: 0;
  font-family: inherit;
  font-size: 14px;
  line-height: 1.6;
  color: #606266;
  white-space: pre-wrap;
  word-break: break-word;
}

.log-error {
  display: flex;
  align-items: flex-start;  /* 改为 flex-start，适配多行文本 */
  gap: 8px;
  color: #f56c6c;
  background: #fef0f0;
  padding: 8px 12px;
  border-radius: 4px;
  margin-top: 8px;
  font-size: 14px;

  .error-message {
    margin: 0;
    padding: 0;
    font-family: 'Consolas', 'Monaco', 'Courier New', monospace;
    font-size: 13px;
    line-height: 1.6;
    white-space: pre-wrap;  /* 保留换行符和空格 */
    word-break: break-word;  /* 长单词换行 */
    flex: 1;
  }

  .el-icon {
    margin-top: 2px;  /* 图标与文本顶部对齐 */
    flex-shrink: 0;  /* 图标不缩小 */
  }
}

.screenshots-container {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
  gap: 20px;
  padding: 10px;
}

.screenshot-item {
  display: flex;
  flex-direction: column;
  cursor: pointer;
  transition: transform 0.2s ease;
}

.screenshot-item:hover {
  transform: translateY(-4px);
}

.screenshot-wrapper {
  position: relative;
  width: 100%;
  min-height: 200px;
  background: #f5f5f5;
  border-radius: 8px;
  border: 2px solid #e6e6e6;
  overflow: hidden;
  transition: border-color 0.3s ease;
}

.screenshot-item:hover .screenshot-wrapper {
  border-color: #409eff;
}

.screenshot-wrapper img {
  width: 100%;
  height: auto;
  display: block;
  transition: opacity 0.3s ease;
}

.screenshot-overlay {
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  bottom: 0;
  background: rgba(0, 0, 0, 0.5);
  display: flex;
  align-items: center;
  justify-content: center;
  opacity: 0;
  transition: opacity 0.3s ease;
}

.screenshot-item:hover .screenshot-overlay {
  opacity: 1;
}

.zoom-icon {
  font-size: 48px;
  color: white;
}

.screenshot-placeholder,
.screenshot-error {
  position: absolute;
  top: 50%;
  left: 50%;
  transform: translate(-50%, -50%);
  display: flex;
  flex-direction: column;
  align-items: center;
  color: #999;
  font-size: 14px;
}

.screenshot-placeholder .el-icon,
.screenshot-error .el-icon {
  font-size: 32px;
  margin-bottom: 8px;
}

.screenshot-error {
  color: #f56c6c;
}

.screenshot-info {
  margin-top: 10px;
}

.screenshot-description {
  margin: 0 0 5px 0;
  font-size: 14px;
  font-weight: 500;
  color: #333;
  text-align: left;
}

.screenshot-meta {
  margin: 0 0 3px 0;
  font-size: 12px;
  color: #666;
  text-align: left;
}

.screenshot-time {
  margin: 0;
  font-size: 11px;
  color: #999;
  text-align: left;
}

.errors-container {
  padding: 10px;
  height: 100%;
  overflow-y: auto;
}

.error-item {
  background: #fff;
  border: 2px solid #f56c6c;
  border-radius: 8px;
  padding: 20px;
  margin-bottom: 15px;
}

.error-item:last-child {
  margin-bottom: 0;
}

.error-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 15px;
  padding-bottom: 15px;
  border-bottom: 1px solid #f5f5f5;
}

.error-header .el-tag {
  font-size: 14px;
  padding: 4px 11px;
  font-weight: 600;
  height: auto;
  line-height: normal;
  white-space: normal;
  border-radius: 4px;
  max-width: 100%;
}

.error-header .el-tag :deep(.el-tag__content) {
  display: inline-flex;
  align-items: center;
  flex-wrap: nowrap;
  gap: 4px;
  max-width: 100%;
}

.error-header .el-tag .error-message-content {
  display: inline-flex;
  align-items: center;
  flex-wrap: nowrap;
  gap: 4px;
  max-width: 100%;
  line-height: normal;
  vertical-align: middle;
}

.error-header .el-tag .el-icon {
  display: inline-flex;
  flex: 0 0 auto;
  margin: 0;
  align-self: center;
  vertical-align: middle;
  font-size: 14px;
  line-height: 1;
  cursor: default;
}

.error-header .el-tag .error-message-text {
  display: inline-block;
  flex: 0 1 auto;
  min-width: 0;
  line-height: normal;
  vertical-align: middle;
  overflow-wrap: anywhere;
}

.error-step {
  background: #fef0f0;
  color: #f56c6c;
  padding: 5px 12px;
  border-radius: 4px;
  font-weight: 600;
  font-size: 14px;
}

.error-meta {
  background: #f9f9f9;
  padding: 15px;
  border-radius: 6px;
  margin-bottom: 15px;
}

.meta-item {
  display: flex;
  align-items: flex-start;
  margin-bottom: 8px;
}

.meta-item:last-child {
  margin-bottom: 0;
}

.meta-label {
  font-weight: 600;
  color: #606266;
  min-width: 80px;
  margin-right: 10px;
}

.meta-value {
  color: #303133;
  flex: 1;
}

.error-details {
  background: #2d2d2d;
  border-radius: 6px;
  overflow: hidden;
}

.details-header {
  background: #1e1e1e;
  color: #fff;
  padding: 10px 15px;
  font-weight: 600;
  font-size: 14px;
  border-bottom: 1px solid #3d3d3d;
}

.details-content {
  color: #ff6b6b;
  padding: 15px;
  margin: 0;
  font-family: 'Courier New', Courier, monospace;
  font-size: 13px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-wrap: break-word;
  max-height: 400px;
  overflow-y: auto;
}

.details-content::-webkit-scrollbar {
  width: 6px;
}

.details-content::-webkit-scrollbar-track {
  background: #1e1e1e;
}

.details-content::-webkit-scrollbar-thumb {
  background: #555;
  border-radius: 3px;
}

.details-content::-webkit-scrollbar-thumb:hover {
  background: #777;
}

.no-selection {
  display: flex;
  align-items: center;
  justify-content: center;
  height: 100%;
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
</style>
