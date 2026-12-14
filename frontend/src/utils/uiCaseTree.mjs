// 树组件拖拽会直接修改传入数组；显示树必须与服务端数据分离，失败才能可靠恢复。
export function cloneCaseTree(nodes) {
  return nodes.map(node => ({
    ...node,
    ...(node.children ? { children: cloneCaseTree(node.children) } : {})
  }))
}

export function canDropCaseTreeNode(source, target, position, containerType = 'folder') {
  if (!source || !target || source.key === target.key) return false
  if (position === 'inner' && target.type !== containerType) return false
  // 拖到后代的前后也会造成循环，不能只限制“移入目录”。
  const pending = [...(source.children || [])]
  while (pending.length) {
    const node = pending.pop()
    if (node.key === target.key) return false
    pending.push(...(node.children || []))
  }
  return ['prev', 'next', 'before', 'after', 'inner'].includes(position)
}

export function applyCaseTreeMove(tree, result) {
  const copy = cloneCaseTree(tree)
  let moved
  let destination = result.parent === null ? copy : null
  const pending = [copy]
  while (pending.length) {
    const siblings = pending.pop()
    for (let index = siblings.length - 1; index >= 0; index -= 1) {
      const node = siblings[index]
      if (node.key === result.key) {
        moved = siblings.splice(index, 1)[0]
        continue
      }
      if (node.type === 'folder' && node.id === result.parent) destination = node.children
      if (node.children) pending.push(node.children)
    }
  }
  // 并发移动可能返回本地尚未加载的父目录；刷新前保留原树，不能把源节点直接丢掉。
  if (!moved || !destination) return cloneCaseTree(tree)
  moved[moved.type === 'folder' ? 'parent' : 'folder'] = result.parent
  destination.splice(result.sort_order, 0, moved)
  return copy
}
