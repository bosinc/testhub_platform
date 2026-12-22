import EditorWorker from 'monaco-editor/esm/vs/editor/editor.worker?worker'
import JsonWorker from 'monaco-editor/esm/vs/language/json/json.worker?worker'
import 'monaco-editor/esm/vs/editor/browser/widget/codeEditor/editor.css'
import 'monaco-editor/esm/vs/base/browser/ui/codicons/codiconStyles'

// 编辑器共用这些语言和交互功能，首次打开编辑器时统一加载。
import 'monaco-editor/esm/vs/basic-languages/javascript/javascript.contribution'
import 'monaco-editor/esm/vs/basic-languages/python/python.contribution'
import 'monaco-editor/esm/vs/basic-languages/sql/sql.contribution'
import 'monaco-editor/esm/vs/language/json/monaco.contribution'
import 'monaco-editor/esm/vs/editor/contrib/clipboard/browser/clipboard'
import 'monaco-editor/esm/vs/editor/contrib/contextmenu/browser/contextmenu'
import 'monaco-editor/esm/vs/editor/contrib/find/browser/findController'
import 'monaco-editor/esm/vs/editor/contrib/folding/browser/folding'
import 'monaco-editor/esm/vs/editor/contrib/placeholderText/browser/placeholderText.contribution'
import 'monaco-editor/esm/vs/editor/contrib/suggest/browser/suggestController'

// JSON 使用专用语言服务，其余编辑器共用默认 worker。
globalThis.MonacoEnvironment = {
  getWorker(_moduleId, label) {
    if (label === 'json') {
      return new JsonWorker()
    }

    return new EditorWorker()
  },
}

export { editor, languages } from 'monaco-editor/esm/vs/editor/editor.api'
