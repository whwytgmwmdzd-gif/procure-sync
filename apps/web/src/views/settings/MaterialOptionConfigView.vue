<template>
  <el-card>
    <template #header>
      <div class="toolbar">
        <BusinessHeading
          code="CFG"
          title="物料选项配置"
          description="维护新建物料弹窗中规格型号、单位与分类的常用下拉选项。"
        />
        <el-button
          v-if="canEdit"
          type="primary"
          :loading="saving"
          :disabled="loading"
          @click="save"
        >
          保存配置
        </el-button>
      </div>
    </template>

    <el-alert
      class="config-tip"
      type="info"
      :closable="false"
      show-icon
      title="这里维护的是常用预设项；历史物料中使用过的规格、单位、分类仍会自动补充到新建物料下拉中。仅管理员可访问本页面。"
    />

    <div v-loading="loading" class="option-groups">
      <section v-for="group in groups" :key="group.key" class="option-group">
        <header class="option-group__head">
          <h2>{{ group.label }}</h2>
          <span class="option-group__count">{{ config[group.key].length }} 项</span>
        </header>
        <p class="option-group__hint">{{ group.hint }}</p>

        <div class="option-group__tags">
          <template v-if="config[group.key].length">
            <el-tag
              v-for="item in config[group.key]"
              :key="item"
              :closable="canEdit"
              type="info"
              :disable-transitions="true"
              @close="removeOption(group.key, item)"
            >
              {{ item }}
            </el-tag>
          </template>
          <span v-else class="option-group__empty">暂未配置常用项，仍可手动输入</span>
        </div>

        <div class="option-group__add">
          <el-input
            v-model="drafts[group.key]"
            :placeholder="group.placeholder"
            :aria-label="`添加${group.label}选项`"
            :disabled="!canEdit"
            @keyup.enter="addOption(group.key)"
          />
          <el-button :disabled="loading || !canEdit" @click="addOption(group.key)">添加</el-button>
        </div>
      </section>
    </div>
  </el-card>
</template>

<script setup lang="ts">
import type { MaterialOptionConfig } from '@procure-sync/shared'
import { ElMessage } from 'element-plus'
import { computed, onMounted, reactive, ref } from 'vue'

import { materialApi } from '@/api/procurement'
import BusinessHeading from '@/components/business-heading.vue'
import { useUserStore } from '@/stores/user'

/** 当前登录会话，用于控制配置编辑按钮 */
const userStore = useUserStore()
/** 当前账号是否拥有保存配置的权限 */
const canEdit = computed(() => userStore.can('settings:edit'))

/** 可选配置字段 */
type OptionKey = keyof MaterialOptionConfig

/** 页面展示的字段分组、说明与输入提示 */
const groups: Array<{ key: OptionKey; label: string; hint: string; placeholder: string }> = [
  {
    key: 'spec',
    label: '规格型号',
    hint: '新建物料时优先展示的常用规格，例如 46# 200L。',
    placeholder: '输入规格型号后按回车'
  },
  {
    key: 'unit',
    label: '单位',
    hint: '常用的计量单位，例如 件、套、米、桶。',
    placeholder: '输入单位后按回车'
  },
  {
    key: 'category',
    label: '分类',
    hint: '常用的物料分类，例如 油品、机械配件、电气材料。',
    placeholder: '输入分类后按回车'
  }
]

/** 当前正在编辑的预设配置 */
const config = reactive<MaterialOptionConfig>({ spec: [], unit: [], category: [] })
/** 各分组新增输入框的草稿文本 */
const drafts = reactive<Record<OptionKey, string>>({ spec: '', unit: '', category: '' })
/** 配置加载状态 */
const loading = ref(false)
/** 保存按钮加载状态 */
const saving = ref(false)

/** 加载服务端当前的下拉预设 */
async function loadConfig(): Promise<void> {
  loading.value = true
  try {
    const data = await materialApi.getOptions()
    config.spec = [...data.spec]
    config.unit = [...data.unit]
    config.category = [...data.category]
  } catch {
    // 请求拦截器已展示错误，保留空列表并允许管理员重新提交配置。
  } finally {
    loading.value = false
  }
}

/**
 * 添加一个预设项到指定分组
 * @param key 分组字段
 */
function addOption(key: OptionKey): void {
  const value = drafts[key].trim()
  if (!value) {
    ElMessage.warning('请输入要添加的选项内容')
    return
  }
  if (config[key].includes(value)) {
    ElMessage.warning(`该${groups.find((group) => group.key === key)?.label ?? '选项'}已存在`)
    return
  }
  config[key].push(value)
  drafts[key] = ''
}

/**
 * 从指定分组移除一个预设项
 * @param key 分组字段
 * @param value 待移除的选项文本
 */
function removeOption(key: OptionKey, value: string): void {
  config[key] = config[key].filter((item) => item !== value)
}

/** 保存全部预设到服务端 */
async function save(): Promise<void> {
  if (saving.value) return
  saving.value = true
  try {
    const saved = await materialApi.updateOptions({
      spec: [...config.spec],
      unit: [...config.unit],
      category: [...config.category]
    })
    config.spec = [...saved.spec]
    config.unit = [...saved.unit]
    config.category = [...saved.category]
    ElMessage.success('物料选项配置已保存')
  } catch {
    // 请求拦截器已展示服务端错误，保留当前编辑内容便于继续修改。
  } finally {
    saving.value = false
  }
}

onMounted(loadConfig)
</script>

<style scoped>
.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.config-tip {
  margin-bottom: 16px;
}

.option-groups {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 16px;
}

.option-group {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 16px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 12px;
  background: var(--el-bg-color);
}

.option-group__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.option-group__head h2 {
  margin: 0;
  font-size: 15px;
  color: var(--el-text-color-primary);
}

.option-group__count {
  padding: 1px 8px;
  border-radius: 999px;
  font-size: 12px;
  color: var(--el-color-primary);
  background: var(--el-color-primary-light-9);
}

.option-group__hint {
  margin: 0;
  font-size: 12px;
  line-height: 1.6;
  color: var(--el-text-color-secondary);
}

.option-group__tags {
  display: flex;
  flex-wrap: wrap;
  align-content: flex-start;
  gap: 8px;
  min-height: 64px;
  padding: 10px;
  border: 1px dashed var(--el-border-color);
  border-radius: 8px;
}

.option-group__empty {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.option-group__add {
  display: flex;
  gap: 8px;
}
</style>
