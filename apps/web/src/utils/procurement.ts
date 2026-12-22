/** 状态中文文案 */
const STATUS_TEXT: Record<string, string> = {
  draft: '草稿',
  submitted: '已提交',
  approved: '已审批',
  rejected: '已驳回',
  sent: '已发送',
  quoting: '报价中',
  closed: '已关闭',
  selected: '已选中',
  confirmed: '已确认',
  received: '已入库',
  ordered: '已下单',
  invoiced: '已开票',
  issued: '待付款',
  partially_paid: '部分付款',
  paid: '已付款',
  pending: '待处理'
}

/** 状态对应的标签颜色 */
const STATUS_TAG: Record<string, 'success' | 'warning' | 'info' | 'danger' | 'primary'> = {
  draft: 'info',
  submitted: 'warning',
  approved: 'success',
  rejected: 'danger',
  sent: 'warning',
  quoting: 'warning',
  closed: 'info',
  selected: 'success',
  confirmed: 'primary',
  received: 'success',
  ordered: 'primary',
  invoiced: 'warning',
  issued: 'warning',
  partially_paid: 'warning',
  paid: 'success',
  pending: 'info'
}

/**
 * 获取状态中文文案
 * @param status 状态编码
 * @returns 中文文案
 */
export function statusText(status: string): string {
  return STATUS_TEXT[status] ?? status
}

/**
 * 获取状态标签颜色
 * @param status 状态编码
 * @returns Element Plus 标签类型
 */
export function statusTagType(
  status: string
): 'success' | 'warning' | 'info' | 'danger' | 'primary' {
  return STATUS_TAG[status] ?? 'info'
}

/**
 * 金额格式化
 * @param value 金额值
 * @returns 两位小数字符串
 */
export function formatMoney(value: string | number | null | undefined): string {
  return Number(value ?? 0).toFixed(2)
}

/**
 * 数量格式化：库存和申请数量最多保留四位小数并去除无意义尾零
 * @param value 数量值
 * @returns 适合界面展示的数量文本
 */
export function formatQuantity(value: string | number | null | undefined): string {
  const numeric = Number(value ?? 0)
  if (!Number.isFinite(numeric)) {
    return '-'
  }
  return numeric.toLocaleString('zh-CN', { maximumFractionDigits: 4 })
}

/**
 * 时间格式化
 * @param value ISO 时间字符串
 * @returns 本地日期时间
 */
export function formatDateTime(value?: string | null): string {
  if (!value) {
    return '-'
  }
  return new Date(value).toLocaleString('zh-CN', { hour12: false })
}
