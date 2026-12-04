<template>
  <el-config-provider :locale="zhCn"><router-view /></el-config-provider>
  <AiAssistant v-if="userStore.isLoggedIn && !route.meta.public" />
</template>

<script setup lang="ts">
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import { useRoute } from 'vue-router'
import AiAssistant from '@/components/ai-assistant.vue'
import { useUserStore } from '@/stores/user'

/** 登录与页面状态只控制浮层入口，不修改业务路由守卫。 */
const userStore = useUserStore()
/** 公共页面隐藏助手，避免登录页占用视口。 */
const route = useRoute()
</script>
