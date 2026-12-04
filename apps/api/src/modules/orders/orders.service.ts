import { BadRequestException, ConflictException, Injectable, NotFoundException } from '@nestjs/common'
import type { Prisma } from '@prisma/client'

import { createDocumentNo } from '../../common/utils/document-number'
import { PrismaService } from '../../prisma/prisma.service'

/** 采购订单服务：由选中报价生成订单，并处理确认与入库 */
@Injectable()
export class OrdersService {
  /** 注入数据库客户端 */
  constructor(private readonly prisma: PrismaService) {}

  /**
   * 查询订单列表
   * @returns 分页结果
   */
  async findAll() {
    const [items, total] = await Promise.all([
      this.prisma.purchaseOrder.findMany({
        include: { supplier: true, quotation: true, rfq: true, invoices: { select: { amount: true } } },
        orderBy: { createdAt: 'desc' },
        take: 100
      }),
      this.prisma.purchaseOrder.count()
    ])
    return { items: items.map(({ invoices, ...order }) => ({
      ...order,
      /** 金额由订单全部发票计算，不受发票列表分页限制 */
      billableAmount: invoices.reduce((balance, invoice) => balance.minus(invoice.amount), order.totalAmount).toFixed(2)
    })), total, page: 1, pageSize: 100 }
  }

  /**
   * 查询订单详情
   * @param id 订单 ID
   * @returns 订单详情
   */
  async findOne(id: string) {
    const order = await this.prisma.purchaseOrder.findUnique({
      where: { id },
      include: { supplier: true, quotation: true, rfq: true, invoices: true }
    })
    if (!order) {
      throw new NotFoundException('采购订单不存在')
    }
    return order
  }

  /**
   * 根据选中报价生成采购订单
   * @param quotationId 报价 ID
   * @returns 新建订单
   */
  async createFromQuotation(quotationId: string) {
    const quotation = await this.prisma.quotation.findUnique({
      where: { id: quotationId },
      include: { rfq: true }
    })
    if (!quotation) {
      throw new NotFoundException('报价不存在')
    }
    if (quotation.status !== 'selected') {
      throw new BadRequestException('请先选中该报价')
    }

    const existing = await this.prisma.purchaseOrder.findUnique({ where: { quotationId } })
    if (existing) {
      throw new BadRequestException('该报价已生成采购订单')
    }

    const expectedDate = new Date()
    expectedDate.setDate(expectedDate.getDate() + 7)

    const order = await this.prisma.purchaseOrder.create({
      data: {
        orderNo: createDocumentNo('PO'),
        requestId: quotation.rfq.requestId,
        rfqId: quotation.rfqId,
        quotationId,
        supplierId: quotation.supplierId,
        status: 'draft',
        totalAmount: quotation.totalAmount,
        expectedDate,
        items: quotation.items as Prisma.InputJsonValue
      },
      include: { supplier: true, quotation: true }
    })

    if (quotation.rfq.requestId) {
      await this.prisma.purchaseRequest.update({
        where: { id: quotation.rfq.requestId },
        data: { status: 'ordered' }
      })
    }

    return order
  }

  /**
   * 确认采购订单
   * @param id 订单 ID
   * @returns 更新后的订单
   */
  async confirm(id: string) {
    const result = await this.prisma.purchaseOrder.updateMany({ where: { id, status: 'draft' }, data: { status: 'confirmed' } })
    if (!result.count) throw new ConflictException('订单不存在或已被处理，请刷新后重试')
    return this.prisma.purchaseOrder.findUniqueOrThrow({ where: { id } })
  }

  /**
   * 采购入库：按订单明细写入库存流水
   * @param id 订单 ID
   * @returns 更新后的订单
   */
  async receive(id: string) {
    const order = await this.prisma.purchaseOrder.findUnique({ where: { id } })
    if (!order) {
      throw new NotFoundException('采购订单不存在')
    }
    if (order.status !== 'confirmed') throw new BadRequestException('只有已确认的订单可以入库')

    const items = Array.isArray(order.items)
      ? (order.items as Array<{ materialId?: string; quantity?: number; materialName?: string }>)
      : []

    const movements = items
      .filter((item) => Boolean(item.materialId))
      .map((item) => ({
        materialId: item.materialId as string,
        type: 'IN',
        quantity: Number(item.quantity ?? 0),
        referenceNo: order.orderNo,
        remark: `采购入库：${item.materialName ?? ''}`.trim()
      }))

    await this.prisma.$transaction(async (tx) => {
      const claimed = await tx.purchaseOrder.updateMany({ where: { id, status: 'confirmed' }, data: { status: 'received' } })
      if (!claimed.count) throw new ConflictException('订单状态已变化，请刷新后重试')
      await Promise.all(movements.map((movement) => tx.stockMovement.create({ data: movement })))
      if (order.requestId) await tx.purchaseRequest.update({ where: { id: order.requestId }, data: { status: 'received' } })
    })

    return this.prisma.purchaseOrder.findUnique({
      where: { id },
      include: { supplier: true, invoices: true }
    })
  }
}
