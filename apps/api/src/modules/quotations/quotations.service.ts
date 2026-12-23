import { BadRequestException, Injectable, NotFoundException } from '@nestjs/common'
import { Prisma } from '@prisma/client'

import type { AuthUser } from '../../common/auth/auth-user'
import {
  assertDepartmentAccess,
  departmentWhere,
  resolveWriteDepartment
} from '../../common/auth/department-scope'
import { createDocumentNo } from '../../common/utils/document-number'
import { PrismaService } from '../../prisma/prisma.service'
import type { CreateQuotationDto, UpdateQuotationDto } from './dto/create-quotation.dto'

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
  async findAll(rfqId: string | undefined, user: AuthUser) {
    const where: Prisma.QuotationWhereInput = {
      AND: [departmentWhere(user), rfqId ? { rfqId } : {}]
    }
    const [items, total] = await Promise.all([
      this.prisma.quotation.findMany({
        where,
        include: {
          rfq: true,
          supplier: true,
          purchaseOrder: { select: { id: true, orderNo: true } }
        },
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
  async create(dto: CreateQuotationDto, user: AuthUser) {
    return this.prisma.$transaction(async (tx) => {
      const rfq = await tx.rfq.findUnique({ where: { id: dto.rfqId } })
      if (!rfq) throw new BadRequestException('询价单不存在')
      assertDepartmentAccess(user, rfq.department, '询价单')
      // 与选标共用询价单行锁，关闭后的询价不能被迟到的报价重新打开。
      const claimed = await tx.rfq.updateMany({
        where: {
          id: dto.rfqId,
          status: { in: ['sent', 'quoting'] },
          department: rfq.department
        },
        data: { status: 'quoting' }
      })
      if (!claimed.count) throw new BadRequestException('询价单未发送或已关闭，不能录入报价')
      const supplier = await tx.supplier.findFirst({
        where: { id: dto.supplierId, status: 'enabled' }
      })
      if (!supplier) throw new BadRequestException('请选择已启用的供应商')
      assertDepartmentAccess(user, supplier.department, '供应商')
      const existing = await tx.quotation.findFirst({ where: { rfqId: rfq.id, supplierId: supplier.id, status: { not: 'rejected' } } })
      if (existing) throw new BadRequestException('该供应商已提交报价')
      return tx.quotation.create({
        data: { quotationNo: createDocumentNo('QT'), rfqId: rfq.id, supplierId: supplier.id,
          department: resolveWriteDepartment(user, rfq.department, rfq.department),
          totalAmount: dto.totalAmount, validUntil: dto.validUntil ? new Date(dto.validUntil) : undefined,
          remark: dto.remark, items: rfq.items as Prisma.InputJsonValue, status: 'submitted' },
        include: { rfq: true, supplier: true }
      })
    })
  }

  /**
   * 修改尚未选中或淘汰的供应商报价
   * @param id 报价 ID
   * @param dto 金额、有效期与备注
   * @returns 更新后的报价
   */
  async update(id: string, dto: UpdateQuotationDto, user: AuthUser) {
    const existing = await this.prisma.quotation.findUnique({ where: { id } })
    if (!existing) throw new NotFoundException('报价不存在')
    assertDepartmentAccess(user, existing.department, '供应商报价')
    if (existing.status !== 'submitted') {
      throw new BadRequestException('只有未处理的报价可以修改')
    }
    const result = await this.prisma.quotation.updateMany({
      where: { id, status: 'submitted', department: existing.department },
      data: {
        totalAmount: dto.totalAmount,
        validUntil: dto.validUntil ? new Date(dto.validUntil) : null,
        remark: dto.remark?.trim() || null
      }
    })
    if (!result.count) throw new BadRequestException('报价状态已变化，请刷新后重试')
    return this.prisma.quotation.findUniqueOrThrow({
      where: { id },
      include: {
        rfq: true,
        supplier: true,
        purchaseOrder: { select: { id: true, orderNo: true } }
      }
    })
  }

  /**
   * 删除尚未生成订单且未被选中的报价
   * @param id 报价 ID
   * @returns 删除结果
   */
  async remove(id: string, user: AuthUser): Promise<{ success: boolean }> {
    const existing = await this.prisma.quotation.findUnique({
      where: { id },
      include: { purchaseOrder: { select: { id: true } } }
    })
    if (!existing) throw new NotFoundException('报价不存在')
    assertDepartmentAccess(user, existing.department, '供应商报价')
    if (existing.status === 'selected') {
      throw new BadRequestException('已选中或已生成订单的报价不能删除')
    }
    if (existing.purchaseOrder) {
      throw new BadRequestException('已生成订单的报价不能删除')
    }
    await this.prisma.quotation.delete({ where: { id } })
    return { success: true }
  }

  /**
   * 选中报价：同询价单下其他报价自动淘汰
   * @param id 报价 ID
   * @returns 选中的报价
   */
  async select(id: string, user: AuthUser) {
    const quotation = await this.prisma.quotation.findUnique({ where: { id } })
    if (!quotation) {
      throw new NotFoundException('报价不存在')
    }
    assertDepartmentAccess(user, quotation.department, '供应商报价')

    return this.prisma.$transaction(async (tx) => {
      // 锁定所属询价单，保证并发点击时只有一份报价能够完成选中。
      await tx.$queryRaw<Array<{ id: string }>>(
        Prisma.sql`SELECT id FROM rfqs WHERE id = ${quotation.rfqId}::uuid FOR UPDATE`
      )
      const current = await tx.quotation.findUnique({ where: { id } })
      const selected = await tx.quotation.findFirst({
        where: { rfqId: quotation.rfqId, status: 'selected' },
        select: { id: true, quotationNo: true }
      })
      if (selected) {
        if (selected.id === id) {
          throw new BadRequestException(`报价 ${selected.quotationNo} 已经选中，无需重复操作`)
        }
        throw new BadRequestException(
          `该询价单已选中报价 ${selected.quotationNo}，不能重复选择其他报价`
        )
      }
      if (!current || current.status !== 'submitted') {
        throw new BadRequestException('只有未处理的报价可以选中')
      }

      // 关闭询价停止收新报价，但已收的报价仍可评选一次。
      await tx.rfq.update({ where: { id: quotation.rfqId }, data: { status: 'closed' } })
      const winner = await tx.quotation.updateMany({
        where: { id, status: 'submitted', department: quotation.department },
        data: { status: 'selected' }
      })
      if (!winner.count) throw new BadRequestException('只有未处理的报价可以选中')
      await tx.quotation.updateMany({
        where: { rfqId: quotation.rfqId, id: { not: id }, status: 'submitted' },
        data: { status: 'rejected' }
      })

      return tx.quotation.findUnique({
        where: { id },
        include: { rfq: true, supplier: true }
      })
    })
  }

  /**
   * 淘汰报价
   * @param id 报价 ID
   * @returns 更新后的报价
   */
  async reject(id: string, user: AuthUser) {
    const existing = await this.prisma.quotation.findUnique({
      where: { id },
      select: { id: true, department: true }
    })
    if (!existing) throw new BadRequestException('报价不存在')
    assertDepartmentAccess(user, existing.department, '供应商报价')
    const result = await this.prisma.quotation.updateMany({
      where: { id, status: 'submitted', department: existing.department },
      data: { status: 'rejected' }
    })
    if (!result.count) throw new BadRequestException('只有未处理的报价可以淘汰')
    return this.prisma.quotation.findUniqueOrThrow({ where: { id } })
  }
}
