<template>
  <div class="business-heading">
    <span class="business-heading__code" aria-hidden="true">{{ code }}</span>
    <div>
      <h1>{{ title }}</h1>
      <p>{{ description }}</p>
    </div>
  </div>
</template>

<script setup lang="ts">
/** 统一档案与采购阶段的标题层级，不接管各业务页的操作。 */
defineProps<{
  /** 档案缩写或采购流程阶段编号 */
  code: string
  /** 页面主标题，供读屏器和视觉导航共同使用 */
  title: string
  /** 当前页面可执行的业务操作 */
  description: string
}>()
</script>

<style scoped>
.business-heading { display: flex; align-items: center; gap: 14px; min-width: 0; }
.business-heading__code {
  display: grid; place-items: center; flex: 0 0 44px; height: 44px;
  border: 1px solid #cde6e0; border-radius: 11px; background: #e5f4ef; color: #225c55;
  font: 650 17px/1 ui-monospace, monospace;
}
h1 { margin: 0; color: #18344a; font-size: clamp(19px, 2vw, 24px); line-height: 1.35; }
p { margin: 4px 0 0; color: #556a79; font-size: 13px; line-height: 1.5; }
</style>
