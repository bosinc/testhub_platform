import { defineConfig, normalizePath } from 'vite'
import vue from '@vitejs/plugin-vue'
import Components from 'unplugin-vue-components/vite'
import { ElementPlusResolver } from 'unplugin-vue-components/resolvers'
import { resolve } from 'path'

const appStylesEntry = normalizePath(resolve(__dirname, 'src/assets/css/appStyles.js'))

export default defineConfig({
  envDir: resolve(__dirname, '..'),
  plugins: [
    vue(),
    // 只为模板实际使用的 Element Plus 组件引入实现和样式。
    Components({
      dirs: [],
      dts: false,
      resolvers: [ElementPlusResolver({ importStyle: 'css', directives: false })],
    }),
    {
      name: 'preload-app-styles',
      transformIndexHtml: {
        order: 'post',
        handler(_, { bundle }) {
          if (!bundle) return
          const styleEntry = Object.values(bundle).find(chunk => chunk.type === 'chunk' && chunk.facadeModuleId === appStylesEntry)
          if (!styleEntry) return
          // 与入口脚本并行下载 CSS，但让浏览器先绘制 HTML 骨架。
          return [
            {
              tag: 'link',
              attrs: { rel: 'modulepreload', href: `/${styleEntry.fileName}`, crossorigin: true },
              injectTo: 'head',
            },
            ...Array.from(styleEntry.viteMetadata.importedCss, file => ({
              tag: 'link',
              attrs: { rel: 'preload', as: 'style', href: `/${file}`, crossorigin: true },
              injectTo: 'head',
            })),
          ]
        },
      },
    },
  ],
  resolve: {
    alias: {
      '@': resolve(__dirname, 'src'),
    },
  },
  css: {
    preprocessorOptions: {
      scss: {
        api: 'modern-compiler', // 使用现代 Sass API
        silenceDeprecations: ['legacy-js-api'], // 静默旧警告
      }
    }
  },
  optimizeDeps: {
    esbuildOptions: {
      target: 'es2022',
    },
    force: true,
    exclude: ['tree-sitter'],
  },
  build: {
    target: 'es2022',
    rollupOptions: {
      output: {
        // 框架和语言资源独立缓存，业务代码更新时可复用未变更的资源。
        manualChunks: {
          'vue-runtime': ['vue', 'vue-router', 'pinia', 'vue-i18n'],
          'messages-en': [resolve(__dirname, 'src/locales/lang/en/index.js')],
          'messages-zh-cn': [resolve(__dirname, 'src/locales/lang/zh-cn/index.js')],
        },
      },
    },
  },
  server: {
    port: 3000,
    host: '0.0.0.0',
    headers: {
      'Cache-Control': 'no-cache, no-store, must-revalidate',
      'Pragma': 'no-cache',
      'Expires': '0',
    },
    proxy: {
      '^/api/': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        secure: false,
      },
      '^/media/': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        secure: false,
      },
      '^/app-automation-templates/': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        secure: false,
      },
      '^/app-automation-reports/': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        secure: false,
      },
      '^/ws/': {
        target: 'ws://127.0.0.1:8000',
        ws: true,
        changeOrigin: true,
        configure: (proxy) => {
          proxy.on('error', () => {})
          proxy.on('proxyReqWs', (proxyReq, req, socket) => {
            socket.on('error', () => {})
          })
        },
      },
    },
  },
  assetsInclude: ['**/*.wasm'],
})
