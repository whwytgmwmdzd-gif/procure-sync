# Web 前端

Vue 3 + Vite + TypeScript + Element Plus。页面使用 `<script setup lang="ts">`，
业务接口统一封装在 `src/api/`，后台页面挂载在 `MainLayout` 下。

## 本地命令

```powershell
pnpm --filter web dev
pnpm --filter web lint      # vue-tsc --noEmit
pnpm --filter web build     # 类型检查 + Vite 生产构建
```

本地开发默认直接请求 `http://localhost:8000`，可在 `apps/web/.env` 设置
`VITE_AI_BASE_URL`；Compose 中 Nginx 将 `/api/ai/` 同源转发到 AI 容器。

## 知识库管理页

- 入口：后台侧边栏“知识管理 → 知识库管理”，路由 `/knowledge`。
- 访问权限：`knowledge:view` 或 `knowledge:manage`；管理员始终可见。
- 页面文件：`src/views/knowledge/KnowledgeManagementView.vue`。
- 请求封装：`src/api/knowledge.ts`，复用 `src/api/ai.ts` 的 AI 服务基地址与 Bearer 头。
- 功能：文档搜索、状态/部门筛选、分页、上传或在线新建、编辑生成新草稿版本、
  详情抽屉（正文、元数据、版本历史、切块预览、审计记录）、送审、审核通过/驳回、发布、归档、回滚与重建索引。
- 管理按钮仅在用户拥有 `knowledge:manage` 时显示；接口端仍由 FastAPI 转发令牌到 NestJS
  `/auth/session` 二次校验。人员管理页新增“所属部门”，用于知识库按部门控制可见范围。
- 页面沿用现有业务页头、Element Plus 表格/抽屉/弹窗与全局深浅主题变量，不改动其他业务页面布局。

状态机、检索级权限规则、迁移回滚与 API 清单见仓库根目录
`docs/kb-governance.md`。
