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
        include: { rfq: true, supplier: true, purchaseOrder: { select: { id: true } } },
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
    return this.prisma.$transaction(async (tx) => {
      // 与选标共用询价单行锁，关闭后的询价不能被迟到的报价重新打开。
      const claimed = await tx.rfq.updateMany({ where: { id: dto.rfqId, status: { in: ['sent', 'quoting'] } }, data: { status: 'quoting' } })
      if (!claimed.count) throw new BadRequestException('询价单未发送或已关闭，不能录入报价')
      const rfq = await tx.rfq.findUniqueOrThrow({ where: { id: dto.rfqId } })
      const supplier = await tx.supplier.findFirst({ where: { id: dto.supplierId, status: 'enabled' } })
      if (!supplier) throw new BadRequestException('请选择已启用的供应商')
      const existing = await tx.quotation.findFirst({ where: { rfqId: rfq.id, supplierId: supplier.id, status: { not: 'rejected' } } })
      if (existing) throw new BadRequestException('该供应商已提交报价')
      return tx.quotation.create({
        data: { quotationNo: createDocumentNo('QT'), rfqId: rfq.id, supplierId: supplier.id,
          totalAmount: dto.totalAmount, validUntil: dto.validUntil ? new Date(dto.validUntil) : undefined,
          remark: dto.remark, items: rfq.items as Prisma.InputJsonValue, status: 'submitted' },
        include: { rfq: true, supplier: true }
      })
    })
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

    await this.prisma.$transaction(async (tx) => {
      // 关闭询价停止收新报价，但已收的报价仍可评选一次。
      await tx.rfq.update({ where: { id: quotation.rfqId }, data: { status: 'closed' } })
      const winner = await tx.quotation.updateMany({ where: { id, status: 'submitted' }, data: { status: 'selected' } })
      if (!winner.count) throw new BadRequestException('只有未处理的报价可以选中')
      await tx.quotation.updateMany({
        where: { rfqId: quotation.rfqId, id: { not: id }, status: 'submitted' },
        data: { status: 'rejected' }
      })
    })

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
  async reject(id: string) {
    const result = await this.prisma.quotation.updateMany({ where: { id, status: 'submitted' }, data: { status: 'rejected' } })
    if (!result.count) throw new BadRequestException('只有未处理的报价可以淘汰')
    return this.prisma.quotation.findUniqueOrThrow({ where: { id } })
  }
}
