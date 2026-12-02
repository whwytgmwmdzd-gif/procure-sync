<template>
  <div class="login">
    <el-card class="login__card">
      <h1 class="login__title">采购协同管理系统</h1>
      <p class="login__subtitle">供应商 · 物料 · 申请 · 审批 · 订单 · 库存</p>

      <el-form ref="formRef" :model="form" :rules="rules" label-position="top" @submit.prevent>
        <el-form-item label="账号" prop="username">
          <el-input v-model="form.username" placeholder="请输入账号" />
        </el-form-item>
        <el-form-item label="密码" prop="password">
          <el-input v-model="form.password" type="password" show-password placeholder="请输入密码" />
        </el-form-item>
        <el-button type="primary" class="login__submit" :loading="loading" @click="handleSubmit">
          登录
        </el-button>
      </el-form>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import type { LoginRequestDto } from '@procure-sync/shared'
import { ElMessage, type FormInstance, type FormRules } from 'element-plus'
import { reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { authApi } from '@/api'
import { useUserStore } from '@/stores/user'

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()

/** 登录表单数据 */
const form = reactive<LoginRequestDto>({ username: '', password: '' })
/** 表单引用 */
const formRef = ref<FormInstance>()
/** 登录按钮加载状态 */
const loading = ref(false)
/** 表单校验规则 */
const rules: FormRules<LoginRequestDto> = {
  username: [{ required: true, message: '请输入账号', trigger: 'blur' }],
  password: [{ required: true, message: '请输入密码', trigger: 'blur' }]
}

/** 提交登录并保存会话 */
async function handleSubmit(): Promise<void> {
  if (!formRef.value) {
    return
  }

  const valid = await formRef.value.validate().catch(() => false)
  if (!valid) {
    return
  }

  loading.value = true
  try {
    const result = await authApi.login(form)
    userStore.setSession(result.accessToken, result.user)
    ElMessage.success('登录成功')
    const redirect = typeof route.query.redirect === 'string' ? route.query.redirect : '/dashboard'
    await router.replace(redirect)
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.login {
  display: flex;
  align-items: center;
  justify-content: center;
  height: 100%;
  background: linear-gradient(135deg, #1f2d3d 0%, #2b4a6f 100%);
}

.login__card {
  width: 380px;
  padding: 12px 8px;
}

.login__title {
  margin: 0 0 8px;
  font-size: 22px;
  text-align: center;
}

.login__subtitle {
  margin: 0 0 24px;
  color: #909399;
  font-size: 13px;
  text-align: center;
}

.login__submit {
  width: 100%;
  margin-top: 8px;
}
</style>
