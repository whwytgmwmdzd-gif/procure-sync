import { get, post } from './request'

/** 分页返回结构 */
export interface PageData<T> {
  /** 当前页数据 */
  items: T[]
  /** 总条数 */
  total: number
  /** 页码 */
  page: number
  /** 每页条数 */
  pageSize: number
}

/** 供应商记录 */
export interface SupplierRecord {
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
  /** 状态 */
  status: string
  /** 创建时间 */
  createdAt: string
}

/** 物料记录 */
export interface MaterialRecord {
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
  /** 服务端 Decimal 按字符串返回；未配置时不进行阈值预警。 */
  safetyStock?: string | null
  /** 分类 */
  category?: string
  /** 状态 */
  status: string
}

/** 采购申请明细 */
export interface PurchaseRequestItemRecord {
  /** 明细 ID */
  id: string
  /** 物料 ID */
  materialId: string
  /** 数量 */
  quantity: string
  /** 单价 */
  unitPrice: string
  /** 金额 */
  amount: string
  /** 物料信息 */
  material?: MaterialRecord
  /** 明细备注 */
  remark?: string
}

/** 采购申请记录 */
export interface PurchaseRequestRecord {
  /** 申请 ID */
  id: string
  /** 申请单号 */
  requestNo: string
  /** 标题 */
  title: string
  /** 部门 */
  department?: string
  /** 申请事由 */
  reason?: string
  /** 状态 */
  status: string
  /** 总金额 */
  totalAmount: string
  /** 提交时间 */
  submittedAt?: string
  /** 创建时间 */
  createdAt: string
  /** 明细 */
  items: PurchaseRequestItemRecord[]
  /** 申请人显示名 */
  applicantId: string
  /** 申请人摘要 */
  applicant?: { displayName: string }
  /** 最近一次审批意见 */
  approvals?: Array<{ action: string; comment?: string; createdAt: string; approver?: { displayName: string } }>
}

/** 询价单行项目 */
export interface RfqItemRecord {
  /** 物料 ID */
  materialId: string
  /** 物料名称 */
  materialName?: string
  /** 数量 */
  quantity: number
  /** 单价 */
  unitPrice?: number
  /** 金额 */
  amount?: number
}

/** 报价记录 */
export interface QuotationRecord {
  /** 已生成的订单，仅用于避免重复生成 */
  purchaseOrder?: Pick<OrderRecord, 'id'> | null
  /** 报价 ID */
  id: string
  /** 报价单号 */
  quotationNo: string
  /** 询价单 ID */
  rfqId: string
  /** 供应商 ID */
  supplierId: string
  /** 总金额 */
  totalAmount: string
  /** 状态 */
  status: string
  /** 有效期 */
  validUntil?: string
  /** 备注 */
  remark?: string
  /** 创建时间 */
  createdAt: string
  /** 询价单 */
  rfq?: RfqRecord
  /** 供应商 */
  supplier?: SupplierRecord
}

/** 询价单记录 */
export interface RfqRecord {
  /** 询价单 ID */
  id: string
  /** 询价单号 */
  rfqNo: string
  /** 关联申请 ID */
  requestId?: string
  /** 标题 */
  title: string
  /** 状态 */
  status: string
  /** 截止时间 */
  deadline?: string
  /** 物料明细 */
  items: RfqItemRecord[]
  /** 创建时间 */
  createdAt: string
  /** 关联采购申请 */
  request?: PurchaseRequestRecord
  /** 报价列表 */
  quotations?: QuotationRecord[]
}

/** 订单行项目 */
export interface OrderItemRecord {
  /** 物料 ID */
  materialId: string
  /** 物料名称 */
  materialName?: string
  /** 数量 */
  quantity: number
  /** 单价 */
  unitPrice?: number
  /** 金额 */
  amount?: number
}

/** 采购订单记录 */
export interface OrderRecord {
  /** 订单列表返回尚可登记的发票金额 */
  billableAmount?: string
  /** 订单 ID */
  id: string
  /** 订单号 */
  orderNo: string
  /** 供应商 ID */
  supplierId: string
  /** 状态 */
  status: string
  /** 总金额 */
  totalAmount: string
  /** 预计到货日期 */
  expectedDate?: string
  /** 订单明细 */
  items: OrderItemRecord[]
  /** 创建时间 */
  createdAt: string
  /** 供应商 */
  supplier?: SupplierRecord
  /** 关联报价 */
  quotation?: QuotationRecord
}

/** 库存流水记录 */
export interface StockMovementRecord {
  /** 流水 ID */
  id: string
  /** 物料 ID */
  materialId: string
  /** 流水类型 */
  type: string
  /** 数量 */
  quantity: string
  /** 关联单号 */
  referenceNo?: string
  /** 备注 */
  remark?: string
  /** 创建时间 */
  createdAt: string
  /** 物料 */
  material?: MaterialRecord
}

/** 采购发票记录 */
export interface InvoiceRecord {
  /** 发票 ID */
  id: string
  /** 发票号 */
  invoiceNo: string
  /** 订单 ID */
  orderId: string
  /** 发票金额 */
  amount: string
  /** 发票未付余额，由服务端根据付款流水计算 */
  remainingAmount?: string
  /** 税额 */
  taxAmount: string
  /** 状态 */
  status: string
  /** 开票时间 */
  issuedAt?: string
  /** 备注 */
  remark?: string
  /** 创建时间 */
  createdAt: string
  /** 关联订单 */
  order?: OrderRecord
}

/** 付款记录 */
export interface PaymentRecord {
  /** 付款 ID */
  id: string
  /** 付款单号 */
  paymentNo: string
  /** 发票 ID */
  invoiceId: string
  /** 付款金额 */
  amount: string
  /** 付款方式 */
  method: string
  /** 状态 */
  status: string
  /** 付款时间 */
  paidAt?: string
  /** 创建时间 */
  createdAt: string
  /** 关联发票 */
  invoice?: InvoiceRecord
}

/** 供应商接口 */
export const supplierApi = {
  /** 查询供应商列表 */
  list: (keyword?: string) =>
    get<PageData<SupplierRecord>>('/suppliers', keyword ? { keyword } : undefined),
  /** 创建供应商 */
  create: (data: Record<string, unknown>) => post<SupplierRecord>('/suppliers', data)
}

/** 物料接口 */
export const materialApi = {
  /** 查询物料列表 */
  list: (keyword?: string) =>
    get<PageData<MaterialRecord>>('/materials', keyword ? { keyword } : undefined),
  /** 创建物料 */
  create: (data: Record<string, unknown>) => post<MaterialRecord>('/materials', data)
}

/** 采购申请接口 */
export const purchaseRequestApi = {
  /** 查询申请列表 */
  list: () => get<PageData<PurchaseRequestRecord>>('/purchase-requests'),
  /** 创建申请 */
  create: (data: Record<string, unknown>) => post<PurchaseRequestRecord>('/purchase-requests', data),
  /** 提交申请 */
  submit: (id: string) => post<PurchaseRequestRecord>(`/purchase-requests/${id}/submit`),
  /** 审批通过 */
  approve: (id: string, comment?: string) => post<PurchaseRequestRecord>(`/purchase-requests/${id}/approve`, { comment }),
  /** 驳回申请 */
  reject: (id: string, comment: string) => post<PurchaseRequestRecord>(`/purchase-requests/${id}/reject`, { comment }),
  /** 修改被驳回的申请后直接重新提交 */
  resubmit: (id: string, data: Record<string, unknown>) => post<PurchaseRequestRecord>(`/purchase-requests/${id}/resubmit`, data)
}

/** 询价单接口 */
export const rfqApi = {
  /** 查询询价单列表 */
  list: () => get<PageData<RfqRecord>>('/rfqs'),
  /** 创建询价单 */
  create: (data: Record<string, unknown>) => post<RfqRecord>('/rfqs', data),
  /** 发送询价单 */
  send: (id: string) => post<RfqRecord>(`/rfqs/${id}/send`),
  /** 关闭询价单 */
  close: (id: string) => post<RfqRecord>(`/rfqs/${id}/close`)
}

/** 供应商报价接口 */
export const quotationApi = {
  /** 查询报价列表 */
  list: (rfqId?: string) =>
    get<PageData<QuotationRecord>>('/quotations', rfqId ? { rfqId } : undefined),
  /** 创建报价 */
  create: (data: Record<string, unknown>) => post<QuotationRecord>('/quotations', data),
  /** 选中报价 */
  select: (id: string) => post<QuotationRecord>(`/quotations/${id}/select`),
  /** 淘汰报价 */
  reject: (id: string) => post<QuotationRecord>(`/quotations/${id}/reject`)
}

/** 采购订单接口 */
export const orderApi = {
  /** 查询订单列表 */
  list: () => get<PageData<OrderRecord>>('/orders'),
  /** 由选中报价生成订单 */
  fromQuotation: (quotationId: string) =>
    post<OrderRecord>(`/orders/from-quotation/${quotationId}`),
  /** 确认订单 */
  confirm: (id: string) => post<OrderRecord>(`/orders/${id}/confirm`),
  /** 采购入库 */
  receive: (id: string) => post<OrderRecord>(`/orders/${id}/receive`)
}

/** 库存接口 */
export const inventoryApi = {
  /** 查询库存流水 */
  movements: () => get<PageData<StockMovementRecord>>('/inventory/movements'),
  /** 创建库存流水 */
  create: (data: Record<string, unknown>) =>
    post<StockMovementRecord>('/inventory/movements', data)
}

/** 采购发票接口 */
export const invoiceApi = {
  /** 查询发票列表 */
  list: () => get<PageData<InvoiceRecord>>('/invoices'),
  /** 登记发票 */
  create: (data: Record<string, unknown>) => post<InvoiceRecord>('/invoices', data)
}

/** 付款接口 */
export const paymentApi = {
  /** 查询付款列表 */
  list: () => get<PageData<PaymentRecord>>('/payments'),
  /** 登记付款 */
  create: (data: Record<string, unknown>) => post<PaymentRecord>('/payments', data)
}

/** 审批记录 */
export interface ApprovalRecord {
  /** 记录 ID */
  id: string
  /** 采购申请 ID */
  requestId: string
  /** 申请单号 */
  requestNo: string
  /** 申请标题 */
  title: string
  /** 审批人名称 */
  approverName: string
  /** 审批步骤 */
  step: number
  /** 审批动作 */
  action: string
  /** 审批意见 */
  comment?: string
  /** 审批时间 */
  createdAt: string
}

/** 审批中心接口 */
export const approvalApi = {
  /** 查询待审批申请 */
  pending: () => get<PageData<PurchaseRequestRecord>>('/approvals/pending'),
  /** 查询审批历史 */
  records: () => get<ApprovalRecord[]>('/approvals/records')
}

/** 工作台汇总数据 */
export interface DashboardSummary {
  /** 各阶段数据量 */
  counts: {
    requests: number
    rfqs: number
    quotations: number
    orders: number
    movements: number
    invoices: number
    payments: number
  }
  /** 待审批数量 */
  pendingCount: number
  /** 订单总金额 */
  orderAmount: number
  /** 已付款金额 */
  paidAmount: number
  /** 申请状态分布 */
  statusDistribution: Array<{ status: string; count: number }>
  /** 近 7 天申请趋势 */
  trend: Array<{ date: string; count: number; amount: number }>
  /** 最近申请 */
  latestRequests: Array<{
    id: string
    requestNo: string
    title: string
    status: string
    totalAmount: number
    createdAt: string
  }>
}

/** 工作台接口 */
export const dashboardApi = {
  /** 一次请求获取首页全部统计指标 */
  summary: () => get<DashboardSummary>('/dashboard/summary')
}
