<template>
  <el-card>
    <template #header>{{ title }}</template>
    <el-empty :description="`${title}模块待实现`" />
  </el-card>
</template>

<script setup lang="ts">
/** 通用占位页面属性 */
defineProps<{
  /** 页面标题 */
  title: string
}>()
</script>
