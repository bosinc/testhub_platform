<template>
  <div ref="containerRef" class="resizable-split-pane" :class="{ 'resize-second': resizeTarget === 'second', 'is-vertical': isVertical, 'single-pane': !showSecond }">
    <div class="split-pane-first" :style="firstPaneStyle">
      <slot name="first" />
    </div>

    <div
      v-if="showSecond"
      class="split-pane-divider"
      :class="{ 'is-dragging': dragging }"
      role="separator"
      :aria-orientation="isVertical ? 'horizontal' : 'vertical'"
      :aria-valuemin="effectiveMinSize"
      :aria-valuemax="effectiveMaxSize"
      :aria-valuenow="size"
      tabindex="0"
      @pointerdown="startDragging"
      @lostpointercapture="stopDragging"
      @keydown="handleKeydown"
    >
      <span class="split-pane-divider-handle" aria-hidden="true" />
    </div>

    <div v-if="showSecond" class="split-pane-second" :style="secondPaneStyle">
      <slot name="second" />
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps({
  modelValue: {
    type: Number,
    default: 300
  },
  // 默认仍为左右分栏；上下分栏复用相同的拖拽、键盘和尺寸约束。
  direction: {
    type: String,
    default: 'horizontal',
    validator: (value) => ['horizontal', 'vertical'].includes(value)
  },
  showSecond: {
    type: Boolean,
    default: true
  },
  defaultRatio: {
    type: Number,
    default: null
  },
  minSize: {
    type: Number,
    default: 220
  },
  maxSize: {
    type: Number,
    default: 560
  },
  // 按容器尺寸的比例放宽上限（0~1），maxSize 作为保底值；传 0 则只按固定的 maxSize 限制
  maxRatio: {
    type: Number,
    default: 0.4
  },
  secondMinSize: {
    type: Number,
    default: 320
  },
  firstMinSize: {
    type: Number,
    default: 320
  },
  resizeTarget: {
    type: String,
    default: 'first',
    validator: (value) => ['first', 'second'].includes(value)
  },
  storageKey: {
    type: String,
    default: ''
  },
  keyboardStep: {
    type: Number,
    default: 16
  }
})

const emit = defineEmits(['update:modelValue', 'resize-start', 'resize', 'resize-end'])

const containerRef = ref(null)
const isVertical = computed(() => props.direction === 'vertical')
const containerSize = ref(0)
const availableSize = computed(() => Math.max(0, containerSize.value - 8))
let resizeObserver
const size = ref(props.modelValue)
const dragging = ref(false)
const dragStartPosition = ref(0)
const dragStartSize = ref(0)

// 矮窗口中按比例缩小最小高度，避免两个面板加拖拽条超出容器。
const effectiveMinSize = computed(() => isVertical.value && containerSize.value
  ? Math.min(props.minSize, availableSize.value / 2)
  : props.minSize)

const effectiveMaxSize = computed(() => {
  const available = containerSize.value ? availableSize.value : Number.POSITIVE_INFINITY
  const otherMinSize = props.resizeTarget === 'first' ? props.secondMinSize : props.firstMinSize
  const otherMinimum = isVertical.value ? Math.min(otherMinSize, available / 2) : otherMinSize
  const ratioMaxSize = props.maxRatio > 0 && containerSize.value
    ? Math.round(containerSize.value * props.maxRatio)
    : 0
  const maxSize = Math.max(props.maxSize, ratioMaxSize)
  return Math.max(effectiveMinSize.value, Math.min(maxSize, available - otherMinimum))
})

const clampSize = (value) => Math.round(Math.max(effectiveMinSize.value, Math.min(effectiveMaxSize.value, value)))

const setSize = (value, persist = true) => {
  const nextSize = clampSize(value)
  size.value = nextSize
  emit('update:modelValue', nextSize)
  emit('resize', nextSize)
  if (persist && props.storageKey) {
    localStorage.setItem(props.storageKey, String(nextSize))
  }
}

const adjustSize = (delta) => setSize(size.value + delta)

function handleKeydown(event) {
  const decreaseKey = isVertical.value ? 'ArrowUp' : 'ArrowLeft'
  const increaseKey = isVertical.value ? 'ArrowDown' : 'ArrowRight'
  if (![decreaseKey, increaseKey, 'Home', 'End'].includes(event.key)) return
  event.preventDefault()
  if (event.key === 'Home') setSize(effectiveMinSize.value)
  else if (event.key === 'End') setSize(effectiveMaxSize.value)
  else adjustSize((event.key === decreaseKey ? -1 : 1) * (props.resizeTarget === 'first' ? 1 : -1) * props.keyboardStep)
}

const startDragging = (event) => {
  if (event.button !== 0) return
  event.preventDefault()
  dragging.value = true
  dragStartPosition.value = isVertical.value ? event.clientY : event.clientX
  dragStartSize.value = size.value
  event.currentTarget.setPointerCapture?.(event.pointerId)
  document.body.classList.add(isVertical.value ? 'is-resizing-split-pane-vertical' : 'is-resizing-split-pane')
  emit('resize-start', size.value)
}

const handlePointerMove = (event) => {
  if (!dragging.value) return
  const position = isVertical.value ? event.clientY : event.clientX
  const delta = position - dragStartPosition.value
  const nextSize = dragStartSize.value + (props.resizeTarget === 'first' ? delta : -delta)
  setSize(nextSize)
}

const stopDragging = () => {
  if (!dragging.value) return
  dragging.value = false
  document.body.classList.remove('is-resizing-split-pane', 'is-resizing-split-pane-vertical')
  emit('resize-end', size.value)
}

const restoreSize = () => {
  const savedSize = props.storageKey && Number(localStorage.getItem(props.storageKey))
  if (Number.isFinite(savedSize) && savedSize > 0) {
    size.value = clampSize(savedSize)
  } else {
    size.value = clampSize(props.defaultRatio == null ? props.modelValue : availableSize.value * props.defaultRatio)
  }
}

watch(() => props.modelValue, (value) => {
  if (!dragging.value && value !== size.value) size.value = clampSize(value)
})

watch([effectiveMinSize, effectiveMaxSize], () => {
  if (size.value > effectiveMaxSize.value || size.value < effectiveMinSize.value) setSize(size.value, false)
})

watch(() => props.showSecond, (visible) => {
  stopDragging()
  // 响应出现时重新按默认比例分配；仅更新响应数据不会打断用户已调整的高度。
  if (visible) restoreSize()
})

onMounted(() => {
  // 先量出容器尺寸再恢复，否则保存的尺寸可能被截回 maxSize。
  containerSize.value = (isVertical.value ? containerRef.value?.clientHeight : containerRef.value?.clientWidth) || 0
  restoreSize()
  resizeObserver = new ResizeObserver(([entry]) => {
    const nextSize = isVertical.value ? entry.contentRect.height : entry.contentRect.width
    const measuredFirstTime = !containerSize.value && nextSize > 0
    const ratio = availableSize.value > 0 ? size.value / availableSize.value : props.defaultRatio
    containerSize.value = nextSize
    // 挂载时容器不可见的情况，首次量到尺寸后再恢复一次。
    if (measuredFirstTime && !dragging.value) restoreSize()
    else if (props.defaultRatio != null && nextSize > 0 && !dragging.value) setSize(availableSize.value * ratio, false)
  })
  if (containerRef.value) resizeObserver.observe(containerRef.value)
  window.addEventListener('pointermove', handlePointerMove)
  window.addEventListener('pointerup', stopDragging)
  window.addEventListener('pointercancel', stopDragging)
})

onBeforeUnmount(() => {
  stopDragging()
  resizeObserver?.disconnect()
  window.removeEventListener('pointermove', handlePointerMove)
  window.removeEventListener('pointerup', stopDragging)
  window.removeEventListener('pointercancel', stopDragging)
})

const paneStyle = computed(() => ({ [isVertical.value ? 'height' : 'width']: `${size.value}px` }))
const firstPaneStyle = computed(() => props.showSecond && props.resizeTarget === 'first' ? paneStyle.value : {})
const secondPaneStyle = computed(() => props.resizeTarget === 'second' ? paneStyle.value : {})
</script>

<style scoped>
.resizable-split-pane {
  display: flex;
  width: 100%;
  height: 100%;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
}

.split-pane-first,
.split-pane-second {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
}

.split-pane-first > :deep(*),
.split-pane-second > :deep(*) {
  flex: 1 1 auto;
  min-width: 0;
  min-height: 0;
}

.split-pane-first {
  flex: 0 0 auto;
}

.split-pane-second {
  flex: 1 1 auto;
}

.resize-second > .split-pane-first,
.single-pane > .split-pane-first {
  flex: 1 1 auto;
}

.resize-second > .split-pane-second {
  flex: 0 0 auto;
}

.split-pane-divider {
  position: relative;
  z-index: 2;
  flex: 0 0 8px;
  display: flex;
  align-items: stretch;
  justify-content: center;
  cursor: ew-resize;
  touch-action: none;
  user-select: none;
  outline: none;
}

.split-pane-divider-handle {
  width: 1px;
  background: #e4e7ed;
  transition: width 0.15s, background-color 0.15s;
}

.split-pane-divider:hover .split-pane-divider-handle,
.split-pane-divider.is-dragging .split-pane-divider-handle {
  width: 2px;
  background: #409eff;
}

:global(body.is-resizing-split-pane) {
  cursor: ew-resize;
  user-select: none;
}

/* 上下分栏使用横向拖拽条，避免影响嵌套在外部的左右分栏。 */
.is-vertical { flex-direction: column; }
.is-vertical > .split-pane-divider { align-items: center; cursor: ns-resize; }
.is-vertical > .split-pane-divider > .split-pane-divider-handle { width: 100%; height: 1px; background: #e4e7ed; transition: height 0.15s, background-color 0.15s; }
/* 选中/拖拽态与竖向拖拽条一致：高亮为蓝色细线。 */
.is-vertical > .split-pane-divider:hover > .split-pane-divider-handle,
.is-vertical > .split-pane-divider.is-dragging > .split-pane-divider-handle { height: 2px; background: #409eff; }
:global(body.is-resizing-split-pane-vertical) { cursor: ns-resize; user-select: none; }
</style>
