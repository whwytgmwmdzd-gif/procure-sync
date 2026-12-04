import { BadRequestException, Injectable } from '@nestjs/common'

import { createDocumentNo } from '../../common/utils/document-number'
import { PrismaService } from '../../prisma/prisma.service'
import type { CreatePaymentDto } from './dto/create-payment.dto'

/** 付款服务：登记付款并回写发票、订单状态 */
@Injectable()
export class PaymentsService {
  /** 注入数据库客户端 */
  constructor(private readonly prisma: PrismaService) {}

  /**
   * 查询付款列表
   * @returns 分页结果
   */
  async findAll() {
    const [items, total] = await Promise.all([
      this.prisma.payment.findMany({
        include: { invoice: { include: { order: true } } },
        orderBy: { createdAt: 'desc' },
        take: 100
      }),
      this.prisma.payment.count()
    ])
    return { items, total, page: 1, pageSize: 100 }
  }

  /**
   * 登记付款
   * @param dto 付款参数
   * @returns 新建付款记录
   */
  async create(dto: CreatePaymentDto) {
    const source = await this.prisma.purchaseInvoice.findUnique({ where: { id: dto.invoiceId }, select: { orderId: true } })
    if (!source) {
      throw new BadRequestException('发票不存在')
    }
    return this.prisma.$transaction(async (tx) => {
      // 同一订单的多张发票共享结清条件，先锁订单再核对未付余额。
      const claimed = await tx.purchaseOrder.updateMany({
        where: { id: source.orderId, status: 'invoiced' }, data: { status: 'invoiced' }
      })
      if (!claimed.count) throw new BadRequestException('该订单不在待付款状态')
      const invoice = await tx.purchaseInvoice.findUniqueOrThrow({ where: { id: dto.invoiceId } })
      const paid = await tx.payment.aggregate({ where: { invoiceId: invoice.id }, _sum: { amount: true } })
      const remaining = invoice.amount.minus(paid._sum.amount ?? 0)
      if (invoice.status === 'paid' || remaining.lt(dto.amount)) throw new BadRequestException('付款金额超过发票未付余额')
      await tx.purchaseInvoice.update({
        where: { id: invoice.id }, data: { status: remaining.eq(dto.amount) ? 'paid' : 'partially_paid' }
      })
      if (remaining.eq(dto.amount)) {
        const order = await tx.purchaseOrder.findUniqueOrThrow({ where: { id: source.orderId } })
        const settled = await tx.purchaseInvoice.aggregate({ where: { orderId: order.id, status: 'paid' }, _sum: { amount: true } })
        if (settled._sum.amount?.eq(order.totalAmount)) {
          await tx.purchaseOrder.update({ where: { id: order.id }, data: { status: 'paid' } })
        }
      }
      return tx.payment.create({
        data: { paymentNo: createDocumentNo('PAY'), invoiceId: invoice.id, amount: dto.amount,
          method: dto.method ?? 'bank', status: 'paid', paidAt: new Date(), remark: dto.remark },
        include: { invoice: { include: { order: true } } }
      })
    })
  }
}
