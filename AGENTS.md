# AGENTS.md

本文件约定本仓库的协作规范，所有参与者（人类与 AI）都应遵守。

## 注释规范

- 注释统一使用中文，保持简洁、准确，说明“为什么”而不是重复代码字面意思。
- 所有新增的方法、函数、组件、接口字段、数据属性必须补充注释。
- 公共类型与 DTO 字段使用文档注释，便于编辑器悬停查看。
- 避免无意义注释（如 `// 设置值`），避免大段被注释掉的死代码。

## 目录约定

```
apps/web            Vue 3 前端（页面、路由、状态、请求封装）
apps/api            NestJS 后端（模块、控制器、服务、Prisma）
apps/api/prisma     数据库 schema 与迁移脚本
packages/shared     前后端共享的 DTO 类型（仅类型，不含运行时代码）
```

- 前端页面放在 `apps/web/src/views/<模块>/`，路由集中在 `apps/web/src/router/index.ts`。
- 前端请求统一走 `apps/web/src/api`，不要在组件里直接创建 Axios 实例。
- 后端按业务域拆分模块，每个模块包含 `controller`、`service`、`dto`。
- 后端所有接口统一使用 `/api` 前缀；数据库表名使用 snake_case。
- 跨端共享的数据结构优先放到 `packages/shared`，不要在前后端各写一份。

## 编码约定

### AI 服务约定

- `apps/ai` 使用 Python 3.11+、FastAPI 与 Pydantic v2，依赖维护在 `pyproject.toml`；提交信息沿用现有中文规范。
- `app/routers` 只处理路由与校验，`app/services` 负责模型、文档与业务 HTTP 调用，`app/db` 只访问 `ai` schema，`app/schemas` 存放 Pydantic 契约；测试位于 `tests`。
- Python 新增类、函数、方法和数据属性均补充简洁中文注释；接口字段使用 `Field(description=...)` 说明用途。
- AI 业务数据只能通过 `apps/api` HTTP 获取，不得直接读写 public 业务表；未来工具须转发当前用户凭据，由业务服务检查权限。
- 向量维度、模型与提供方必须一致；哈希向量只用于开发，配置真实提供方后不得静默降级；AI 建表由 `python -m app.db.init` 执行，不加入 Prisma 迁移。
- 不提交 `.env`、`.venv`、`__pycache__` 与本地模型密钥；验证至少运行 `ruff check apps/ai` 和 AI 测试。

- 前端使用 Vue 3 `<script setup lang="ts">` + Composition API。
- 后端使用 NestJS 依赖注入，业务逻辑放在 service，controller 只做参数与路由。
- 文件与目录使用 kebab-case，类使用 PascalCase，变量与函数使用 camelCase。
- 终端与文件统一使用 UTF-8 编码，避免中文注释乱码。

## 提交信息格式

提交信息统一使用 `type: 中文描述`，type 取以下值：

| type | 说明 |
| --- | --- |
| feat | 新功能 |
| fix | 缺陷修复 |
| refactor | 重构 |
| chore | 构建、依赖、配置等杂项 |
| docs | 文档 |
| test | 测试 |
| style | 格式调整（不影响逻辑） |

示例：`feat: 新增供应商列表接口`、`chore: 初始化前后端骨架`。

## 模块开发记录

每完成一个模块，必须在本节追加三行记录，缺一不可：

1. `任务拆分：` 说明该模块如何拆成可验证的小步骤。
2. `AI 生成：` 说明 AI 实际产出的文件、代码或配置。
3. `审查修改：` 说明人工/AI 复核了什么、发现并修正了哪些问题。

记录要求：

- 只记录已完成并通过构建/校验的模块，未验证的内容标注“待验证”。
- 记录要写真实结果，不写“已完成”之类的空话。
- 模块顺序与开发顺序保持一致，便于回溯。

### 记录模板

```
### <模块名称>
- 任务拆分：
- AI 生成：
- 审查修改：
```

### 工作区与共享类型
- 任务拆分：先确定 pnpm workspace 边界，再定义前后端共享 DTO，最后补根级脚本。
- AI 生成：`package.json`、`pnpm-workspace.yaml`、`.npmrc`、`tsconfig.base.json` 与 `packages/shared` 类型文件。
- 审查修改：pnpm 11 默认拦截依赖构建脚本，改为在 `pnpm-workspace.yaml` 中用 `allowBuilds` 显式放行 Prisma、NestJS 与 esbuild。

### Web 前端骨架
- 任务拆分：按路由、布局、请求封装、状态管理、占位页面五层拆分，最后做类型检查与生产构建。
- AI 生成：Vite 配置、登录页、主布局、404、7 个业务占位页、Axios 拦截器与 Pinia 用户状态。
- 审查修改：发现请求封装漏导入 `ElMessage`，已改为显式导入；构建通过，Element Plus 全量引入导致主包约 948 kB，暂作为骨架接受。

### API 基础与健康检查
- 任务拆分：先装配 ConfigModule 与 PrismaModule，再实现健康检查，最后接入全局 `/api` 前缀与参数校验。
- AI 生成：`main.ts`、`app.module.ts`、`PrismaService`、`HealthController` 与 `HealthService`。
- 审查修改：Prisma 不在启动时强制连接，避免数据库不可用导致进程崩溃；健康检查改为返回 `degraded/down`，实测数据库正常时返回 `ok/up`。

### 认证 auth
- 任务拆分：先保留登录路由与 DTO，再接入数据库用户查询、bcrypt 密码校验与初始管理员种子，最后联调前端登录。
- AI 生成：`auth.service.ts` 的数据库校验逻辑、`prisma/seed.ts`、`ADMIN_*` 环境变量与前端真实登录调用。
- 审查修改：前端响应封装原先只支持 `{ code, data }`，补充原始数据兼容；种子使用 upsert，已存在的管理员不重置密码，避免重复启动覆盖密码。

### 用户 users
- 任务拆分：按列表、详情、创建三个路由占位，服务只返回空分页或占位对象。
- AI 生成：用户控制器、服务、创建 DTO 与模块声明，DTO 使用 class-validator 校验。
- 审查修改：保持返回结构与共享 `UserDto`、`PageResult` 一致；详情路由抛出“待实现”，避免返回假数据。

### 供应商 suppliers
- 任务拆分：按档案列表、详情、创建拆分，字段覆盖编码、名称、联系人、联系方式与状态。
- AI 生成：供应商控制器、服务、创建 DTO 与模块声明。
- 审查修改：邮箱字段增加格式校验，状态限制为 `enabled/disabled`，启动日志确认路由已注册。

### 物料 materials
- 任务拆分：按主数据列表、详情、创建拆分，补充规格、单位、分类与安全库存字段。
- AI 生成：物料控制器、服务、创建 DTO 与模块声明。
- 审查修改：安全库存限制为非负数，返回结构与共享 `MaterialDto` 对齐，暂不写入数据库。

### 采购申请 purchase-requests
- 任务拆分：拆成申请主体与明细两层 DTO，再提供列表、详情、创建路由。
- AI 生成：嵌套明细 DTO、申请控制器、服务与模块声明，启用 `ValidateNested` 校验。
- 审查修改：创建结果固定为 `draft` 且金额为 0，明确未计算明细金额、未生成真实单号。

### 审批 approvals
- 任务拆分：只保留待办列表与创建审批记录两个路由。
- AI 生成：审批控制器、服务、创建 DTO 与模块声明。
- 审查修改：审批动作与步骤增加基础校验，创建结果仅为占位记录，未联动采购申请状态。

### 订单 orders
- 任务拆分：按订单列表、详情、创建拆分，保留供应商与采购申请关联字段。
- AI 生成：订单控制器、服务、创建 DTO 与模块声明。
- 审查修改：订单号与金额使用固定占位值，避免让调用方误以为已完成金额计算或单号生成。

### 库存 inventory
- 任务拆分：只保留库存流水查询与创建两个路由，暂不做结存计算。
- AI 生成：库存控制器、服务、流水 DTO 与模块声明，流水类型限制为 `IN/OUT/ADJUST`。
- 审查修改：接口路径统一为 `/api/inventory/movements`，创建结果仅回显入参，未写入 `stock_movements` 表。

### 采购流程 7 阶段
- 任务拆分：按物料申请→询价→报价→订单→入库→发票→付款拆成 7 个状态节点，再分别补数据模型、接口、页面按钮与端到端验证。
- AI 生成：`rfqs`、`quotations`、`purchase_orders`、`purchase_invoices`、`payments` 表与迁移，对应 NestJS 模块，以及前端 7 个阶段页面、工作台流程卡片和菜单路由。
- 审查修改：实测完整链路发现并修复订单 JSON 类型、种子脚本提前 return 导致示例数据不生成、容器内 `ts-node` 路径等问题；最终接口链路跑通，订单/发票/付款状态均为 `paid`。

### Prisma 与 Docker 交付
- 任务拆分：先生成 Prisma schema，再用 `migrate diff` 产出初始 SQL，最后补 Compose、Dockerfile、Nginx 与文档。
- AI 生成：8 张表的 schema 与迁移、`docker-compose.yml`、前后端 Dockerfile、`nginx.conf`、`.env.example`、README 与 AGENTS。
- 审查修改：迁移文件首次写入带 BOM 导致 PostgreSQL 报错，已去掉 BOM 并实测 8 张表创建成功；补 `.dockerignore`，运行阶段改用 `node_modules/.bin/prisma`；镜像是构建因 Docker Hub 认证超时未完成，Compose 配置校验已通过。

### 采购申请明细导入
- 任务拆分：先在新建申请弹窗补模板下载与文件选择入口，再按物料编码解析多行明细，最后做字段校验、错误反馈与构建验证。
- AI 生成：`purchase-request-import.ts` 模板生成/Excel 解析工具、`xlsx` 前端依赖，以及采购申请弹窗的“下载模板 / 导入明细”交互和备注列。
- 审查修改：模板增加“填写说明”和“物料参考”工作表；导入改为整批校验、失败不覆盖原明细；运行时生成模板并回读两条明细验证通过，`vue-tsc` 与 Vite 生产构建通过。

### 飞书通知模块
- 任务拆分：先封装独立通知模块与配置化 webhook，再接入采购申请提交/通过/驳回三个事件，最后验证失败降级不影响主流程。
- AI 生成：`notification.module.ts`、`notification.service.ts`、飞书 interactive 卡片载荷、`.env.example` 与 Compose 环境变量透传。
- 审查修改：通知改为 fire-and-forget，webhook 未配置直接跳过；3 秒超时与异常捕获只记日志，审批事务不依赖第三方响应；后端 `nest build` 通过。

### 审批中心与工作台统计
- 任务拆分：先把审批待办/记录从占位改为真实查询，再新增工作台聚合接口，最后替换前端占位页与首页统计卡片。
- AI 生成：`dashboard` 模块、`approvals` 真实查询与落库、`ApprovalCenterView.vue`、图表化 `DashboardView.vue` 与前端 API 类型。
- 审查修改：工作台由 7 个并发列表请求改为 1 个聚合请求；趋势按本地时区补零；`vue-tsc` 与 Vite 生产构建通过。

### 界面样式统一
- 任务拆分：先抽全局主题变量，再改造侧边栏与登录页，最后统一卡片、表格和状态标签视觉。
- AI 生成：`main.css` 主题覆盖、可收起分组侧边栏、登录页渐变背景、工作台状态分布环形图与趋势柱状图。
- 审查修改：`Receipt`/`Warehouse` 图标不存在，改为 `Tickets`/`House`；新增 `@element-plus/icons-vue` 显式依赖并离线安装；前端构建通过。

### 飞书机器人签名校验
- 任务拆分：先确认飞书签名算法，再在 webhook 请求中补充时间戳与签名，最后补配置样例、Compose 透传和响应业务码日志。
- AI 生成：`FEISHU_SIGN_SECRET` 环境变量、HMAC-SHA256 签名方法、飞书新旧响应码兼容处理，以及 README 配置与使用说明。
- 审查修改：确认飞书签名失败可能返回 HTTP 200，因此日志同时检查响应体业务码；签名密钥仅从环境变量读取，未写入仓库；Nest 编译、TypeScript 检查、Compose 校验与本地模拟 webhook 签名验证通过，完整 Prisma 生成因运行中的 API 锁定引擎文件未重跑。

### 采购申请明细字段标识
- 任务拆分：先定位数量与预计单价输入框缺少标签的问题，再补字段标题和金额计算公式，最后执行前端类型检查与构建。
- AI 生成：采购申请弹窗的数量、预计单价、备注字段标签，以及明细区域“预计金额 = 数量 × 预计单价”提示。
- 审查修改：输入框改为字段容器纵向排列，删除按钮对齐输入框底部；`vue-tsc` 与 Vite 生产构建通过。

### 采购审批与财务流程完善
- 任务拆分：完善双角色单级审批体验，校验询价与报价状态，补齐订单入库幂等和发票/付款余额控制，最后核对全页面和构建结果。
- AI 生成：登录会话说明及可选审批员配置文档；审批待办体验、主数据搜索、逐询价比价、移动表格、发票与部分付款余额，以及后端采购状态、金额和并发约束。
- 审查修改：真实数据库验证禁止自审、驳回重提、并发审批及入库只成功一次；100 元订单分开 40/60 元两张发票，部分付款、超额拒绝和最终结清均通过。临时审批员登录后实测 11 个业务路由在桌面及 390 像素视口加载，修正缩窄时侧栏未收起；审批弹窗空白意见不可驳回。前后端生产构建和 Compose 配置校验通过；移动端修改重提尚未单独操作验收。

### 登录页视觉升级
- 任务拆分：保留登录处理逻辑，重排桌面表单与采购流程概览，再核对窄屏布局及必填提示。
- AI 生成：在 `LoginView.vue` 中绘制仓储包裹示意图，调整登录布局、字段图标与自动填充属性；窄屏保留品牌栏和表单。
- 审查修改：检查 1280、390、320 像素视口均无横向溢出，后两种宽度下无需滚动即可看到登录按钮；空表单提交显示账号和密码两条提示。前端类型检查和生产构建通过，本轮未使用真实凭据复测登录。

### 登录后业务页面与手机导航
- 任务拆分：核对工作台、审批中心、基础档案及采购七阶段的入口，统一页面标题与操作区，再检查宽表格和多行申请弹窗。
- AI 生成：桌面侧栏和手机菜单共用角色导航，列表页共用业务页头。工作台增加角色入口和键盘可访问的流程链接，审批摘要突出单号、申请人与金额。
- 审查修改：以管理员会话在 1280 和 390 像素下检查 11 页，手机菜单切换与宽表横滑通过。修正手机长表单底部按钮超出首屏的问题，三行明细实测可独立滚动且保存按钮可见。前端类型检查和生产构建通过。当前无待办，本轮审批详情弹窗和普通申请人视图待验证。

### 采购协同中心与经营可视化
- 任务拆分：新增受权经营聚合与共享类型，接入三维库存、趋势及导出，再拆分独立首页与后台入口，验证两类角色和响应式页面。
- AI 生成：`operations.service.ts`、`OperationsView.vue`、三维/图表组件、共享经营 DTO、鉴权 CSV 接口、按需组件配置和 `docs/portfolio-guide.md`；首页改名采购协同中心，移除后台侧栏，支持进入管理后台及返回首页。
- 审查修改：真实数据库校验 401/403、日期窗口、100/70/25 元单据增量、北京时间日期边界和 CSV 转义；浏览器校验管理员首页与后台往返、普通账号登录后欢迎页及审批拦截、三维射线选择、筛选、全屏和 390 像素无溢出。前后端构建通过，入口 JS 由约999kB降至约292kB；长期运行和低端设备压力测试未做。

### 库存变动与安全库存预警
- 任务拆分：补充库存操作鉴权及数量规则，通过物料行锁校验结存，再开放出库与盘点调整页面并接入安全库存阈值。
- AI 生成：库存 DTO、控制器和服务的服务端操作人、调整原因、行锁及 Decimal 余额控制；库存页增加出入库与调整切换，物料页增加安全库存输入及展示。
- 审查修改：临时物料库存12并发出库两次各8，仅一次成功并结存4；伪造操作人不生效，普通账号、零/负入库、无原因调整及超额扣减被拒绝。真实数据验证零库存物料预警，所有临时记录清理；前后端构建通过。

### AI 服务与助手浮层
- 任务拆分：先接入独立 FastAPI 与 ai schema，再实现 SSE、多轮对话和文档向量检索，最后挂载前端浮层并验收本地、容器及真实数据库。
- AI 生成：`apps/ai` 配置、四接口、向量提供方、文档处理、幂等初始化与 13 项测试；Web AI 请求及浮层、Nginx SSE 代理、Compose 与 pgvector 构建配置、启动文档和验收记录。
- 审查修改：修复 Windows 事件循环、容器配置路径和高重叠切片内存边界；13 项测试、md/txt/pdf 上传检索、四表七索引、前后端构建、lint、ruff、Compose 配置与 AI 容器启动通过，首页/后台浮层和手机无溢出通过；真实模型及完整 PostgreSQL 镜像构建待验证，具体边界见 `apps/ai/VERIFICATION.md`。

### Ollama 向量服务本机恢复
- 任务拆分：对比原生和 OpenAI 兼容接口，定位模型加载失败，再验证 CPU 向量及真实文档检索。
- AI 生成：本机创建固定 `num_gpu=0` 的 `bge-m3-cpu` 模型，更新未提交的本地模型配置并重启 AI 服务；README 补充配置与 CUDA 错误处理说明。
- 审查修改：确认携带和省略 dimensions 均因 CUDA PTX 工具链不兼容返回 500；CPU 兼容接口返回 1024 维向量，真实数据库 3 项测试通过，覆盖 md/txt/pdf 上传、检索及测试文档清理。未修改 GPU 驱动，CPU 性能及聊天自动引用知识库未验证。

### 采购知识库示例文档
- 任务拆分：先核对真实状态与权限，再按申请审批、角色会话、询价报价、订单入库、发票付款、系统操作拆分六份文档，最后上传并做多问题检索。
- AI 生成：`docs/knowledge-base/` 下六份中文 Markdown 及上传说明，覆盖流程、状态、异常处理与 AI 能力边界。
- 审查修改：对照 schema 与服务端状态校验修正询价、订单、发票和付款规则；六份文档均以 201 上传，共 12 个片段，使用 bge-m3-cpu 1024 维向量；四组检索均命中对应制度，最高相似度 0.73。聊天自动引用知识库仍未实现。

### 知识库检索增强问答
- 任务拆分：先在服务端按相似度筛选并编号检索片段，再通过 SSE 来源事件交给前端，最后验证关闭检索、真实回答和浏览器引用展示。
- AI 生成：`rag.py` 片段筛选与 system 提示词、`ChatRequest.use_knowledge_base`、来源/告警帧、前端 `AiSource` 与引用列表，以及 `AI_KB_TOP_K` / `AI_KB_MIN_SIMILARITY` 配置和文档。
- 审查修改：修正旧 embedding 测试受本机 `.env` 影响的问题；ruff、12 项单元测试、3 项真实数据库测试和前端生产构建通过。真实模型回答“驳回后重提”返回 3 条来源并标注 `[1][2][3]`，首页浮层实测显示文件名、片段号和 72%/64%/64% 相似度。知识库管理界面、文档权限和手机端浮层尚未验证。

### Agent 工具调用层
- 任务拆分：先收拢未提交的 RAG/知识库改动并单独提交，再补 NestJS 只读接口、工具 schema 与运行时、手写 ReAct 循环、确认接口、trace 表、前端工具过程/确认卡片和 20 条评估集，最后跑真实链路。
- AI 生成：`apps/ai/app/tools/` 四个 Pydantic 工具定义、注册表、执行器；`agent.py` 流式 ReAct 与无 Key mock；`/confirm`、`/traces`、`ai.tool_traces`；`inventory/summary` 与 `purchase-requests/by-no/:no`；前端 `AiToolStage`、确认卡片与重试；评估脚本和文档。
- 审查修改：真实模型验证两次工具调用和确认创建，第二次确认返回 `confirmation_expired`；修正物料名提取把“库存”并入名称、状态枚举缺少“已入库”等多处问题；ruff、18 项单元测试、20 条评估、前后端构建通过。多工具并行、对话记忆、权限矩阵和共享确认存储仍未实现。

### AI 回复表格渲染
- 任务拆分：先复现表格被当作纯文本的问题，再补安全的 Markdown 渲染与表格样式，最后用真实库存问答和窄屏视口验收。
- AI 生成：`apps/web/src/utils/markdown.ts` 轻量渲染器、`ai-assistant.vue` 的 Markdown 容器与表格样式，`rag.py` 的简洁输出与“按缺口生成”提示。
- 审查修改：渲染器对原始 HTML 转义并限制链接协议；真实模型回答 3 种低库存物料时渲染为 1 张表格，1280 与 390 像素视口均无页面横向溢出，手机端表格在浮层内完整显示；`vue-tsc`、Vite 生产构建、ruff 与 19 项 AI 测试通过。流式输出中的半截表格会短暂显示为文本，完成分隔行后切换为表格。

### 全局视觉统一与 AI 浮层主题
- 任务拆分：先抽全局品牌变量与 Element Plus 主题，再统一后台导航、页头、卡片、表格、按钮、表单和弹窗，最后检查首页、工作台、主数据、审批、库存、订单与 390 像素布局。
- AI 生成：`main.css` 的品牌色、阴影、圆角变量及卡片、表格、按钮、弹窗、标签页、分页覆盖；`MainLayout.vue` 深蓝侧栏与顶栏、`business-heading.vue`、工作台 hero/指标卡/阶段卡、审批摘要、登录按钮，以及 AI 助手浮层的深蓝薄荷主题和移动端工具栏、弹窗规则。
- 审查修改：浏览器实测 1280 与 390 像素下登录、首页、工作台、供应商、物料、物料申请、审批中心、采购入库、采购订单与新建申请弹窗；修正状态色紫色不一致、列表工具栏换行、链接按钮误加边框、手机操作列遮挡和 AI 浮层压住弹窗按钮。前端类型检查、生产构建和 `git diff --check` 通过；采购发票、付款页未逐页截图，深色首页未改业务逻辑。

### AI 浮层滚动锁
- 任务拆分：先复现首页和后台浮层打开后仍能滚动的问题，再比较 overflow 与固定定位方案，最后验证关闭后的滚动位置恢复。
- AI 生成：`ai-assistant.vue` 打开时记录滚动位置并固定 body，关闭和卸载时恢复；`main.css` 增加浮层打开态、后台内容区滚动锁、滚动条间隙补偿和深色首页同色填充。
- 审查修改：实测 1280 首页滚动 400 后打开浮层视觉位置不变、滚轮不再移动、消息区可独立滚动、关闭恢复 400；后台 300 位置同样保持；390 像素移动端打开与关闭恢复通过。前端类型检查和生产构建通过。

### 工具权限矩阵与共享确认存储
- 任务拆分：先把恢复默认权限与角色矩阵拆开，再把确认凭证从进程内存迁到 `ai.confirmations`，最后补真实会话联调和数据库跨实例用例。
- AI 生成：`app/tools/permissions.py` 权限点与角色映射、`ToolSpec.required_permissions`、`ToolContext` 用户字段；`list_pending_approvals` 工具与 `/approvals/pending` 调用；`ConfirmationStore` 的 Postgres 分支、`ai.confirmations` 建表与 health 检查；`/api/ai/chat` 会话解析、`/api/ai/confirm` 角色复检。
- 审查修改：修正匿名会话仍会向模型暴露工具的问题，改为空权限集并降级通用问答；确认凭证只存令牌与登录凭据摘要，`DELETE ... RETURNING` 保证并发单次消费；Windows 数据库用例改用 Selector 事件循环。`ruff check .`、23 项单元测试、4 项真实数据库测试通过，管理员会话实测触发 `list_pending_approvals` 并正常返回；普通角色 HTTP 链路和浏览器工具卡片未验证。

### n8n 采购智能查询工作流
- 任务拆分：先隔离现有数据库与业务 Compose，再启动 n8n 和专用 AI 容器，最后导入聊天工作流并验证登录、SSE 回复与容器连通性。
- AI 生成：`docker-compose.n8n.yml`、`n8n/workflows/procure-assistant.json`、`docs/n8n.md` 与 n8n 环境变量样例；工作流复用现有 Agent，不复制业务工具和权限规则。
- 审查修改：独立 Compose 项目启动 n8n 3.4.5 与专用 AI 容器，未接管旧数据库；工作流 `采购智能查询助手` 导入成功。n8n/AI 健康检查、宿主机模型与向量端点、业务 API 均返回 200；容器内真实问答产生 `tool_call`、`tool_result`、`token` 和 `[DONE]`，正确列出 3 种低库存物料。浏览器已打开首次 Owner 创建页，账号创建和编辑器内发布需由部署人员完成。

### NestJS Swagger 业务接口文档
- 任务拆分：先确认 NestJS 启动入口与依赖，再接入 Swagger 文档和 Bearer 鉴权，最后用临时端口验证全部业务路由。
- AI 生成：`main.ts` 的 Swagger 初始化、`@nestjs/swagger` 依赖与 DTO 自动解析插件，并提供 `/api/docs` 文档入口。
- 审查修改：后端类型检查与 Nest 编译通过，重启 API 后实测 Swagger 页面返回 200、OpenAPI 收录 38 条业务路径并包含 Bearer 鉴权配置；`LoginDto` 与 `CreateUserDto` 的字段和必填项已由插件生成。完整构建因运行中的 API 锁定 Prisma Windows 引擎文件未重跑 `prisma generate`。

### n8n 原生 Agent 回复节点修复
- 任务拆分：先复现最后一节点报错并确认 n8n 镜像缺少 Python 3，再把回复节点改为 JavaScript，随后修复 Docker 内 Postgres 记忆库地址并做端到端聊天验收。
- AI 生成：将 `Code in Python` 改为 `整理聊天回复` JavaScript 节点，统一输出 `{ output }`；新增可访问宿主机 PostgreSQL 的 `Postgres account 2` 凭据，并在 `docs/n8n.md` 补充 Docker 部署说明。
- 审查修改：浏览器实测登录、Postgres 记忆、模型、`get_inventory` 和 JavaScript 回复节点全部成功，返回 3 种低库存物料；原先的 Python Runner 与 PostgreSQL `ECONNREFUSED` 均不再出现，工作流已发布。

### LangGraph Agent 编排
- 任务拆分：先保留现有工具、SSE 与确认契约，再把决策/工具/确认拆成图节点，最后接入 Postgres 检查点并验证中断恢复。
- AI 生成：`app/agent/` 的 `graph.py`、`state.py`、`nodes.py`、`runtime.py`，`services/agent.py` 门面，`/api/ai/cancel`、`thread` 与 `node` SSE 事件，`ai.confirmations.thread_id`，检查点依赖与 `docs/langgraph-agent.md`。
- 审查修改：确认 Vue 仍直连 FastAPI，工具回调 NestJS 并透传 Authorization；检查点使用独立 `search_path=ai`，不保存 JWT；`/confirm` 消费 token 后恢复图，`/cancel` 不写业务表；`pytest` 30 passed、5 skipped，`ruff check .`、20 条评估和真实 Postgres 检查点恢复用例通过，真实模型回归与浏览器多轮联调待验证。

### n8n 原生 Agent 四工具编排
- 任务拆分：先导出并备份现有工作流，再核对四个 NestJS 只读接口，随后生成 HTTP Request Tool、修正 Agent 提示词位置，最后按原工作流 ID 导入并验证。
- AI 生成：`采购助手 · 原生 Agent 编排版` 中的 `get_inventory`、`list_suppliers`、`get_purchase_request_status`、`list_pending_approvals` 四个工具，统一从登录节点读取 Bearer Token，并移除原有两个未完成 Tool。
- 审查修改：工作流导出确认 4 个工具均连接 Agent 的 `ai_tool` 端口，库存与供应商参数可选、申请单号为必填、待审批无参数；System Prompt 已移入 `options.systemMessage`，User Message 改为读取聊天输入。容器内真实请求分别返回库存 3 条、供应商 3 条、申请状态 200 和待审批 200；n8n 健康检查与 Swagger 页面均正常，浏览器会话需重新登录后查看画布。

### Web 助手 n8n 后端开关
- 任务拆分：先把 FastAPI 的 `/api/ai/chat` 按 `AI_AGENT_BACKEND` 分流，再新增受桥接密钥保护的 n8n Webhook 工作流并透传当前用户 Bearer Token，最后通过 Vue 实际使用的 SSE 协议做端到端验收。
- AI 生成：`n8n_agent.py` Webhook 适配器、`AI_N8N_WEBHOOK_URL` / `AI_N8N_BRIDGE_TOKEN` 配置、`procure-assistant-webhook.json` 十四节点工作流、`AI_EMBEDDING_IDENTITY` 向量空间别名、Compose 环境注入、桥接单测与 `docs/n8n.md` 说明；测试环境固定使用 Python 后端，避免本地 `.env` 切换 n8n 后污染旧用例。
- 审查修改：修复运行中 API 镜像过旧导致 `/auth/session` 404；将会话标识稳定哈希为 32 位，规避模型上游对长会话 ID 的 400；补齐 n8n 分支 `[DONE]` 结束帧。工作流新增“知识库检索 → 整理知识库上下文 → Agent”，并还原 `sources`、`warning` 事件。真实提问命中 3 个知识库片段并返回带编号引用的回答，n8n `executionId=23` 确认检索、Agent、回复和 `Respond to Webhook` 全部成功；AI 测试 `34 passed, 5 skipped`，`ruff check` 通过。

### AI 通用创建供应商、物料与采购单
- 任务拆分：先由 FastAPI 统一维护三种写操作草稿，再由 NestJS 提供管理员批量主数据与采购单事务接口，最后把 `save_write_draft`、`confirm_write_draft`、`cancel_write_draft` 接入 n8n Agent，并分别做“草稿不落库”和“确认后落库”两阶段验收。
- AI 生成：`write_operations.py`、`write_drafts.py`、通用写草稿路由与 `ai.write_drafts` 表；`/suppliers/batch`、`/materials/batch`、`POST /orders`；n8n 32 节点工作流、活动草稿快捷入口、写意图直通、JSON 数组解析、12 秒 DS 超时和前后端提示文案。
- 审查修改：修复 n8n HTTP Tool 未显式使用 POST、`$fromAI(..., 'json')` 以字符串发送导致 422、DS 单次 7 秒超时误报、首轮漏掉第二个 index 等问题；真实链路确认供应商 2 家、物料 2 条和采购单 1 张均在用户确认后才写入，采购单金额 80 元与两条明细快照正确，完整测试与前后端构建通过。

### n8n 多轮供应商批量创建
- 任务拆分：先增加管理员批量事务接口，再用 `ai.write_drafts` 保存分轮字段和缺失项，最后增加明确确认门禁、n8n 工具接口与验收文档。
- AI 生成：`CreateSuppliersBatchDto`、`POST /api/suppliers/batch`、`ai.write_drafts` 表、`SupplierDraftStore`、FastAPI 草稿查询/补全/确认/取消接口、`SUPPLIER_CREATE` 权限、纯逻辑与真实数据库测试，以及 `docs/n8n-supplier-write-flow.md`。
- 审查修改：字段按固定序号槽位合并，避免模型重复提交全部历史；确认文案从用户原始消息读取，否定表达不会触发写库；待确认行通过状态切换防重复写入，业务失败恢复为可编辑草稿，取消操作结束活动草稿；NestJS 批量接口只允许管理员、拒绝空白编码/名称并整批事务回滚。

### AI 会话持久化与历史恢复
- 任务拆分：先扩展 `ai.sessions` / `ai.messages` 的所有者和更新时间字段，再让 FastAPI 在 SSE 流中保存用户与助手消息，随后补历史会话接口与 Vue 历史列表，最后验证同一 UUID 能继续 n8n `Postgres Chat Memory`。
- AI 生成：`ConversationStore`、会话列表/详情/删除接口、聊天线程与会话 UUID 绑定、Markdown 来源和告警持久化、Vue 历史会话浮层、新建/切换/删除入口，以及 `docs/n8n.md` 的稳定线程说明。
- 审查修改：历史接口统一复用 NestJS `/api/auth/session`，其他用户无法读取或删除会话；助手消息在 `[DONE]` 前落库，客户端提前断开时仍尽力保存；连续重试不会重复写入同一条用户消息；一次性确认 Token 不持久化。`ruff`、AI 测试 `42 passed, 7 skipped`、前后端生产构建和 Compose 配置校验通过；真实登录与浏览器刷新联调待执行。

### 采购协同中心白色一屏改造
- 任务拆分：先确认首页独立于后台布局，再把深色多按钮顶部压缩成白色一屏仪表盘，最后分别验证 1804×1090 和 1366×768 下页面无整页滚动。
- AI 生成：`OperationsView.vue` 的白色卡片主题、自适应一屏布局、单一管理后台图标入口、浅色图表配置；`warehouse-scene.vue` 的浅色三维场景；`analytics-chart.vue` 的弹性高度及首页 AI 浮层滚动背景同步。
- 审查修改：移除刷新、导出、全屏、退出登录和重复后台入口，只保留一个带 `aria-label` 的后台图标；较矮视口自动隐藏次要审批动态，指标、三维库存、业务关注和图表仍保持可见。前端类型检查与生产构建通过，浏览器实测 1804×1090 和 1366×768 的文档 `scrollHeight` 均等于视口高度，入口可正确进入后台。

### 全局明暗主题与后台视觉简化
- 任务拆分：先建立根节点主题变量和本地持久化，再压缩后台侧栏、顶栏与工作台上的大色块，最后重做 AI 悬浮入口并检查首页图表、三维场景、弹窗及移动端。
- AI 生成：`useTheme.ts` 主题组合式函数、Element Plus 暗色变量、后台顶栏与首页主题按钮、浅色轻量侧栏、紧凑工作台卡片、主题响应式图表与三维库存配色，以及“对话气泡 + 智能节点”AI 图标入口。
- 审查修改：浏览器实测明暗主题可即时切换并在刷新后保持，后台表格、AI 浮层、首页三维场景和图表均随主题变化；390×844 视口文档宽度与视口一致，AI 入口为 54px 且完整位于安全区内，浮层宽度 366px 无横向溢出。`vue-tsc`、Vite 生产构建和 Web 容器重建通过。

### n8n 流程问题分流与错别字确认
- 任务拆分：先复现“我这么发起询价”被轻量 Agent 直接回答，再修正 Code 节点多输出接线，随后把流程类问题直接送入知识库，并为常见输入法错字增加确认分支。
- AI 生成：`识别写操作入口` 增加 `writeIntent`、`knowledgeIntent`、`likelyTypo`，新增 `写操作分流`、`流程问题分流`、`疑似错别字确认` 和 `生成流程澄清` 节点，并同步更新工作流 JSON 与 `docs/n8n.md`。
- 审查修改：真实登录调用验证“我这么发起询价”先返回“你是想问‘我怎么发起询价’吗？”；“我怎么发起询价”执行知识库检索并返回 `03-供应商询价与报价.md` 来源；“查询库存预警”仍走 `get_inventory`；“你好”走普通回答。工作流 JSON 解析通过，n8n 执行记录确认四个分支均按预期运行。

### n8n 服务器桥接与知识库恢复
- 任务拆分：先统一主 AI 与 n8n 的桥接密钥和 Docker 网络，再修复服务器凭据 ID、导入发布最新工作流，最后导入采购知识库并做真实 Webhook 验收。
- AI 生成：`docker-compose.n8n-server.yml` 增加主项目外部网络与哈希向量阈值说明，`docs/n8n.md` 补充服务器凭据、环境变量覆盖和网络排查规则；服务器 n8n 工作流改用当前实例的 PostgreSQL、DeepSeek 与 GPT 凭据。
- 审查修改：服务器桥接密钥哈希一致，主 AI 可通过 `procure-sync-n8n:5678` 访问 Webhook；工作流发布成功并生成多条 `webhook success` 执行记录。导入 6 份知识库文档后，“我怎么发起询价”返回询价流程、`[1]` 引用和 `sources` SSE 事件；API、主 AI、Web 与 n8n 健康检查均正常。

### 全局弹窗溢出与申请明细滚动
- 任务拆分：先复现 15 条物料明细撑出新建申请弹窗的问题，再把明细改为紧凑表格和独立滚动区，最后用公共弹窗样式统一限制高度并抽测短弹窗与手机视口。
- AI 生成：`PurchaseRequestListView.vue` 增加明细计数、桌面表头、固定高度滚动区和手机卡片布局；`main.css` 为全部 Element Plus 弹窗增加视口内限高、固定头尾和仅内容区滚动规则。
- 审查修改：15 条明细在桌面弹窗内滚动，标题及底部按钮保持可见；1280×600 下“新建供应商”保持自然高度且底部按钮未越界，390×844 下弹窗宽度 366px、页面无横向溢出。`vue-tsc`、Vite 生产构建、`git diff --check` 与 Web 容器重建通过。

### 页面对接口全链路测试与修复
- 任务拆分：先定位供应商“提示失败但已写入”的响应解包误判，再补供应商/物料/发票字段校验与冲突处理，最后执行 160 项接口回归脚本并逐页巡检 12 个路由和关键弹窗交互。
- AI 生成：`request.ts` 数值 `code` 包装判定、`main.ts` 全局错误处理、供应商/物料/发票服务与 DTO 校验、新建弹窗防重复提交与失败不关闭逻辑、`main.css` 弹窗居中样式，以及临时接口回归脚本。
- 审查修改：浏览器实测供应商与物料重复编码返回 409 并正确提示、弹窗保持打开且居中，12 个页面无控制台报错；160 项接口回归通过，测试数据清理并恢复数据库基线。真实模型驱动的 AI 写入确认链路未完整复测。

### 物料新建下拉选项
- 任务拆分：先确认物料弹窗字段与库内历史取值，再把规格型号、单位、分类改为可搜索且可自定义的下拉选择，最后验证选择、自定义输入与保存落库。
- AI 生成：`MaterialListView.vue` 增加单位与分类常用预设、历史物料选项汇总，以及规格/单位/分类的 `el-select` 可创建下拉；安全库存保留数字输入。
- 审查修改：浏览器实测单位下拉包含常用单位及历史值“1m”，分类下拉包含预设与历史值“fef”，规格下拉汇总已有规格；自定义分类“自定义类别”可保存落库，新增临时物料已删除。`vue-tsc`、Vite 生产构建通过。

### 管理员物料下拉选项配置
- 任务拆分：先新增下拉选项表与初始迁移，再提供读取与管理员更新接口，随后补仅管理员可见的配置页面并让新建物料弹窗读取服务端预设，最后验证权限隔离与保存联动。
- AI 生成：`DropdownOption` Prisma 模型与迁移、`UpdateMaterialOptionsDto`、物料服务与控制器 `GET/PUT /materials/options`、共享 `MaterialOptionConfig` 类型、`useUserStore.isAdmin`、路由守卫与菜单项、`MaterialOptionConfigView.vue` 配置页，以及物料弹窗接入服务端预设。
- 审查修改：接口回归验证非管理员更新返回 403、空白与非文本预设被拒绝、trim 与去重生效；浏览器实测管理员菜单可见并保存预设后新建物料下拉立即出现新选项，审批员账号看不到菜单且直接访问 `/material-options` 会跳回工作台；测试账号与临时配置已清理。

### 物料申请草稿与待审批修改
- 任务拆分：先补充采购申请 `PUT` 接口与乐观锁校验，再在列表为草稿和已提交申请增加“修改”入口并复用原弹窗，最后验证各状态边界、审批人看到修改后内容及驳回重提不受影响。
- AI 生成：采购申请服务 `update` 方法与共用明细金额计算 `buildItems`、`PUT /purchase-requests/:id`、前端 `purchaseRequestApi.update`、列表“修改”按钮、待审批/草稿提示与“保存修改”按钮文案。
- 审查修改：接口回归验证草稿和待审批件可修改并重算金额、待审批修改后保持 `submitted` 且审批人待办看到新内容、非申请人 403、已审批或已驳回不可原地修改、驳回重提仍正常；浏览器实测已提交申请的“修改”入口与弹窗回填，20 项接口回归全部通过。

### 独立 AI 问答页与登录入口
- 任务拆分：先把现有聊天组件扩展为可嵌入独立页面，再新增 `/ai` 全屏路由并从业务系统移除悬浮入口，最后在登录页增加同一账号的 AI 问答入口并验证桌面、移动端与返回流程。
- AI 生成：`AiChatView.vue` 独立页框架、`ai-assistant.vue` 的 `standalone` 模式、`/ai` 鉴权路由、登录页“AI 问答”提交入口，以及登录成功后直接跳转独立页面的逻辑。
- 审查修改：登录页入口在已登录状态下直接进入 `/ai`，未登录时复用原账号密码登录并保留跳转；独立页不再加载后台布局和业务系统悬浮按钮，历史会话与知识库聊天能力保持不变。`vue-tsc`、Vite 生产构建、Web 容器重建通过；浏览器实测桌面及 390×844 视口无横向溢出，页面高度等于视口高度。

### 人员管理与角色按钮权限
- 任务拆分：先新增角色权限模型与 55 项按钮权限目录，再实现用户与角色 CRUD、全局权限守卫和动态权限读取，随后补前端人员管理页、按权限过滤的菜单与路由，最后把权限配置整理成“业务模块 → 具体按钮”两级级联多选下拉并完成接口与浏览器验证。
- AI 生成：`role_permissions` 迁移与 `RolePermission` 模型、`permissions.ts`、`permission.guard.ts`、`roles` 模块、`users` 服务与更新 DTO、`auth.service.ts` 权限装载、`UserManagementView.vue`、`user.ts` 的 `can/canAny` 及 `router/index.ts` 权限路由。
- 审查修改：82 项接口回归覆盖角色权限即时生效、无权限 403、自删/自停用/最后管理员保护、重置密码与引用保护；浏览器实测级联下拉全宽展示、按模块全选、保存回写并恢复原 14 项权限，修正级联框 scoped 样式宽度未生效与新增人员默认选中管理员的问题（改为默认普通员工）。`api`/`web` 类型检查、Web 生产构建与 `git diff --check` 通过。

### 业务列表操作列与编辑删除
- 任务拆分：先统一供应商、物料及采购财务各服务的状态、引用与结算校验，再开放编辑删除接口，最后为各业务列表页补操作列、编辑弹窗、删除确认和按钮权限控制并做全链路回归。
- AI 生成：供应商、物料、采购申请、询价单、报价、订单、库存流水、发票、付款的更新/删除接口与 DTO，`settlement.ts` 发票订单状态回算工具，`procurement.ts` 前端 CRUD 方法，以及各列表页的操作列、编辑弹窗和权限按钮。
- 审查修改：接口回归验证受限状态禁止删除、被引用主数据只能停用、库存不得负结存、发票与付款改删后正确回算状态；浏览器巡检工作台、基础数据、采购流程、财务结算、审批中心与人员管理页，表格操作列正常且无控制台错误，供应商与人员增改删端到端通过。审批历史保持只读审计数据，`api`/`web` 类型检查、Web 生产构建与 `git diff --check` 通过。

### 预设岗位角色与权限矩阵
- 任务拆分：先按采购协同常见岗位划分职责，再以迁移预置角色与按钮权限并保留管理员后续维护结果，随后补充采购专员/审计的申请可见范围，最后验证角色权限、接口拒绝、浏览器角色面板与首页经营概览入口。
- AI 生成：`20261218020000_role_presets` 迁移新增采购审批人、部门负责人、采购专员、仓库管理员、应付会计、出纳、财务主管 / 审计、主数据管理员 8 个角色，原审批员更名为采购主管；`canViewAllPurchaseRequests`、采购申请与工作台的可见范围调整；`user.ts` 新增 `canViewOperations`，首页与经营导出接口改按 `approvals:view` 控制。
- 审查修改：接口实测 11 个角色权限数量与设计一致，新增 109 项角色权限用例与原有 82 项回归全部通过；普通员工与采购专员访问经营概览/导出返回 403，财务审计与采购审批人返回 200；浏览器核对角色面板 11 个角色及采购专员 28、出纳 7、财务审计 11、采购审批人 13、主数据管理员 11 项已选数量，1366×768 布局可用，临时测试数据已清理。`api`/`web` 类型检查与生产构建通过，未做 Docker 部署。

### 人员与权限管理页限高改版
- 任务拆分：先确认页面整页高度随 11 个角色卡片无限撑长的问题，再把管理卡片限制在视口内，最后拆分角色列表与详情区独立滚动并验证 1366×768 与 390 像素布局。
- AI 生成：`UserManagementView.vue` 管理卡片视口限高、标签容器纵向自适应、人员表格超过 6 条后启用内部滚动；角色权限改为左列表独立滚动 + 右侧固定角色头部与资料/权限两张卡片，角色资料表单改为并排两列，已选权限数量改为胶囊标记。
- 审查修改：修正 Element Plus 顶部标签容器默认 `column-reverse` 被覆盖导致标签栏落到底部的问题；浏览器实测 1804×1090 与 1366×768 下文档高度等于视口高度，角色列表在 370px 可视高度内独立滚动，切换采购专员后显示“已选 28 / 55 项”与保存权限按钮；390×844 无横向溢出且角色列表限制为 300px。`vue-tsc`、Vite 生产构建与差异检查通过。

### 列表删除按钮样式修复
- 任务拆分：先定位所有业务列表共用的危险按钮样式，再确认 `plain` 删除按钮被全局红色渐变覆盖，最后只调整公共选择器并验证明暗主题。
- AI 生成：`main.css` 的实心危险按钮规则增加 `:not(.is-plain)` 约束，保留 Element Plus 原生浅红底、红色边框和文字样式。
- 审查修改：浏览器实测供应商列表在浅色与深色主题下，“删除”按钮恢复为轻量危险操作样式；`vue-tsc`、Vite 生产构建、远端文件哈希校验、Web 容器重建与公网 HTTP 200 验证通过。

### 全站按钮尺寸与明暗交互规范
- 任务拆分：先抽出一套明暗主题按钮变量，再覆盖默认、语义、朴素、链接和三种尺寸按钮，最后修正审批操作列、登录按钮与 AI 操作按钮并完成桌面和手机验收。
- AI 生成：`main.css` 新增 30/36/44px 三档按钮高度、左右内边距、明暗语义色、悬停与按下状态及聚焦过渡；`ApprovalCenterView.vue` 放宽操作列，`LoginView.vue` 与 `ai-assistant.vue` 的按钮改读统一主题变量。
- 审查修改：供应商列表实测默认按钮 36px、小按钮 30px，浅色与深色下悬停颜色、边框、阴影和位移正确；审批中心刷新按钮与链接操作无截断，登录按钮保持全宽 46px，390×844 下页面无横向溢出；`vue-tsc` 与 Vite 生产构建通过，服务器端待重新连接 SSH 后部署。

### 财务操作列与首页趋势图布局
- 任务拆分：先统一表格操作按钮间距和悬停反馈，再为发票补齐查看、修改、删除与去付款入口，最后压缩首页趋势图纵轴刻度并检查最右日期与明暗主题。
- AI 生成：`main.css` 增加 `.table-actions` 分组布局并移除按钮悬停上跳；`InvoiceListView.vue` 增加只读查看弹窗与按权限显示的操作入口；`PaymentListView.vue` 统一操作列；`OperationsView.vue` 缩短金额标签、减少纵轴分段并增加右侧留白。
- 审查修改：发票已付款行无编辑权限时显示“查看”，只读弹窗隐藏必填标识；付款页“修改 / 删除”间距统一为 8px；首页趋势图纵轴改为整数刻度后仅显示清晰的 `0、1`，最右侧 `12-21` 完整显示，浅色与深色主题均正常；`vue-tsc`、Vite 生产构建与 `git diff --check` 通过。

### 操作按钮与付款表格宽度修正
- 任务拆分：先定位“修改重提”命中实心警告按钮的原因，再排查付款表列宽固定造成右侧留白的问题，最后分别验证按钮语义和表格 DOM 宽度。
- AI 生成：`PurchaseRequestListView.vue` 的“修改重提”和“发起询价”增加 `plain`；`PaymentListView.vue` 将付款单号、发票号、订单号和付款时间列改为 `min-width` 自适应列宽。
- 审查修改：“修改重提”在浅色与深色主题下均恢复为浅底、细边框和语义文字，与“删除”操作一致；付款表表头与数据行宽度均为 1470px，铺满卡片内容区且没有右侧空白；`vue-tsc`、Vite 生产构建与 `git diff --check` 通过。

### 新建物料可清空下拉提交修复
- 任务拆分：先复现新建物料点击保存无响应并读取浏览器异常，再核对 Element Plus 可清空下拉的清空值，最后修正文本字段归一化并验证校验失败与成功创建两条路径。
- AI 生成：`MaterialListView.vue` 提交前将编码、名称、规格型号、单位和分类统一按空字符串兜底后再执行 `trim()`，兼容下拉清空写回的 `undefined`。
- 审查修改：清空“规格型号”后点击保存不再出现 `Cannot read properties of undefined (reading 'trim')`，缺少必填项时正常提示“请填写编码、名称和单位”；补齐必填项后临时物料可创建并刷新列表，验证记录已删除；`vue-tsc`、Vite 生产构建与 `git diff --check` 通过。

### 供应商报价询价单筛选
- 任务拆分：先确认报价接口已支持 `rfqId` 查询参数，再在报价列表工具栏增加可搜索、可清空的询价单下拉框，最后验证筛选、恢复全部与刷新保持。
- AI 生成：`QuotationListView.vue` 增加全部询价单筛选数据、当前筛选状态与地址栏同步逻辑；复用现有 `/quotations?rfqId=` 服务端筛选，不新增后端接口。
- 审查修改：“E2E RFQ”筛选后列表由 5 条变为对应的 2 条，地址栏写入 `rfqId`；选择“全部询价单”后恢复 5 条并移除查询参数；直接访问带 `rfqId` 的地址后仍保持正确选项和 2 条结果。`vue-tsc`、Vite 生产构建与 `git diff --check` 通过。

### 报价有效期提示
- 任务拆分：先确认报价有效期可晚于询价截止日期，再在报价表单展示截止日期说明，最后为早于截止日期的有效期增加保存前确认并验证两条路径。
- AI 生成：`QuotationListView.vue` 增加当前询价截止日期计算、有效期提前判断、表单说明文案与保存前确认弹窗。
- 审查修改：浏览器实测修改报价时显示“询价截止日期为 2026-12-30，报价有效期可以晚于该日期”的说明；有效期 `2026-12-24` 点击保存前弹出确认，可选择返回修改或仍然保存；`vue-tsc`、Vite 生产构建与 `git diff --check` 通过。

### 库存待入库与补库建议联动
- 任务拆分：先梳理物料档案、库存流水与采购入库的状态关系，再统一计算待入库与建议申请量，最后接入物料管理、物料申请、采购入库确认及 AI 库存工具并做真实联调。
- AI 生成：`InventoryService` 新增已确认未入库订单汇总与 `pendingInbound / projectedBalance / projectedBelowSafety / suggestedPurchase` 字段；物料管理展示当前库存、待入库和建议申请，物料申请按所选物料提示库存并支持“填入建议”，采购入库增加整单数量与入库后库存确认弹窗；AI 库存工具和补库提示同步使用计入待入库后的缺口。
- 审查修改：确认入库事务将订单从 `confirmed` 切换为 `received`，不会重复计入待入库；本地实测 `MAT-003` 建议申请 90，临时确认 3 件订单后待入库变为 3、建议降为 0，删除临时订单后恢复为 3，采购入库弹窗正确预览本单数量、当前库存和入库后库存。`apps/api` 类型检查、`apps/web` 类型检查与生产构建、`ruff check apps/ai`、AI 测试 `42 passed, 7 skipped` 及 `git diff --check` 通过；未部署服务器、未提交 Git。

### 申请预估单价文案明确
- 任务拆分：先统一申请弹窗、审批详情和 Excel 模板中的字段名称，再补充预算用途提示，最后保留旧模板表头兼容并执行前端构建验证。
- AI 生成：`PurchaseRequestListView.vue` 将字段改为“预估单价（选填）”，增加“仅用于申请预算，最终价格以供应商报价为准”说明并统一“预估金额”文案；`purchase-request-import.ts` 更新模板表头与填写说明；`ApprovalCenterView.vue` 同步使用预估口径。
- 审查修改：`purchase-request-import.ts` 同时识别“预估单价”“预计单价”和“单价”，并忽略表头“选填”标记，旧模板仍可正常导入；`vue-tsc`、Vite 生产构建与 `git diff --check` 通过，未提交 Git。

### 同一询价单报价选中唯一性
- 任务拆分：先复现选中后其他报价仍可点击的并发窗口，再为前端增加确认与请求锁定，最后在后端事务中锁定询价单并校验已有中选报价，验证重复选择会被拒绝。
- AI 生成：`QuotationListView.vue` 增加选中前确认、进行中禁用同页报价操作、已有中选报价的询价单禁用其他“选中”按钮，并将淘汰状态的展示文案改为“已淘汰”；`QuotationsService.select()` 增加询价单行锁、已有中选报价检查及明确错误提示。
- 审查修改：本地创建临时询价单和两份报价，第一份选中返回 201，第二份返回 400 并提示“该询价单已选中报价……不能重复选择其他报价”，临时数据验证后已删除；API 类型检查、Nest 构建、Web 类型检查、Vite 生产构建与 `git diff --check` 通过，未部署服务器、未提交 Git。

### 报价订单修改金额修正
- 任务拆分：先对比订单整单金额、报价金额与明细单价快照，定位到报价只有整单总价但订单修改弹窗按不可靠分项单价重算，再增加整单金额回退与后端显式保存。
- AI 生成：`OrderListView.vue` 在分项合计与订单金额不一致时沿用整单报价金额并展示说明，只有用户修改分项单价后才切换为明细重算；`CreateOrderDto` 增加可选 `totalAmount`；`OrdersService.buildOrderPayload()` 优先采用显式整单金额，未传入时继续按明细求和。
- 审查修改：核对两笔历史订单分别存在“明细合计 0、整单金额 1”和“明细合计 6、整单金额 3”的不一致；本地创建分项单价为 0、整单金额为 1 的临时草稿订单，调用修改接口后仍返回 `totalAmount=1`，临时数据已删除。API 类型检查、Nest 构建、Web 类型检查、Vite 生产构建通过，未部署服务器、未提交 Git。

### 普通员工经营总览查看权限
- 任务拆分：先核对普通员工角色的实际权限与经营概览入口，确认角色拥有 `dashboard:view` 但缺少 `approvals:view`，再将总览查看与经营导出权限拆开，并修正无审批权限用户的快捷入口。
- AI 生成：`dashboard.controller.ts` 将 `/dashboard/operations` 入口改为 `dashboard:view`，经营导出继续保留 `approvals:view`；`user.ts` 的 `canViewOperations` 改读 `dashboard:view`；`OperationsView.vue` 的待审批、待入库和审批动态链接按当前用户权限跳转至申请、订单、库存或后台。
- 审查修改：核对普通员工角色拥有 14 项权限，其中 `dashboard:view=true`、`approvals:view=false`；使用临时普通员工会话实测经营概览接口返回 200、经营导出返回 403，临时会话已删除。API 类型检查、Nest 构建、Web 类型检查、Vite 生产构建通过，未部署服务器、未提交 Git。

### RAG 查询改写、精排与检索评测
- 任务拆分：先保持现有 SSE、确认链路和阈值语义不变，新增可开关的查询改写与精排；再补 42 份制度语料、80 条带 gold 标注的查询和离线评测脚本；最后跑四种模式、答案正确率与单测并更新文档。
- AI 生成：`query_rewrite.py`、`rerank.py`、`retrieval_metrics.py`、`documents.merge_ranked_lists`、`rag.retrieve_sources` 的可选增强分支；`tests/eval/corpus.yaml`、`rag_queries.yaml`、`rewrite_cache.json`、`scripts/rag_eval.py`、`scripts/rag_answer_eval.py`、`docs/rag-eval.md`、`docs/rag-answer-eval.md` 与 `docs/rag-upgrade.md`。
- 审查修改：修正模型把多轮问题直接回答成制度条款的问题，加入禁令与少样本后改写稳定输出 JSON；修正本地 ONNX 模型位于 `onnx/` 子目录的查找；将精排默认超时调整到 15 秒以适配 CPU 推理。实测 80 条查询 full 的 Recall@3 0.9750、Recall@5 0.9938、nDCG@5 0.9540；答案正确率 baseline 20/23、full 21/23。`pytest` 94 passed、7 skipped，`ruff check .` 与 `docker compose config --quiet` 通过。

### 知识库文档治理与检索鉴权
- 任务拆分：先补文档状态机、不可变版本/切块快照、回滚与幂等重建索引，再把可见范围过滤下沉到召回 SQL，随后补 NestJS/Web 权限与部门字段、知识库管理接口和 `/knowledge` 页面，最后验证迁移幂等、1A 检索评测与前后端构建并补文档。
- AI 生成：`knowledge.py`、`knowledge_access.py`、`documents.py` / `rag.py` 的召回过滤、`ai.document_versions` / `document_version_chunks` / `document_events` 初始化、`/api/ai/knowledge/*` 接口、`users.department` 迁移与 `knowledge-admin` 角色、`knowledge:view/manage` 权限与共享类型、`KnowledgeManagementView.vue` / `knowledge.ts`、人员管理页部门字段、`docs/kb-governance.md` 与 README 说明。
- 审查修改：修复旧 `meta.effective_from` 非法值在召回 SQL 与初始化回填中的日期转换风险；在临时库实测 Prisma 迁移和 `initialize()` 各执行两次、旧文档默认发布/全员可见且生成迁移快照，普通用户与管理员召回范围符合预期；`ruff`、AI 测试 `105 passed, 7 skipped`、20 条 mock 评估 `20/20`、80 条真实向量检索 full Recall@3 `0.9750`（与 1A 基线一致）、Web 类型检查/生产构建、API 类型检查/Nest 构建及 Compose 配置校验通过；`prisma generate` 因运行中服务锁定引擎文件报 EPERM，未重启服务；真实浏览器联调待验证。

### 评测回归与 CI
- 任务拆分：先把检索与答案脚本抽成可复用函数，再新增统一入口汇总 mock、检索、答案与真实模型层，随后补阈值/报告单测和 GitHub Actions，最后完成本地构建、Compose 校验与文档。
- AI 生成：`scripts/eval_suite.py`、`rag_eval.run_evaluation()`、`rag_answer_eval.run_evaluation()`、`run_eval.run_case()` 的真实模型参数、`tests/test_eval_suite.py`、`.github/workflows/ci.yml`、`docs/eval-ci.md` 与固定路径 `docs/eval-summary.md` / `docs/eval-summary.json`。
- 审查修改：修正 baseline 报告误标“已启用改写/精排”的口径；真实模式缺模型时明确返回 2，答案层拒绝 mock，答案调用失败与 Agent 执行错误均进入硬性检查；Linux Python 3.11 容器复现出可选 `numpy` 导入早于模型目录校验的问题，已改为先校验再导入。实测 `ruff`、`pytest` `108 passed, 7 skipped`、20 条 mock `20/20`、hash 检索四项阈值、Web/API 类型检查与构建、Compose 三套配置通过；GitHub Actions run `51218705374`（HEAD `010beb5`）四个默认 job 全部成功，真实模型 job 按设计跳过。

### AI 运行观测、反馈与 Bad Case 回流
- 任务拆分：先统一每轮 `run_id` 并补 LangGraph 节点、模型、检索与工具 span，再新增运行/反馈/Bad Case 表和聚合、列表、详情、反馈、导出接口，随后接入管理员观测页与聊天点赞/点踩交互，最后补单测、迁移验证和文档。
- AI 生成：`app/services/observability.py`、`tests/test_observability.py`、`ai.runs` / `ai.spans` / `ai.feedback` / `ai.bad_cases` 与 `ai.tool_traces.run_id` 迁移；`agent/graph.py` 节点包装、`agent/nodes.py` 模型 span（模型名、提示词版本、token、TTFT）、`rag.py` 检索阶段耗时、`routers/api.py` 反馈与管理员观测接口及 `run` / `message` SSE 事件；Web 端 `ObservabilityView.vue`、`api/observability.ts`、`ai-assistant.vue` 反馈弹窗与 `router` / `MainLayout.vue` 管理员入口；`docs/observability.md`、README 与 `docs/eval-ci.md` 更新。
- 审查修改：修复聊天路由未把 `task_id` 传给 `stream_agent` 导致图 `run_id`、工具 trace 与运行记录不一致的问题，并补回归测试；修复历史会话反馈回显按线程过滤会漏掉新会话反馈的问题，改为按当前用户与消息 ID 匹配；侧重验证模型错误 span、采集失败隔离、指标口径、跨用户关联拒绝、反馈撤销、Bad Case YAML 格式与运行详情统计。实测 `ruff`、AI 测试 `120 passed, 7 skipped`、20 条 mock 评估 `20/20`、hash 检索 R@3/R@5/MRR `0.4313`、nDCG@5 `0.4281`、Web 类型检查与生产构建、API 类型检查与 Nest 构建、Compose 三套配置通过；临时库连续执行两次 `app.db.init` 均成功并验证旧工具记录回填与唯一约束，临时库已删除。本机 `prisma generate` 仍因运行中服务锁定引擎 DLL 报 EPERM（仅 `nest build` 通过），未重启服务，真实模型、真实数据库与浏览器页面联调待验证。

### 部门与行级权限隔离及全量工具审计
- 任务拆分：先把部门范围、默认部门与跨部门权限抽成公共函数，再统一接入供应商、采购申请、审批、询价报价、订单、库存、发票付款与统计的列表过滤和单条二次校验；随后新增独立工具审计表，覆盖工具执行、确认门禁、拒绝与取消留痕；最后补管理员审计 API、`/ai/audit` 页面、页面互跳与文档。
- AI 生成：`department-scope.ts`、Prisma 部门字段与 `20261223000000_department_row_scope` 迁移、业务 service/controller/DTO 部门校验；`app/services/tool_audit.py`、`ai.tool_audit_logs` 建表与六个索引、`ToolRuntime`/确认节点/确认与取消路由审计、`/api/ai/audit-logs` 系列接口与工具 `data_scope`；Web 端 `api/audit.ts`、`ToolAuditView.vue`、路由与菜单、工具清单/观测页互跳；`docs/access-control.md`、工具平台与观测文档、AI README 更新。
- 审查修改：修正部门条件与关键字 OR 的合并，订单入库、付款、审批等单条操作增加归属二次校验与并发部门条件；确认审计仅在实际确认成功后填写确认人，拒绝、取消与失效仍保留操作账号。临时 PostgreSQL 实测历史数据回填、两次迁移幂等、部门索引与角色授权；`pytest` `138 passed, 7 skipped`、`ruff`、20/20 mock 评估、hash 检索四项阈值、API 访问控制测试、API lint、含引擎的 Prisma 生成与 Nest 构建、Web 类型检查与生产构建、三套 Compose 配置通过；额外临时库连续两次 `app.db.init` 验证 `ai.tool_audit_logs` 与六个索引。审计页真实管理员浏览器点验与 n8n 原生分支工具审计待验证。

### MCP Server 工具平台
- 任务拆分：先确认官方 MCP Python SDK 缺失后手写 JSON-RPC 2.0 与 Streamable HTTP 会话层，再把注册表映射为 `tools/list`、复用 `ToolRuntime` 执行只读工具，写工具通过一次性确认 token 二次调用执行，最后补审计来源/客户端字段、演示脚本、回归测试与文档。
- AI 生成：`app/mcp/protocol.py`、`app/mcp/sessions.py`、`app/routers/mcp.py`、`/api/ai/mcp` 端点、`ToolContext.source/client`、`ai.tool_audit_logs.source/client` 增量列、`scripts/mcp_demo.py`、`tests/test_mcp_server.py`、`docs/mcp-server.md`、`.env.example` 与三套 Compose 环境透传、AI README 与工具/鉴权文档更新。
- 审查修改：修正确认审计在 token 已被重放消费后缺少 `run_id` 的问题，改为用本次 MCP 调用运行号补足；确认 `tools/list` 的 inputSchema 直接由 Pydantic 生成，仅给写工具追加保留字段 `confirmation_token`；验证未认证、未知方法、非法参数、无权限、跨部门拒绝、写工具未确认不落库、确认后仅写一次、他人/过期/重放 token 拒绝、工具名不匹配不消费 token、审计 `source=mcp` 与审计失败隔离。实测 `pytest` `147 passed, 7 skipped`、`ruff`、mock 演示 `ok=true`/`audit_ok=true`；真实 MCP 客户端与真实写库确认未在运行中的 8000 服务上执行，待部署后联调。

### A2A Agent 互操作闭环
- 任务拆分：先核对 A2A 0.3.0 规范方法名与状态字符串，再实现 Agent Card 发现、JSON-RPC 生命周期、SSE 事件与任务持久化，随后接入现有 Bearer/部门权限、LangGraph 执行和工具审计，最后补双 Agent 演示、回归测试、配置与文档。
- AI 生成：`app/a2a/` 的 `protocol.py`、`card.py`、`store.py`、`bus.py`、`executor.py`、`router.py`；`/.well-known/agent-card.json`（含 `.json` 兼容别名）与 `/api/ai/a2a`；`ai.a2a_tasks` / `ai.a2a_task_events` 幂等建表、`AI_A2A_*` 配置与 Compose 透传、`scripts/a2a_demo.py`、`tests/test_a2a.py` 与真实数据库回放用例、`docs/a2a.md`、AI README 与验收记录。
- 审查修改：修正演示用例的 mock 意图措辞，使写草案稳定进入 `input-required`；补无权限账号不触发业务工具、跨部门查询保留 NestJS 拒绝、未配置模型时显式输出 `执行提示` 等回归；核对任务状态机、错误码与终态回放，确认取消只取消进程内协程且不覆盖数据库已写 `canceled`；确认 Bearer 不透传存储、确认 token 不出现在任务/产物/SSE、管理员跨账号查看受 `data:all-departments` 约束。实测 `ruff`、`pytest` `159 passed, 8 skipped`（A2A 12 项）、真实数据库幂等回放 `1 passed`、20 条 mock 评估 `20/20`、hash 检索四项 0.40 阈值与 `docker compose config --quiet` 通过；轮询与 SSE 两种双 Agent 演示均得到 `completed` 和库存产物。运行中的 8000 服务未重启，真实模型与跨实例 SSE 待部署后复测。

### 长期语义记忆与转人工升级
- 任务拆分：先补用户记忆与开关表、按用户隔离的 CRUD/去重/敏感信息校验和向量检索注入，再注册记忆写入与转人工工具；随后把转人工拆成 `create_handoff → await_handoff(interrupt) → apply_handoff` 图节点并补人工处理 API、聊天卡片与 `/ai/handoffs` 管理页，最后跑单测、真实数据库用例、评估、构建与文档。
- AI 生成：`app/services/memories.py`、`app/services/handoffs.py`、`ai.user_memories` / `ai.memory_settings` / `ai.handoffs` 幂等建表与 `embedding_provider` 增量列；`AI_MEMORY_*` / `AI_HANDOFF_SUMMARY_MAX_CHARS` 配置、`build_messages` 记忆段落、`memory` 与 `handoff` SSE 事件、`classify_run_outcome` 的 `waiting_handoff`、记忆 CRUD/开关/清空接口、转人工队列/详情/回复接口、`remember_user_memory` / `request_human_handoff` 工具与提示词 1.2；Web 端 `api/ai.ts`、`ai-assistant.vue` 记忆弹窗与转人工卡片、`HandoffQueueView.vue`、路由与系统管理菜单；`tests/test_runtime_memory_handoff.py`、`test_database.py` 增量用例、`docs/runtime-memory-handoff.md`、README 与 `.env.example`。
- 审查修改：修正记忆检索对无设置行用户默认关闭的问题，改为 `LEFT JOIN` + `COALESCE` 并增加 `embedding_provider` 过滤避免跨向量空间；转人工工具改为 `login_required` 而非伪权限点，保证匿名会话仍不展示任何工具；补恢复失败与检查点缺失回退 `waiting_human`、原子领取防并发重复回复、人工回复写入 `ai.messages`，并限制普通用户只能读自己的记录。实测 `ruff`、AI 测试 `166 passed, 9 skipped`、20 条 mock 评估 `20/20`、hash 检索四级阈值完成、Web 类型检查与生产构建、API 类型检查与 Nest 构建、两套 Compose 配置通过；`pnpm --filter api build` 仍因运行中的 API 锁定 Prisma 引擎文件报 EPERM，未重启服务；真实数据库用例默认跳过，真实模型与浏览器联调待验证。

### Skill 模板体系
- 任务拆分：先建立 YAML Skill 模板模型、注册表与启动校验并沉淀 3 个采购示例，再接入聊天提示词、工具白名单、知识范围、SSE/观测与技能列表接口，随后补前端技能选择与版本回显，最后补单测、评估、构建校验和文档。
- AI 生成：`app/skills/` 的角色/模板模型、严格加载器、3 个示例模板与 package-data；`ChatRequest.skill_id`、`/api/ai/skills`、`prompt_version_for`、`GraphRuntime.skill`、`ToolContext` 白名单与执行层拒绝审计、`knowledge_scope_sql` 与向量/词法双通道过滤、SSE `skill` 事件及运行/模型/检索 span 元数据；Web 端 `api/ai.ts` 技能类型与请求、`ai-assistant.vue` 下拉选择/页头标签/消息回显；`tests/test_skills.py`、`docs/skills.md`、AI README、`.env.example` 与两套 Compose 配置透传。
- 审查修改：确保不传 `skill_id` 时提示词、工具、检索 SQL 与 SSE 行为不变；技能提示词明确不能覆盖安全、权限与确认规则；执行层对白名单外工具返回 `skill_tool_not_allowed` 并写 `allowed=false` 审计，同时保留记忆与转人工基础工具；知识范围与 3B 文档发布/时间窗/角色/部门鉴权按 AND 叠加，跨部门文档仍被拒；未知/停用/无权 Skill 分别返回 404/403，非 Python 后端选择 Skill 返回 422。实测 `ruff check .`、AI 全量 `179 passed, 9 skipped`（Skill 13 项）、20 条 mock 评估 `20/20`、hash 检索四级阈值（baseline/rewrite/rerank/full 的 Recall@3 为 0.4313/0.7125/0.4313/0.7125，nDCG@5 为 0.4281/0.6896/0.4327/0.7143）、Web `lint`/生产构建、API `lint`/Nest 构建以及两套 `docker compose config --quiet` 通过；未重启运行中服务，真实模型与浏览器人工点验待部署后补测。
