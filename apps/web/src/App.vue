<template>
  <el-config-provider :locale="zhCn"><router-view /></el-config-provider>
  <!-- Vercel Web Analytics：部署到 Vercel 后采集页面访问量。 -->
  <Analytics />
  <AiAssistant
    v-if="userStore.isLoggedIn && !route.meta.public && route.name !== 'ai-chat'"
  />
</template>

<script setup lang="ts">
import { Analytics } from '@vercel/analytics/vue'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import { useRoute } from 'vue-router'

import AiAssistant from '@/components/ai-assistant.vue'
import { useUserStore } from '@/stores/user'

/** 登录与页面状态只控制浮层入口，不修改业务路由守卫。 */
const userStore = useUserStore()
/** 独立 AI 页面已展示完整对话，全局浮层需要排除该路由。 */
const route = useRoute()
</script>
