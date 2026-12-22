import { graphic, init, use } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
// 使用各组件公开的注册入口，避免构建器遍历整套 charts 和 components 的导出。
import 'echarts/lib/chart/bar'
import 'echarts/lib/chart/line'
import 'echarts/lib/chart/pie'
import 'echarts/lib/component/grid'
import 'echarts/lib/component/legend'
import 'echarts/lib/component/tooltip'

use(CanvasRenderer)

export { graphic, init }
