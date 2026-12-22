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
  display: grid; place-items: center; flex: 0 0 46px; height: 46px;
  border: 1px solid var(--ps-line); border-radius: 12px;
  background: var(--ps-mint-soft);
  color: var(--ps-mint-strong);
  font: 650 17px/1 ui-monospace, monospace;
  letter-spacing: .02em;
  box-shadow: inset 0 1px 0 color-mix(in srgb, var(--ps-surface) 60%, transparent);
}
h1 { margin: 0; color: var(--ps-ink); font-size: clamp(20px, 2vw, 25px); line-height: 1.35; letter-spacing: -.015em; }
p { margin: 4px 0 0; color: var(--ps-muted); font-size: 13px; line-height: 1.6; }
</style>
