import { BadRequestException, Injectable, NotFoundException } from '@nestjs/common'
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
        include: { supplier: true, quotation: true, rfq: true },
        orderBy: { createdAt: 'desc' },
        take: 100
      }),
      this.prisma.purchaseOrder.count()
    ])
    return { items, total, page: 1, pageSize: 100 }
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
  confirm(id: string) {
    return this.prisma.purchaseOrder.update({ where: { id }, data: { status: 'confirmed' } })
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
    if (['received', 'invoiced', 'paid'].includes(order.status)) {
      throw new BadRequestException('订单已入库，请勿重复操作')
    }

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

    await this.prisma.$transaction([
      ...movements.map((movement) => this.prisma.stockMovement.create({ data: movement })),
      this.prisma.purchaseOrder.update({ where: { id }, data: { status: 'received' } })
    ])

    if (order.requestId) {
      await this.prisma.purchaseRequest.update({
        where: { id: order.requestId },
        data: { status: 'received' }
      })
    }

    return this.prisma.purchaseOrder.findUnique({
      where: { id },
      include: { supplier: true, invoices: true }
    })
  }
}
