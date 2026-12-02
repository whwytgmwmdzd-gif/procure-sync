/**
 * 生成业务单号
 * @param prefix 单号前缀，例如 PR、RFQ、PO
 * @returns 前缀 + 时间戳 + 三位随机数
 */
export function createDocumentNo(prefix: string): string {
  const now = new Date()
  const pad = (value: number): string => String(value).padStart(2, '0')
  const stamp = [
    now.getFullYear(),
    pad(now.getMonth() + 1),
    pad(now.getDate()),
    pad(now.getHours()),
    pad(now.getMinutes()),
    pad(now.getSeconds())
  ].join('')

  return `${prefix}-${stamp}-${Math.floor(Math.random() * 900 + 100)}`
}
