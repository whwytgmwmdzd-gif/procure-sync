import { BadRequestException, Injectable, NotFoundException } from '@nestjs/common'
import { Prisma } from '@prisma/client'

import type { AuthUser } from '../../common/auth/auth-user'
import { assertDepartmentAccess, departmentWhere } from '../../common/auth/department-scope'
import { createDocumentNo } from '../../common/utils/document-number'
import { recalculateInvoiceStatus, recalculateOrderStatus } from '../../common/utils/settlement'
import { PrismaService } from '../../prisma/prisma.service'
import type { CreatePaymentDto } from './dto/create-payment.dto'

/** 付款服务：登记、修改、删除付款并回写发票和订单状态 */
@Injectable()
export class PaymentsService {
  /** 注入数据库客户端 */
  constructor(private readonly prisma: PrismaService) {}

  /**
   * 查询付款列表
   * @returns 分页结果
   */
  async findAll(user: AuthUser) {
    const where = departmentWhere(user)
    const [items, total] = await Promise.all([
      this.prisma.payment.findMany({
        where,
        include: { invoice: { include: { order: { include: { supplier: true } } } } },
        orderBy: { createdAt: 'desc' },
        take: 100
      }),
      this.prisma.payment.count({ where })
    ])
    return { items, total, page: 1, pageSize: 100 }
  }

  /**
   * 登记付款并回写发票、订单状态
   * @param dto 付款参数
   * @returns 新建付款记录
   */
  async create(dto: CreatePaymentDto, user: AuthUser) {
    const source = await this.prisma.purchaseInvoice.findUnique({
      where: { id: dto.invoiceId },
      select: {
        orderId: true,
        department: true,
        order: { select: { department: true } }
      }
    })
    if (!source) throw new BadRequestException('发票不存在')
    assertDepartmentAccess(user, source.department, '采购发票')
    assertDepartmentAccess(user, source.order.department, '采购订单')

    return this.prisma.$transaction(async (tx) => {
      // 同一订单的多张发票共享结清条件，先锁订单再核对未付余额。
      const claimed = await tx.purchaseOrder.updateMany({
        where: {
          id: source.orderId,
          status: 'invoiced',
          department: source.order.department
        },
        data: { status: 'invoiced' }
      })
      if (!claimed.count) throw new BadRequestException('该订单不在待付款状态')
      const invoice = await tx.purchaseInvoice.findUniqueOrThrow({ where: { id: dto.invoiceId } })
      const paid = await tx.payment.aggregate({
        where: { invoiceId: invoice.id },
        _sum: { amount: true }
      })
      const remaining = invoice.amount.minus(paid._sum.amount ?? 0)
      if (invoice.status === 'paid' || remaining.lt(dto.amount)) {
        throw new BadRequestException('付款金额超过发票未付余额')
      }
      const created = await tx.payment.create({
        data: {
          paymentNo: createDocumentNo('PAY'),
          invoiceId: invoice.id,
          department: invoice.department,
          amount: dto.amount,
          method: dto.method ?? 'bank',
          status: 'paid',
          paidAt: new Date(),
          remark: dto.remark?.trim() || null
        }
      })
      await recalculateInvoiceStatus(tx, invoice.id)
      await recalculateOrderStatus(tx, source.orderId)
      return tx.payment.findUniqueOrThrow({
        where: { id: created.id },
        include: { invoice: { include: { order: true } } }
      })
    })
  }

  /**
   * 修改付款金额、方式与备注，并重算发票和订单状态
   * @param id 付款 ID
   * @param dto 修改后的付款字段
   * @returns 更新后的付款记录
   */
  async update(id: string, dto: CreatePaymentDto, user: AuthUser) {
    const existing = await this.prisma.payment.findUnique({
      where: { id },
      include: { invoice: { include: { order: { select: { department: true } } } } }
    })
    if (!existing) throw new NotFoundException('付款记录不存在')
    assertDepartmentAccess(user, existing.department, '付款记录')
    assertDepartmentAccess(user, existing.invoice.department, '采购发票')
    assertDepartmentAccess(user, existing.invoice.order.department, '采购订单')
    if (dto.invoiceId !== existing.invoiceId) {
      throw new BadRequestException('付款记录不能更换关联发票')
    }

    return this.prisma.$transaction(async (tx) => {
      await tx.$queryRaw(
        Prisma.sql`SELECT id FROM purchase_orders WHERE id = ${existing.invoice.orderId}::uuid FOR UPDATE`
      )
      const invoice = await tx.purchaseInvoice.findUniqueOrThrow({
        where: { id: existing.invoiceId }
      })
      const otherPaid = await tx.payment.aggregate({
        where: { invoiceId: invoice.id, id: { not: id } },
        _sum: { amount: true }
      })
      if ((otherPaid._sum.amount ?? new Prisma.Decimal(0)).plus(dto.amount).gt(invoice.amount)) {
        throw new BadRequestException('修改后的付款金额超过发票总额')
      }
      await tx.payment.update({
        where: { id },
        data: {
          amount: dto.amount,
          method: dto.method ?? existing.method,
          remark: dto.remark?.trim() || null
        }
      })
      await recalculateInvoiceStatus(tx, invoice.id)
      await recalculateOrderStatus(tx, existing.invoice.orderId)
      return tx.payment.findUniqueOrThrow({
        where: { id },
        include: { invoice: { include: { order: true } } }
      })
    })
  }

  /**
   * 删除付款记录并恢复发票、订单未付状态
   * @param id 付款 ID
   * @returns 删除结果
   */
  async remove(id: string, user: AuthUser): Promise<{ success: boolean }> {
    const existing = await this.prisma.payment.findUnique({
      where: { id },
      include: { invoice: { include: { order: { select: { department: true } } } } }
    })
    if (!existing) throw new NotFoundException('付款记录不存在')
    assertDepartmentAccess(user, existing.department, '付款记录')
    assertDepartmentAccess(user, existing.invoice.department, '采购发票')
    assertDepartmentAccess(user, existing.invoice.order.department, '采购订单')

    await this.prisma.$transaction(async (tx) => {
      await tx.$queryRaw(
        Prisma.sql`SELECT id FROM purchase_orders WHERE id = ${existing.invoice.orderId}::uuid FOR UPDATE`
      )
      await tx.payment.delete({ where: { id } })
      await recalculateInvoiceStatus(tx, existing.invoiceId)
      await recalculateOrderStatus(tx, existing.invoice.orderId)
    })
    return { success: true }
  }
}
