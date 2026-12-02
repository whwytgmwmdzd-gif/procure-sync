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
    const invoice = await this.prisma.purchaseInvoice.findUnique({ where: { id: dto.invoiceId } })
    if (!invoice) {
      throw new BadRequestException('发票不存在')
    }
    if (invoice.status === 'paid') {
      throw new BadRequestException('该发票已完成付款')
    }

    const payment = await this.prisma.payment.create({
      data: {
        paymentNo: createDocumentNo('PAY'),
        invoiceId: dto.invoiceId,
        amount: dto.amount,
        method: dto.method ?? 'bank',
        status: 'paid',
        paidAt: new Date(),
        remark: dto.remark
      },
      include: { invoice: { include: { order: true } } }
    })

    const paidTotal = await this.prisma.payment.aggregate({
      where: { invoiceId: dto.invoiceId },
      _sum: { amount: true }
    })
    const paidAmount = Number(paidTotal._sum.amount ?? 0)

    if (paidAmount >= Number(invoice.amount)) {
      await this.prisma.$transaction([
        this.prisma.purchaseInvoice.update({
          where: { id: dto.invoiceId },
          data: { status: 'paid' }
        }),
        this.prisma.purchaseOrder.update({
          where: { id: invoice.orderId },
          data: { status: 'paid' }
        })
      ])
    }

    return payment
  }
}
