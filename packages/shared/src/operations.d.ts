/** 物料结存；不同计量单位的数量不直接加总。 */
export interface StockBalanceDto {
  /** 物料标识 */
  id: string
  /** 业务编码 */
  code: string
  /** 物料名称 */
  name: string
  /** 分类名称 */
  category: string
  /** 计量单位 */
  unit: string
  /** 当前结存，调整流水按带符号增量计算 */
  quantity: number
  /** 未配置阈值时不推测安全库存 */
  safetyStock: number | null
  /** 是否低于已配置的安全库存 */
  lowStock: boolean
}

/** 驾驶舱响应统一统计口径；日期筛选只作用于趋势。 */
export interface OperationsDto {
  /** 服务端快照时间 */
  generatedAt: string
  /** 北京时间自然日窗口 */
  days: number
  /** 全量累计指标 */
  metrics: {
    /** 累计订单金额 */
    orderAmount: number
    /** 已登记付款金额 */
    paidAmount: number
    /** 已开票但未付款的金额 */
    outstandingAmount: number
    /** 待审批申请数量 */
    pendingRequests: number
    /** 已确认且尚未入库订单 */
    awaitingReceipt: number
    /** 超过预计到货时间的待入库订单 */
    overdueOrders: number
    /** 低于安全库存的启用物料数量 */
    lowStockCount: number
    /** 启用物料总数 */
    materialCount: number
  }
  /** 指定日期窗口内的每日金额 */
  trend: Array<{
    /** 北京时间日期 */
    date: string
    /** 新建订单金额 */
    orderAmount: number
    /** 登记的付款金额 */
    paidAmount: number
  }>
  /** 累计订单状态分布 */
  orderStatuses: Array<{
    /** 状态编码 */
    status: string
    /** 订单数量 */
    count: number
  }>
  /** 累计金额前五供应商 */
  suppliers: Array<{
    /** 供应商标识 */
    id: string
    /** 显示名称 */
    name: string
    /** 累计订单金额 */
    amount: number
    /** 订单数 */
    orders: number
  }>
  /** 预警优先、最多60项的结存摘要 */
  stock: StockBalanceDto[]
  /** 最近十条审批轨迹 */
  activity: Array<{
    /** 记录标识 */
    id: string
    /** 申请单号 */
    requestNo: string
    /** 申请标题 */
    title: string
    /** 经办人 */
    actor: string
    /** 审批动作 */
    action: string
    /** 处理时间 */
    createdAt: string
  }>
}
