import { createApp } from 'vue'
import { createPinia } from 'pinia'
import { ElLoading, ElMessage, ElMessageBox } from 'element-plus'
import axios from 'axios'
import { useUserStore } from '@/stores/user'
import i18n from './locales'

import App from './App.vue'
import router from './router'

// Axios 基础配置
axios.defaults.xsrfCookieName = 'csrftoken';
axios.defaults.xsrfHeaderName = 'X-CSRFToken';
axios.defaults.withCredentials = true; // 允许跨域带 Cookie

const app = createApp(App)

const pinia = createPinia()
app.use(pinia)

async function init() {
  // 应用样式与登录态恢复并行加载，路由和样式就绪后一次性替换骨架。
  const stylesReady = import('./assets/css/appStyles').catch(error => {
    console.error('加载应用样式失败:', error)
  })
  try {
    const userStore = useUserStore()
    await userStore.initAuth()
  } catch (error) {
    // 获取用户信息失败，说明未登录，无需处理
  }

  app.use(router)
  app.use(i18n)

  // 保留全局加载指令和命令式弹层的应用上下文，模板组件由构建插件按需引入。
  app.use(ElLoading)
  app.use(ElMessage)
  app.use(ElMessageBox)

  try {
    await router.isReady()
  } catch {
    // Vue Router 已报告导航错误，仍挂载应用以允许后续导航。
  }
  await stylesReady
  app.mount('#app')
}

init()

