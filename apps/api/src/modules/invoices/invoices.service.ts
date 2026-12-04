import { BadRequestException, Injectable } from '@nestjs/common'

import { createDocumentNo } from '../../common/utils/document-number'
import { PrismaService } from '../../prisma/prisma.service'
import type { CreateInvoiceDto } from './dto/create-invoice.dto'

/** 采购发票服务：按订单登记发票 */
@Injectable()
export class InvoicesService {
  /** 注入数据库客户端 */
  constructor(private readonly prisma: PrismaService) {}

  /**
   * 查询发票列表
   * @returns 分页结果
   */
  async findAll() {
    const [items, total] = await Promise.all([
      this.prisma.purchaseInvoice.findMany({
        include: { order: { include: { supplier: true } }, payments: { select: { amount: true } } },
        orderBy: { createdAt: 'desc' },
        take: 100
      }),
      this.prisma.purchaseInvoice.count()
    ])
    return { items: items.map(({ payments, ...invoice }) => ({
      ...invoice,
      /** 付款页面只需余额，不暴露每笔付款详情 */
      remainingAmount: payments.reduce((balance, payment) => balance.minus(payment.amount), invoice.amount).toFixed(2)
    })), total, page: 1, pageSize: 100 }
  }

  /**
   * 登记采购发票
   * @param dto 发票参数
   * @returns 新建发票
   */
  async create(dto: CreateInvoiceDto) {
    if ((dto.taxAmount ?? 0) > dto.amount) throw new BadRequestException('税额不能超过发票金额')
    return this.prisma.$transaction(async (tx) => {
      // 付款也先锁订单，防止并发开票和结清互相覆盖。
      const claimed = await tx.purchaseOrder.updateMany({
        where: { id: dto.orderId, status: { in: ['received', 'invoiced'] } }, data: { status: 'invoiced' }
      })
      if (!claimed.count) throw new BadRequestException('只能为已入库且未结清的订单开票')
      const order = await tx.purchaseOrder.findUniqueOrThrow({ where: { id: dto.orderId } })
      const billed = await tx.purchaseInvoice.aggregate({ where: { orderId: order.id }, _sum: { amount: true } })
      if (order.totalAmount.minus(billed._sum.amount ?? 0).lt(dto.amount)) {
        throw new BadRequestException('发票金额超过订单剩余可开票金额')
      }
      return tx.purchaseInvoice.create({
        data: {
          invoiceNo: dto.invoiceNo || createDocumentNo('INV'), orderId: order.id, amount: dto.amount,
          taxAmount: dto.taxAmount ?? 0, status: 'issued', issuedAt: new Date(), remark: dto.remark
        },
        include: { order: { include: { supplier: true } } }
      })
    })
  }
}
