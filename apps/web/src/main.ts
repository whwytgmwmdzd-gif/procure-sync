import 'element-plus/dist/index.css'
import { createPinia } from 'pinia'
import { createApp } from 'vue'

import App from './App.vue'
import router from './router'
import './styles/main.css'

// 组件由构建插件按页面引入，避免登录首屏加载整套组件库。
const app = createApp(App)

app.use(createPinia())
app.use(router)

app.mount('#app')
