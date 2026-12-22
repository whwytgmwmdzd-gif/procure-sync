import { Prisma } from '@prisma/client'

/**
 * 按全部付款流水重新计算单张发票状态
 * @param tx 当前事务客户端
 * @param invoiceId 发票 ID
 * @returns 计算后的发票状态
 */
export async function recalculateInvoiceStatus(
  tx: Prisma.TransactionClient,
  invoiceId: string
): Promise<string> {
  const invoice = await tx.purchaseInvoice.findUniqueOrThrow({
    where: { id: invoiceId },
    select: { amount: true, status: true }
  })
  const paid = await tx.payment.aggregate({
    where: { invoiceId },
    _sum: { amount: true }
  })
  const paidAmount = paid._sum.amount ?? new Prisma.Decimal(0)
  const status = paidAmount.lte(0)
    ? 'issued'
    : paidAmount.gte(invoice.amount)
      ? 'paid'
      : 'partially_paid'
  if (status !== invoice.status) {
    await tx.purchaseInvoice.update({ where: { id: invoiceId }, data: { status } })
  }
  return status
}

/**
 * 按发票与付款余额重新计算订单结算状态
 * 订单入库后只要仍有发票即保持 invoiced，全部金额结清后才标记 paid
 * @param tx 当前事务客户端
 * @param orderId 采购订单 ID
 * @returns 计算后的订单状态
 */
export async function recalculateOrderStatus(
  tx: Prisma.TransactionClient,
  orderId: string
): Promise<string> {
  const order = await tx.purchaseOrder.findUniqueOrThrow({
    where: { id: orderId },
    select: { totalAmount: true, status: true }
  })
  const invoices = await tx.purchaseInvoice.findMany({
    where: { orderId },
    select: { amount: true, status: true }
  })
  let nextStatus = order.status
  if (!invoices.length) {
    if (order.status === 'invoiced' || order.status === 'paid') nextStatus = 'received'
  } else {
    const paidInvoices = invoices.filter((invoice) => invoice.status === 'paid')
    const settledAmount = paidInvoices.reduce(
      (sum, invoice) => sum.plus(invoice.amount),
      new Prisma.Decimal(0)
    )
    nextStatus = settledAmount.gte(order.totalAmount) ? 'paid' : 'invoiced'
  }
  if (nextStatus !== order.status) {
    await tx.purchaseOrder.update({ where: { id: orderId }, data: { status: nextStatus } })
  }
  return nextStatus
}
