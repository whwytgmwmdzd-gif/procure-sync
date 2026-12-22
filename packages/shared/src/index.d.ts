/**
 * 前后端共享类型定义。
 * 说明：这里仅存放编译期类型（DTO），不包含运行时代码，避免前后端模块格式差异。
 */

/** 通用接口响应结构 */
export interface ApiResponse<T> {
  /** 业务状态码，0 表示成功 */
  code: number
  /** 提示信息 */
  message: string
  /** 业务数据 */
  data: T
}

/** 分页查询参数 */
export interface PaginationQuery {
  /** 页码，从 1 开始 */
  page?: number
  /** 每页条数 */
  pageSize?: number
  /** 关键字搜索 */
  keyword?: string
}

/** 分页返回结构 */
export interface PageResult<T> {
  /** 当前页数据 */
  items: T[]
  /** 总条数 */
  total: number
  /** 页码 */
  page: number
  /** 每页条数 */
  pageSize: number
}

/** 启用状态 */
export type EnabledStatus = 'enabled' | 'disabled'

/** 角色 */
export interface RoleDto {
  /** 角色 ID */
  id: string
  /** 角色编码 */
  code: string
  /** 角色名称 */
  name: string
  /** 角色描述 */
  description?: string
  /** 当前角色拥有的按钮级权限编码 */
  permissions?: string[]
  /** 使用该角色的人员数量 */
  userCount?: number
}

/** 用户 */
export interface UserDto {
  /** 用户 ID */
  id: string
  /** 登录账号 */
  username: string
  /** 显示名称 */
  displayName: string
  /** 所属部门，用于知识库等部门级权限判断 */
  department?: string
  /** 角色 ID */
  roleId: string
  /** 角色信息 */
  role?: RoleDto
  /** 账号状态 */
  status: EnabledStatus
  /** 创建时间 */
  createdAt: string
  /** 更新时间 */
  updatedAt: string
}

/** 登录请求参数 */
export interface LoginRequestDto {
  /** 登录账号 */
  username: string
  /** 登录密码 */
  password: string
}

/** 登录返回结果 */
export interface LoginResponseDto {
  /** 访问令牌 */
  accessToken: string
  /** 令牌类型 */
  tokenType: string
  /** 当前用户信息 */
  user?: UserDto
  /** 附加提示信息 */
  message?: string
}

/** 供应商 */
export interface SupplierDto {
  /** 供应商 ID */
  id: string
  /** 供应商编码 */
  code: string
  /** 供应商名称 */
  name: string
  /** 联系人 */
  contactName?: string
  /** 联系电话 */
  contactPhone?: string
  /** 邮箱 */
  email?: string
  /** 地址 */
  address?: string
  /** 状态 */
  status: EnabledStatus
  /** 创建时间 */
  createdAt: string
  /** 更新时间 */
  updatedAt: string
}

/** 物料 */
export interface MaterialDto {
  /** 物料 ID */
  id: string
  /** 物料编码 */
  code: string
  /** 物料名称 */
  name: string
  /** 规格型号 */
  spec?: string
  /** 计量单位 */
  unit: string
  /** 物料分类 */
  category?: string
  /** 安全库存 */
  safetyStock?: number
  /** 状态 */
  status: EnabledStatus
  /** 创建时间 */
  createdAt: string
  /** 更新时间 */
  updatedAt: string
}

/** 采购申请明细 */
export interface PurchaseRequestItemDto {
  /** 明细 ID */
  id: string
  /** 采购申请 ID */
  requestId: string
  /** 物料 ID */
  materialId: string
  /** 申请数量 */
  quantity: number
  /** 预计单价 */
  unitPrice: number
  /** 金额小计 */
  amount: number
  /** 备注 */
  remark?: string
}

/** 采购申请 */
export interface PurchaseRequestDto {
  /** 采购申请 ID */
  id: string
  /** 申请单号 */
  requestNo: string
  /** 申请标题 */
  title: string
  /** 申请人 ID */
  applicantId: string
  /** 申请部门 */
  department?: string
  /** 申请事由 */
  reason?: string
  /** 审批状态 */
  status: string
  /** 申请总金额 */
  totalAmount: number
  /** 提交时间 */
  submittedAt?: string
  /** 申请明细 */
  items?: PurchaseRequestItemDto[]
  /** 创建时间 */
  createdAt: string
  /** 更新时间 */
  updatedAt: string
}

/** 审批记录 */
export interface ApprovalRecordDto {
  /** 审批记录 ID */
  id: string
  /** 采购申请 ID */
  requestId: string
  /** 审批人 ID */
  approverId: string
  /** 审批步骤 */
  step: number
  /** 审批动作 */
  action: string
  /** 审批意见 */
  comment?: string
  /** 审批时间 */
  createdAt: string
}

/** 订单明细 */
export interface OrderItemDto {
  /** 明细 ID */
  id: string
  /** 订单 ID */
  orderId: string
  /** 物料 ID */
  materialId: string
  /** 采购数量 */
  quantity: number
  /** 成交单价 */
  unitPrice: number
  /** 金额小计 */
  amount: number
}

/** 采购订单 */
export interface OrderDto {
  /** 订单 ID */
  id: string
  /** 订单号 */
  orderNo: string
  /** 供应商 ID */
  supplierId: string
  /** 关联采购申请 ID */
  requestId?: string
  /** 订单状态 */
  status: string
  /** 订单总金额 */
  totalAmount: number
  /** 预计到货日期 */
  expectedDate?: string
  /** 订单明细 */
  items?: OrderItemDto[]
  /** 创建时间 */
  createdAt: string
  /** 更新时间 */
  updatedAt: string
}

/** 库存流水 */
export interface StockMovementDto {
  /** 流水 ID */
  id: string
  /** 物料 ID */
  materialId: string
  /** 流水类型：IN / OUT / ADJUST */
  type: string
  /** 变动数量 */
  quantity: number
  /** 关联单号 */
  referenceNo?: string
  /** 操作人 ID */
  operatorId?: string
  /** 备注 */
  remark?: string
  /** 创建时间 */
  createdAt: string
}

/** 物料新建表单下拉预设，仅管理员可维护 */
export interface MaterialOptionConfig {
  /** 规格型号常用预设 */
  spec: string[]
  /** 计量单位常用预设 */
  unit: string[]
  /** 物料分类常用预设 */
  category: string[]
}
export type { OperationsDto, StockBalanceDto } from './operations'
