import { BadRequestException, Injectable, NotFoundException } from '@nestjs/common'
import { Prisma } from '@prisma/client'

import { createDocumentNo } from '../../common/utils/document-number'
import { PrismaService } from '../../prisma/prisma.service'
import type { CreateQuotationDto } from './dto/create-quotation.dto'

/** 供应商报价服务：录入报价并支持比价选中 */
@Injectable()
export class QuotationsService {
  /** 注入数据库客户端 */
  constructor(private readonly prisma: PrismaService) {}

  /**
   * 查询报价列表
   * @param rfqId 可选询价单过滤条件
   * @returns 分页结果，按金额升序便于比价
   */
  async findAll(rfqId?: string) {
    const where = rfqId ? { rfqId } : undefined
    const [items, total] = await Promise.all([
      this.prisma.quotation.findMany({
        where,
        include: { rfq: true, supplier: true },
        orderBy: { totalAmount: 'asc' },
        take: 100
      }),
      this.prisma.quotation.count({ where })
    ])
    return { items, total, page: 1, pageSize: 100 }
  }

  /**
   * 创建供应商报价
   * @param dto 创建参数
   * @returns 新建报价
   */
  async create(dto: CreateQuotationDto) {
    const [rfq, supplier] = await Promise.all([
      this.prisma.rfq.findUnique({ where: { id: dto.rfqId } }),
      this.prisma.supplier.findUnique({ where: { id: dto.supplierId } })
    ])
    if (!rfq) {
      throw new BadRequestException('询价单不存在')
    }
    if (!supplier) {
      throw new BadRequestException('供应商不存在')
    }

    const quotation = await this.prisma.quotation.create({
      data: {
        quotationNo: createDocumentNo('QT'),
        rfqId: dto.rfqId,
        supplierId: dto.supplierId,
        totalAmount: dto.totalAmount,
        validUntil: dto.validUntil ? new Date(dto.validUntil) : undefined,
        remark: dto.remark,
        items: rfq.items as Prisma.InputJsonValue,
        status: 'submitted'
      },
      include: { rfq: true, supplier: true }
    })

    await this.prisma.rfq.update({ where: { id: dto.rfqId }, data: { status: 'quoting' } })
    return quotation
  }

  /**
   * 选中报价：同询价单下其他报价自动淘汰
   * @param id 报价 ID
   * @returns 选中的报价
   */
  async select(id: string) {
    const quotation = await this.prisma.quotation.findUnique({ where: { id } })
    if (!quotation) {
      throw new NotFoundException('报价不存在')
    }

    await this.prisma.$transaction([
      this.prisma.quotation.update({ where: { id }, data: { status: 'selected' } }),
      this.prisma.quotation.updateMany({
        where: { rfqId: quotation.rfqId, id: { not: id } },
        data: { status: 'rejected' }
      }),
      this.prisma.rfq.update({ where: { id: quotation.rfqId }, data: { status: 'closed' } })
    ])

    return this.prisma.quotation.findUnique({
      where: { id },
      include: { rfq: true, supplier: true }
    })
  }

  /**
   * 淘汰报价
   * @param id 报价 ID
   * @returns 更新后的报价
   */
  reject(id: string) {
    return this.prisma.quotation.update({ where: { id }, data: { status: 'rejected' } })
  }
}
