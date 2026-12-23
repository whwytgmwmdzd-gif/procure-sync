import { BadRequestException, ConflictException, Injectable, NotFoundException } from '@nestjs/common'
import { Prisma } from '@prisma/client'

import type { AuthUser } from '../../common/auth/auth-user'
import { assertDepartmentAccess, departmentWhere } from '../../common/auth/department-scope'
import { createDocumentNo } from '../../common/utils/document-number'
import { recalculateOrderStatus } from '../../common/utils/settlement'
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
  async findAll(user: AuthUser) {
    const where = departmentWhere(user)
    const [items, total] = await Promise.all([
      this.prisma.purchaseInvoice.findMany({
        where,
        include: { order: { include: { supplier: true } }, payments: { select: { amount: true } } },
        orderBy: { createdAt: 'desc' },
        take: 100
      }),
      this.prisma.purchaseInvoice.count({ where })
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
  async create(dto: CreateInvoiceDto, user: AuthUser) {
    if ((dto.taxAmount ?? 0) > dto.amount) throw new BadRequestException('税额不能超过发票金额')
    const orderScope = await this.prisma.purchaseOrder.findUnique({
      where: { id: dto.orderId },
      select: { department: true }
    })
    if (!orderScope) throw new BadRequestException('只能为已入库且未结清的订单开票')
    assertDepartmentAccess(user, orderScope.department, '采购订单')
    const invoiceNo = dto.invoiceNo?.trim() || createDocumentNo('INV')
    try {
      return await this.prisma.$transaction(async (tx) => {
        // 付款也先锁订单，防止并发开票和结清互相覆盖。
        const claimed = await tx.purchaseOrder.updateMany({
          where: {
            id: dto.orderId,
            status: { in: ['received', 'invoiced'] },
            department: orderScope.department
          },
          data: { status: 'invoiced' }
        })
        if (!claimed.count) throw new BadRequestException('只能为已入库且未结清的订单开票')
        const order = await tx.purchaseOrder.findUniqueOrThrow({ where: { id: dto.orderId } })
        const billed = await tx.purchaseInvoice.aggregate({ where: { orderId: order.id }, _sum: { amount: true } })
        if (order.totalAmount.minus(billed._sum.amount ?? 0).lt(dto.amount)) {
          throw new BadRequestException('发票金额超过订单剩余可开票金额')
        }
        return tx.purchaseInvoice.create({
          data: {
            invoiceNo, orderId: order.id, department: order.department, amount: dto.amount,
            taxAmount: dto.taxAmount ?? 0, status: 'issued', issuedAt: new Date(), remark: dto.remark?.trim()
          },
          include: { order: { include: { supplier: true } } }
        })
      })
    } catch (error) {
      if (error instanceof Prisma.PrismaClientKnownRequestError && error.code === 'P2002') {
        throw new ConflictException(`发票号已存在：${invoiceNo}`)
      }
      throw error
    }
  }

  /**
   * 修改尚未付款的发票，并重新核对订单可开票余额
   * @param id 发票 ID
   * @param dto 修改后的发票字段
   * @returns 更新后的发票
   */
  async update(id: string, dto: CreateInvoiceDto, user: AuthUser) {
    const existing = await this.prisma.purchaseInvoice.findUnique({
      where: { id },
      include: {
        _count: { select: { payments: true } }
      }
    })
    if (!existing) throw new NotFoundException('发票不存在')
    assertDepartmentAccess(user, existing.department, '采购发票')
    if (existing.orderId !== dto.orderId) {
      throw new BadRequestException('发票不能更换关联订单')
    }
    if (existing._count.payments || existing.status !== 'issued') {
      throw new ConflictException('已有付款记录的发票不能修改')
    }
    if ((dto.taxAmount ?? 0) > dto.amount) {
      throw new BadRequestException('税额不能超过发票金额')
    }
    const invoiceNo = dto.invoiceNo?.trim() || existing.invoiceNo
    try {
      return await this.prisma.$transaction(async (tx) => {
        const claimed = await tx.purchaseOrder.updateMany({
          where: {
            id: existing.orderId,
            status: { in: ['received', 'invoiced'] },
            department: existing.department
          },
          data: { status: 'invoiced' }
        })
        if (!claimed.count) throw new BadRequestException('订单当前状态不允许修改发票')
        const paymentCount = await tx.payment.count({ where: { invoiceId: id } })
        if (paymentCount) throw new ConflictException('已有付款记录的发票不能修改')
        const order = await tx.purchaseOrder.findUniqueOrThrow({ where: { id: existing.orderId } })
        const billed = await tx.purchaseInvoice.aggregate({
          where: { orderId: order.id, id: { not: id } },
          _sum: { amount: true }
        })
        if (order.totalAmount.minus(billed._sum.amount ?? 0).lt(dto.amount)) {
          throw new BadRequestException('发票金额超过订单剩余可开票金额')
        }
        return tx.purchaseInvoice.update({
          where: { id },
          data: {
            invoiceNo,
            amount: dto.amount,
            taxAmount: dto.taxAmount ?? 0,
            remark: dto.remark?.trim() || null
          },
          include: { order: { include: { supplier: true } } }
        })
      })
    } catch (error) {
      if (error instanceof Prisma.PrismaClientKnownRequestError && error.code === 'P2002') {
        throw new ConflictException(`发票号已存在：${invoiceNo}`)
      }
      throw error
    }
  }

  /**
   * 删除尚未付款的发票并恢复订单可开票状态
   * @param id 发票 ID
   * @returns 删除结果
   */
  async remove(id: string, user: AuthUser): Promise<{ success: boolean }> {
    const existing = await this.prisma.purchaseInvoice.findUnique({
      where: { id },
      include: { _count: { select: { payments: true } } }
    })
    if (!existing) throw new NotFoundException('发票不存在')
    assertDepartmentAccess(user, existing.department, '采购发票')
    if (existing._count.payments || existing.status !== 'issued') {
      throw new ConflictException('已有付款记录的发票不能删除')
    }
    await this.prisma.$transaction(async (tx) => {
      const claimed = await tx.purchaseOrder.updateMany({
        where: {
          id: existing.orderId,
          status: { in: ['received', 'invoiced'] },
          department: existing.department
        },
        data: { status: 'invoiced' }
      })
      if (!claimed.count) throw new ConflictException('订单状态已变化，请刷新后重试')
      const paymentCount = await tx.payment.count({ where: { invoiceId: id } })
      if (paymentCount) throw new ConflictException('已有付款记录的发票不能删除')
      await tx.purchaseInvoice.delete({ where: { id } })
      await recalculateOrderStatus(tx, existing.orderId)
    })
    return { success: true }
  }
}
