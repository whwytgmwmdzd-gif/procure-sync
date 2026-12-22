<template>
  <main class="login">
    <div class="login__shell">
      <aside class="overview" aria-label="采购流程概览">
        <div class="brand">
          <span class="brand__mark" aria-hidden="true"><el-icon><Box /></el-icon></span>
          <div><strong>采购协同管理系统</strong><small lang="en">PROCURE SYNC</small></div>
        </div>
        <div class="overview__intro">
          <h2>从采购申请，<br /><span>到入库结算。</span></h2>
          <p>在一个工作台跟进每张采购单。</p>
        </div>
        <svg class="blueprint" viewBox="0 0 480 166" fill="none" aria-hidden="true" focusable="false">
          <defs>
            <g id="login-parcel" stroke-linejoin="round" stroke-width="1.4">
              <path d="m0 22 42-21 42 21-42 21Z" fill="#427394" stroke="#a6d7e3" />
              <path d="m0 22 42 21v42L0 64Z" fill="#224566" stroke="#8ec2d5" />
              <path d="m42 43 42-21v42L42 85Z" fill="#305c7e" stroke="#8ec2d5" />
              <path d="m19 12 44 21v12l-8 4V37L12 16Z" fill="#9adbd7" />
              <path d="m7 55 11 5.5m-11-1 7 3.5" stroke="#9dc4d7" />
            </g>
          </defs>
          <g stroke="#6695ad" opacity=".32">
            <path d="m13 101 119 60 96-48 83 41 155-78M16 73l180 90m-135-113 188 94M111 48l200 100M174 49l187 93M243 50l171 86M31 134l125-62m-66 90 153-77m-83 78 179-90m-87 78 156-78" />
          </g>
          <path d="m33 124 63 31 67-34 63 32 68-34 41 21 105-53" stroke="#70decb" stroke-width="2" stroke-dasharray="5 5" />
          <g fill="#97f0d9"><circle cx="33" cy="124" r="4"/><circle cx="440" cy="87" r="4"/></g>
          <use href="#login-parcel" transform="translate(66 76) scale(.78)" />
          <use href="#login-parcel" transform="translate(224 48)" />
          <use href="#login-parcel" transform="translate(266 69)" />
          <use href="#login-parcel" transform="translate(266 26)" />
          <use href="#login-parcel" transform="translate(367 46) scale(.65)" />
        </svg>
        <ol class="flow" aria-label="采购主要环节">
          <li><small>01</small>申请审批</li>
          <li><small>02</small>询价下单</li>
          <li><small>03</small>入库结算</li>
        </ol>
      </aside>
      <section class="login__panel" aria-labelledby="login-heading">
        <div class="login__content">
          <p class="eyebrow" lang="en">WORKSPACE LOGIN</p>
          <h1 id="login-heading">登录工作台</h1>
          <p class="login__subtitle">请输入你的企业账号和密码。</p>
      <el-form ref="formRef" :model="form" :rules="rules" label-position="top" @submit.prevent="handleSubmit">
        <el-form-item label="账号" prop="username">
          <el-input v-model="form.username" name="username" autocomplete="username" :prefix-icon="User" placeholder="请输入账号" size="large" />
        </el-form-item>
        <el-form-item label="密码" prop="password">
          <el-input v-model="form.password" name="password" autocomplete="current-password" :prefix-icon="Lock" type="password" show-password placeholder="请输入密码" size="large" />
        </el-form-item>
        <el-button type="primary" native-type="submit" class="login__submit" size="large" :loading="loading">
          登录系统 <el-icon v-if="!loading" class="login__arrow" aria-hidden="true"><Right /></el-icon>
        </el-button>
      </el-form>

      <a
        class="login__ai"
        href="http://110.42.61.139:5678"
        target="_blank"
        rel="noopener noreferrer"
        aria-label="打开 n8n 查看采购助手工作流"
      >
        <span class="login__ai-mark" aria-hidden="true">
          <svg viewBox="0 0 24 24">
            <path d="M5 6.5h11a2.5 2.5 0 0 1 2.5 2.5v5a2.5 2.5 0 0 1-2.5 2.5h-6l-4 2.7.7-2.7H5A2.5 2.5 0 0 1 2.5 14V9A2.5 2.5 0 0 1 5 6.5Z" />
            <path d="M7.2 11h6.4M7.2 13.6h4" />
            <path class="login__ai-spark" d="m19.1 3 .5 1.4 1.4.5-1.4.5-.5 1.4-.5-1.4-1.4-.5 1.4-.5.5-1.4Z" />
          </svg>
        </span>
        <span>
          <strong>n8n 工作流</strong>
          <small>查看采购助手演示与执行记录</small>
        </span>
        <el-icon aria-hidden="true"><Right /></el-icon>
      </a>

          <p class="login__footer"><el-icon aria-hidden="true"><InfoFilled /></el-icon>如需开通账号，请联系管理员。</p>
        </div>
      </section>
    </div>
  </main>
</template>

<script setup lang="ts">
import type { LoginRequestDto } from '@procure-sync/shared'
import { Box, InfoFilled, Lock, Right, User } from '@element-plus/icons-vue'
import { isAxiosError } from 'axios'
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

/** 登录并跳转到指定页面。 */
async function loginTo(): Promise<void> {
  if (!formRef.value) {
    return
  }
  if (loading.value) return

  const valid = await formRef.value.validate().catch(() => false)
  if (!valid) {
    return
  }

  loading.value = true
  try {
    const result = await authApi.login(form)
    userStore.setSession(result.accessToken, result.user)
    ElMessage.success('登录成功')
    const redirect = typeof route.query.redirect === 'string' ? route.query.redirect : '/'
    await router.replace(redirect)
  } catch (error) {
    // 请求拦截器已提示登录失败，避免异常冒泡时 Vue 将密码表单写入开发控制台。
    if (!isAxiosError(error)) throw error
  } finally {
    loading.value = false
  }
}

/** 业务系统登录入口。 */
async function handleSubmit(): Promise<void> {
  await loginTo()
}
</script>

<style scoped>
.login {
  display: grid;
  place-items: center;
  min-height: 100%;
  min-height: 100svh;
  padding: clamp(20px, 5vw, 76px);
  background: radial-gradient(ellipse at 10% 18%, #e3efef, transparent 58%), #edf1f6;
}
.login__shell {
  width: min(1080px, 100%);
  display: grid;
  grid-template-columns: minmax(0, 1.08fr) minmax(0, 1fr);
  overflow: hidden;
  border: 1px solid #d8e1e9;
  border-radius: 22px;
  background: #fff;
  box-shadow: 0 24px 72px -32px #223c5a59;
}
.overview {
  padding: clamp(30px, 4vw, 56px);
  color: #f3f8ff;
  background-color: #16334e;
  background-image: linear-gradient(#a3d7e709 1px, transparent 1px), linear-gradient(90deg, #a3d7e709 1px, transparent 1px), linear-gradient(145deg, #142b43, #17425b);
  background-size: 28px 28px, 28px 28px, auto;
}
.brand, .brand__mark, .login__footer { display: flex; align-items: center; }
.brand { gap: 12px; }
.brand__mark {
  justify-content: center; width: 42px; height: 42px; border-radius: 12px;
  background: #a0edda; color: #173e51; font-size: 26px;
}
.brand strong { display: block; font-size: 17px; letter-spacing: .04em; }
.brand small, .eyebrow, .flow small { font: 600 11px/1.5 ui-monospace, monospace; letter-spacing: .12em; }
.brand small { color: #b3d1df; }
.overview__intro { margin-top: clamp(40px, 5vw, 72px); }
.overview__intro h2 { margin: 0; font-size: clamp(34px, 3.55vw, 50px); line-height: 1.25; letter-spacing: -.035em; }
.overview__intro h2 span { color: #a0edda; }
.overview__intro p { margin: 14px 0 0; color: #c1d7e4; font-size: 15px; }
.blueprint { display: block; width: 100%; margin: 25px 0 18px; }
.flow { display: flex; justify-content: space-between; gap: 8px; margin: 0; padding: 14px 0 0; list-style: none; border-top: 1px solid #ffffff29; }
.flow li { font-size: 13px; white-space: nowrap; }
.flow small { margin-right: 7px; color: #a0edda; }
.login__panel { display: grid; place-items: center; padding: clamp(32px, 5vw, 68px); }
.login__content { width: min(100%, 348px); }
.eyebrow { display: flex; align-items: center; gap: 9px; margin: 0 0 12px; color: #406882; }
.eyebrow::before { content: ''; width: 24px; height: 2px; background: #2f8f83; }
.login h1 { margin: 0; color: #182f48; font-size: clamp(28px, 2.7vw, 36px); line-height: 1.3; }
.login__subtitle { margin: 10px 0 32px; color: #586b7c; font-size: 14px; }
.login :deep(.el-form-item) { margin-bottom: 24px; }
.login :deep(.el-form-item__label) { color: #2c4255; font-weight: 600; }
.login :deep(.el-input__wrapper) { min-height: 46px; border-radius: 9px; background-color: #fbfcfd; }
.login :deep(.el-input__wrapper.is-focus) { background-color: #fff; box-shadow: 0 0 0 1px #2455a5 inset, 0 0 0 3px #2455a521; }
.login__submit {
    width: 100%; height: 46px;
    box-shadow: 0 10px 22px -12px var(--ps-button-primary-shadow);
  transition: box-shadow .18s ease, transform .18s ease;
}
  .login__submit:hover { box-shadow: 0 14px 26px -12px var(--ps-button-primary-shadow); }
.login__arrow { margin-left: 8px; }
.login__ai {
  display: flex; width: 100%; align-items: center; gap: 11px; margin-top: 12px; padding: 10px 12px;
  border: 1px solid #d8e3e8; border-radius: 9px; background: #f8fbfa; color: #405566; text-align: left;
  text-decoration: none;
  cursor: pointer; transition: border-color .18s ease, background-color .18s ease, transform .18s ease;
}
.login__ai:hover { border-color: #83bfb4; background: #f2faf8; }
.login__ai-mark { display: grid; width: 34px; height: 34px; flex: none; place-items: center; border-radius: 9px; background: #e4f5f0; color: #278878; }
.login__ai-mark svg { width: 24px; height: 24px; fill: none; stroke: currentColor; stroke-width: 1.45; stroke-linecap: round; stroke-linejoin: round; }
.login__ai-mark .login__ai-spark { fill: #d98b2b; stroke: none; }
.login__ai > span:nth-child(2) { display: flex; min-width: 0; flex: 1; flex-direction: column; }
.login__ai strong { color: #26465a; font-size: 13px; }
.login__ai small { color: #718392; font-size: 11px; }
.login__ai > .el-icon { color: #7493a5; }
.login__footer { gap: 7px; margin: 26px 0 0; padding-top: 20px; border-top: 1px solid #e1e8ee; color: #607587; font-size: 13px; }
:global(html[data-theme='dark'] .login) {
  background: radial-gradient(ellipse at 10% 18%, #173039, transparent 58%), var(--ps-canvas);
}
:global(html[data-theme='dark'] .login__shell) { border-color: var(--ps-line); background: var(--ps-surface); box-shadow: var(--ps-shadow-lg); }
:global(html[data-theme='dark'] .login__panel) { background: var(--ps-surface); }
:global(html[data-theme='dark'] .login h1) { color: var(--ps-ink); }
:global(html[data-theme='dark'] .login__subtitle),
:global(html[data-theme='dark'] .login__footer) { color: var(--ps-muted); }
:global(html[data-theme='dark'] .login__footer) { border-top-color: var(--ps-line); }
:global(html[data-theme='dark'] .login__ai) { border-color: var(--ps-line); background: var(--ps-surface-soft); color: var(--ps-text); }
:global(html[data-theme='dark'] .login__ai:hover) { border-color: var(--ps-mint-strong); background: var(--ps-surface-muted); }
:global(html[data-theme='dark'] .login__ai-mark) { background: var(--ps-mint-soft); color: var(--ps-mint-strong); }
:global(html[data-theme='dark'] .login__ai strong) { color: var(--ps-ink); }
:global(html[data-theme='dark'] .login__ai small),
:global(html[data-theme='dark'] .login__ai > .el-icon) { color: var(--ps-muted); }
:global(html[data-theme='dark'] .login .el-form-item__label) { color: var(--ps-text); }
@media (max-width: 760px) {
  .login { padding: 16px; }
  .login__shell { max-width: 440px; grid-template-columns: minmax(0, 1fr); border-radius: 17px; }
  .overview { padding: 21px 26px; }
  .overview__intro, .blueprint, .flow { display: none; }
  .login__panel { padding: 32px clamp(20px, 5vw, 32px); }
  .login__subtitle { margin-bottom: 24px; }
}
</style>
