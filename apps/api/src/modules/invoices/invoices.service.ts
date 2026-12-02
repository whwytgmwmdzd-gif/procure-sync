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
        include: { order: { include: { supplier: true } } },
        orderBy: { createdAt: 'desc' },
        take: 100
      }),
      this.prisma.purchaseInvoice.count()
    ])
    return { items, total, page: 1, pageSize: 100 }
  }

  /**
   * 登记采购发票
   * @param dto 发票参数
   * @returns 新建发票
   */
  async create(dto: CreateInvoiceDto) {
    const order = await this.prisma.purchaseOrder.findUnique({ where: { id: dto.orderId } })
    if (!order) {
      throw new BadRequestException('采购订单不存在')
    }
    if (!['received', 'invoiced'].includes(order.status)) {
      throw new BadRequestException('请先完成采购入库再登记发票')
    }

    const invoice = await this.prisma.purchaseInvoice.create({
      data: {
        invoiceNo: dto.invoiceNo || createDocumentNo('INV'),
        orderId: dto.orderId,
        amount: dto.amount,
        taxAmount: dto.taxAmount ?? 0,
        status: 'issued',
        issuedAt: new Date(),
        remark: dto.remark
      },
      include: { order: { include: { supplier: true } } }
    })

    await this.prisma.purchaseOrder.update({
      where: { id: dto.orderId },
      data: { status: 'invoiced' }
    })

    return invoice
  }
}
