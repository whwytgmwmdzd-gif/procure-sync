import 'element-plus/dist/index.css'
import 'element-plus/theme-chalk/dark/css-vars.css'
import { isAxiosError } from 'axios'
import { createPinia } from 'pinia'
import { createApp } from 'vue'

import App from './App.vue'
import { initializeTheme } from './composables/useTheme'
import router from './router'
import './styles/main.css'

initializeTheme()

// 组件由构建插件按页面引入，避免登录首屏加载整套组件库。
const app = createApp(App)

app.use(createPinia())
app.use(router)

// 请求拦截器已经向用户展示接口错误，避免同一异常再作为未处理 Promise 写入控制台。
app.config.errorHandler = (error) => {
  if (isAxiosError(error)) return
  console.error(error)
}

app.mount('#app')
