<template>
  <main class="ai-workspace">
    <header class="ai-workspace__header">
      <router-link class="ai-workspace__brand" to="/" aria-label="返回采购协同中心">
        <span class="ai-workspace__mark" aria-hidden="true">
          <svg viewBox="0 0 32 32">
            <path d="M7.2 7.3h17.4a3.4 3.4 0 0 1 3.4 3.4v8.2a3.4 3.4 0 0 1-3.4 3.4h-8.1l-5.8 4.1.9-4.1H7.2a3.4 3.4 0 0 1-3.4-3.4v-8.2a3.4 3.4 0 0 1 3.4-3.4Z" />
            <path class="ai-workspace__glyph" d="M10.2 13h8.9M10.2 17h5.8" />
            <path class="ai-workspace__spark" d="m24.2 4 .7 1.9 1.9.7-1.9.7-.7 1.9-.7-1.9-1.9-.7 1.9-.7.7-1.9Z" />
          </svg>
        </span>
        <span>
          <strong>采购协同 AI</strong>
          <small>PROCURE SYNC / ASSISTANT</small>
        </span>
      </router-link>

      <div class="ai-workspace__actions">
        <span class="ai-workspace__user">{{ displayName }}</span>
        <button
          type="button"
          class="ai-workspace__icon-button"
          :aria-label="isDark ? '切换到浅色模式' : '切换到深色模式'"
          :title="isDark ? '切换到浅色模式' : '切换到深色模式'"
          @click="toggleTheme"
        >
          <svg v-if="isDark" viewBox="0 0 24 24" aria-hidden="true">
            <circle cx="12" cy="12" r="4" />
            <path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" />
          </svg>
          <svg v-else viewBox="0 0 24 24" aria-hidden="true">
            <path d="M20 15.5A8.5 8.5 0 0 1 8.5 4 8.5 8.5 0 1 0 20 15.5Z" />
          </svg>
        </button>
        <router-link class="ai-workspace__back" to="/">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m15 18-6-6 6-6" /></svg>
          返回业务系统
        </router-link>
      </div>
    </header>

    <section class="ai-workspace__body" aria-label="采购协同 AI 问答">
      <AiAssistant standalone />
    </section>
  </main>
</template>

<script setup lang="ts">
import { computed } from 'vue'

import AiAssistant from '@/components/ai-assistant.vue'
import { useTheme } from '@/composables/useTheme'
import { useUserStore } from '@/stores/user'

/** 独立页面沿用当前登录账号，聊天工具仍按该账号权限执行。 */
const userStore = useUserStore()
/** 明暗主题与业务系统保持一致，避免独立页面出现视觉割裂。 */
const { isDark, toggleTheme } = useTheme()
/** 顶栏仅展示当前登录人的显示名。 */
const displayName = computed(() => userStore.user?.displayName || '当前账号')
</script>

<style scoped>
.ai-workspace {
  display: flex;
  height: 100vh;
  height: 100dvh;
  min-height: 0;
  flex-direction: column;
  overflow: hidden;
  padding: 18px 22px 22px;
  background:
    radial-gradient(900px 420px at 94% -8%, rgba(83, 185, 164, .16), transparent 62%),
    radial-gradient(720px 380px at 2% 10%, rgba(62, 106, 166, .09), transparent 58%),
    var(--ps-canvas);
}

.ai-workspace__header {
  display: flex;
  width: min(1180px, 100%);
  flex: none;
  align-items: center;
  justify-content: space-between;
  gap: 18px;
  margin: 0 auto 14px;
}

.ai-workspace__brand {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 11px;
  color: var(--ps-ink);
}

.ai-workspace__mark {
  display: grid;
  width: 42px;
  height: 42px;
  flex: none;
  place-items: center;
  border-radius: 13px;
  background: var(--ps-surface);
  color: var(--ps-mint-strong);
  box-shadow: var(--ps-shadow-sm);
}

.ai-workspace__mark svg {
  width: 30px;
  height: 30px;
}

.ai-workspace__mark path:first-child {
  fill: var(--ps-mint-soft);
  stroke: var(--ps-mint-strong);
  stroke-width: 1.2;
}

.ai-workspace__glyph {
  fill: none;
  stroke: var(--ps-mint-strong);
  stroke-width: 1.8;
  stroke-linecap: round;
}

.ai-workspace__spark {
  fill: var(--ps-amber);
}

.ai-workspace__brand strong,
.ai-workspace__brand small {
  display: block;
}

.ai-workspace__brand strong {
  font-size: 16px;
  letter-spacing: .02em;
}

.ai-workspace__brand small {
  margin-top: 2px;
  color: var(--ps-muted);
  font: 600 9px/1.4 ui-monospace, monospace;
  letter-spacing: .14em;
}

.ai-workspace__actions {
  display: flex;
  flex: none;
  align-items: center;
  gap: 8px;
}

.ai-workspace__user {
  margin-right: 3px;
  color: var(--ps-muted);
  font-size: 12px;
}

.ai-workspace__icon-button,
.ai-workspace__back {
  display: inline-flex;
  height: 38px;
  align-items: center;
  justify-content: center;
  border: 1px solid var(--ps-line);
  border-radius: 11px;
  background: var(--ps-surface);
  color: var(--ps-muted);
  box-shadow: var(--ps-shadow-sm);
  cursor: pointer;
  transition: border-color .18s ease, color .18s ease, transform .18s ease;
}

.ai-workspace__icon-button {
  width: 38px;
  padding: 0;
}

.ai-workspace__back {
  gap: 5px;
  padding: 0 12px;
  font-size: 12px;
  font-weight: 600;
}

.ai-workspace__icon-button svg,
.ai-workspace__back svg {
  width: 18px;
  height: 18px;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.7;
  stroke-linecap: round;
  stroke-linejoin: round;
}

.ai-workspace__icon-button:hover,
.ai-workspace__back:hover {
  border-color: var(--ps-mint-strong);
  color: var(--ps-mint-strong);
}

.ai-workspace__body {
  display: flex;
  width: min(1180px, 100%);
  min-height: 0;
  flex: 1;
  justify-content: center;
  margin: 0 auto;
}

@media (max-width: 720px) {
  .ai-workspace {
    padding: 10px;
  }

  .ai-workspace__header {
    margin-bottom: 10px;
  }

  .ai-workspace__user,
  .ai-workspace__brand small {
    display: none;
  }

  .ai-workspace__mark {
    width: 38px;
    height: 38px;
    border-radius: 11px;
  }

  .ai-workspace__brand strong {
    font-size: 14px;
  }

  .ai-workspace__back {
    width: 38px;
    padding: 0;
    font-size: 0;
  }
}
</style>
