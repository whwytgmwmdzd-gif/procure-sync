import {
  BadRequestException,
  ConflictException,
  ForbiddenException,
  Injectable,
  NotFoundException
} from '@nestjs/common'
import type { Prisma } from '@prisma/client'

import { canPermission, type AuthUser } from '../../common/auth/auth-user'
import {
  assertDepartmentAccess,
  departmentWhere,
  resolveWriteDepartment
} from '../../common/auth/department-scope'
import { createDocumentNo } from '../../common/utils/document-number'
import { PrismaService } from '../../prisma/prisma.service'
import type { CreateOrderDto } from './dto/create-order.dto'

/** 采购订单服务：由选中报价生成订单，并处理确认与入库 */
@Injectable()
export class OrdersService {
  /** 注入数据库客户端 */
  constructor(private readonly prisma: PrismaService) {}

  /**
   * 查询订单列表
   * @param status 可选订单状态
   * @param keyword 可选单号或供应商关键字
   * @returns 分页结果
   */
  async findAll(status: string | undefined, keyword: string | undefined, user: AuthUser) {
    // 部门、状态与关键字通过 AND 合并，避免关键字 OR 覆盖行级隔离。
    const conditions: Prisma.PurchaseOrderWhereInput[] = [departmentWhere(user)]
    if (status) conditions.push({ status })
    if (keyword) {
      conditions.push({
        OR: [
          { orderNo: { contains: keyword, mode: 'insensitive' } },
          { supplier: { name: { contains: keyword, mode: 'insensitive' } } }
        ]
      })
    }
    const where: Prisma.PurchaseOrderWhereInput = { AND: conditions }
    const [items, total] = await Promise.all([
      this.prisma.purchaseOrder.findMany({
        where,
        include: { supplier: true, quotation: true, rfq: true, invoices: { select: { amount: true } } },
        orderBy: { createdAt: 'desc' },
        take: 100
      }),
      this.prisma.purchaseOrder.count({ where })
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
  async findOne(id: string, user: AuthUser) {
    const order = await this.prisma.purchaseOrder.findUnique({
      where: { id },
      include: { supplier: true, quotation: true, rfq: true, invoices: true }
    })
    if (!order) {
      throw new NotFoundException('采购订单不存在')
    }
    assertDepartmentAccess(user, order.department, '采购订单')
    return order
  }

  /**
   * 管理员直接创建采购单
   * @param dto 采购单表头和明细
   * @param user 当前登录用户
   * @returns 新建采购单
   */
  async create(dto: CreateOrderDto, user: AuthUser) {
    if (!canPermission(user, 'orders:create')) {
      throw new ForbiddenException('当前账号没有直接创建采购单的权限')
    }

    const { items, totalAmount, expectedDate } = await this.buildOrderPayload(dto, user)

    let department: string
    if (dto.requestId) {
      const request = await this.prisma.purchaseRequest.findUnique({
        where: { id: dto.requestId },
        select: { id: true, department: true }
      })
      if (!request) throw new BadRequestException('采购申请不存在')
      assertDepartmentAccess(user, request.department, '采购申请')
      department = request.department
    } else {
      department = resolveWriteDepartment(user, dto.department)
    }

    return this.prisma.purchaseOrder.create({
      data: {
        orderNo: createDocumentNo('PO'),
        requestId: dto.requestId,
        supplierId: dto.supplierId,
        department,
        status: 'draft',
        totalAmount,
        expectedDate,
        items
      },
      include: { supplier: true }
    })
  }

  /**
   * 修改尚未确认的草稿订单
   * @param id 订单 ID
   * @param dto 供应商、预计日期与明细
   * @returns 更新后的订单
   */
  async update(id: string, dto: CreateOrderDto, user: AuthUser) {
    const existing = await this.prisma.purchaseOrder.findUnique({
      where: { id },
      include: { _count: { select: { invoices: true } } }
    })
    if (!existing) throw new NotFoundException('采购订单不存在')
    assertDepartmentAccess(user, existing.department, '采购订单')
    if (existing.status !== 'draft') {
      throw new ConflictException('只有草稿订单可以修改')
    }
    if (existing._count.invoices) {
      throw new ConflictException('订单已登记发票，不能修改')
    }
    const { items, totalAmount, expectedDate } = await this.buildOrderPayload(dto, user)
    const department = resolveWriteDepartment(
      user,
      dto.department,
      existing.department
    )
    const result = await this.prisma.purchaseOrder.updateMany({
      where: { id, status: 'draft', department: existing.department },
      data: {
        supplierId: dto.supplierId,
        department,
        totalAmount,
        expectedDate,
        items: items as unknown as Prisma.InputJsonValue
      }
    })
    if (!result.count) throw new ConflictException('订单状态已变化，请刷新后重试')
    return this.findOne(id, user)
  }

  /**
   * 删除没有发票的草稿订单，并释放由该订单占用的采购申请状态
   * @param id 订单 ID
   * @returns 删除结果
   */
  async remove(id: string, user: AuthUser): Promise<{ success: boolean }> {
    const existing = await this.prisma.purchaseOrder.findUnique({
      where: { id },
      include: { _count: { select: { invoices: true } } }
    })
    if (!existing) throw new NotFoundException('采购订单不存在')
    assertDepartmentAccess(user, existing.department, '采购订单')
    if (existing.status !== 'draft') {
      throw new ConflictException('只有草稿订单可以删除')
    }
    if (existing._count.invoices) {
      throw new ConflictException('订单已登记发票，不能删除')
    }

    await this.prisma.$transaction(async (transaction) => {
      const deleted = await transaction.purchaseOrder.deleteMany({
        where: { id, status: 'draft', department: existing.department }
      })
      if (!deleted.count) throw new ConflictException('订单状态已变化，请刷新后重试')
      if (existing.requestId) {
        const remainingOrders = await transaction.purchaseOrder.count({
          where: { requestId: existing.requestId }
        })
        if (!remainingOrders) {
          await transaction.purchaseRequest.updateMany({
            where: { id: existing.requestId, status: 'ordered' },
            data: { status: 'approved' }
          })
        }
      }
    })
    return { success: true }
  }

  /**
   * 根据选中报价生成采购订单
   * @param quotationId 报价 ID
   * @returns 新建订单
   */
  async createFromQuotation(quotationId: string, user: AuthUser) {
    const quotation = await this.prisma.quotation.findUnique({
      where: { id: quotationId },
      include: { rfq: true, supplier: { select: { department: true } } }
    })
    if (!quotation) {
      throw new NotFoundException('报价不存在')
    }
    assertDepartmentAccess(user, quotation.department, '供应商报价')
    assertDepartmentAccess(user, quotation.rfq.department, '询价单')
    assertDepartmentAccess(user, quotation.supplier.department, '供应商')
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
        department: resolveWriteDepartment(
          user,
          quotation.department,
          quotation.department
        ),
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
  async confirm(id: string, user: AuthUser) {
    const existing = await this.prisma.purchaseOrder.findUnique({
      where: { id },
      select: { id: true, department: true }
    })
    if (!existing) throw new NotFoundException('采购订单不存在')
    assertDepartmentAccess(user, existing.department, '采购订单')
    const result = await this.prisma.purchaseOrder.updateMany({
      where: { id, status: 'draft', department: existing.department },
      data: { status: 'confirmed' }
    })
    if (!result.count) throw new ConflictException('订单不存在或已被处理，请刷新后重试')
    return this.prisma.purchaseOrder.findUniqueOrThrow({ where: { id } })
  }

  /**
   * 采购入库：按订单明细写入库存流水
   * @param id 订单 ID
   * @returns 更新后的订单
   */
  async receive(id: string, user: AuthUser) {
    const order = await this.prisma.purchaseOrder.findUnique({ where: { id } })
    if (!order) {
      throw new NotFoundException('采购订单不存在')
    }
    assertDepartmentAccess(user, order.department, '采购订单')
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
        department: order.department,
        operatorId: user.id,
        remark: `采购入库：${item.materialName ?? ''}`.trim()
      }))
    if (!movements.length) {
      throw new BadRequestException('订单没有可入库的物料明细')
    }
    if (movements.some((movement) => !Number.isFinite(movement.quantity) || movement.quantity <= 0)) {
      throw new BadRequestException('订单入库数量必须大于零')
    }

    await this.prisma.$transaction(async (tx) => {
      const claimed = await tx.purchaseOrder.updateMany({
        where: { id, status: 'confirmed', department: order.department },
        data: { status: 'received' }
      })
      if (!claimed.count) throw new ConflictException('订单状态已变化，请刷新后重试')
      await Promise.all(movements.map((movement) => tx.stockMovement.create({ data: movement })))
      if (order.requestId) await tx.purchaseRequest.update({ where: { id: order.requestId }, data: { status: 'received' } })
    })

    return this.prisma.purchaseOrder.findUnique({
      where: { id },
      include: { supplier: true, invoices: true }
    })
  }

  /** 校验订单供应商、明细和日期并计算金额，创建与修改共用 */
  private async buildOrderPayload(dto: CreateOrderDto, user: AuthUser) {
    const supplier = await this.prisma.supplier.findUnique({
      where: { id: dto.supplierId },
      select: { id: true, department: true }
    })
    if (!supplier) throw new BadRequestException('供应商不存在')
    assertDepartmentAccess(user, supplier.department, '供应商')

    const materialIds = [...new Set(dto.items.map((item) => item.materialId))]
    const materials = await this.prisma.material.findMany({
      where: { id: { in: materialIds } },
      select: { id: true, code: true, name: true, unit: true }
    })
    const materialMap = new Map(materials.map((material) => [material.id, material]))
    if (materialMap.size !== materialIds.length) {
      throw new BadRequestException('采购明细包含不存在的物料')
    }

    const items = dto.items.map((item) => {
      const material = materialMap.get(item.materialId)
      return {
        materialId: item.materialId,
        materialCode: item.materialCode || material?.code || '',
        materialName: item.materialName || material?.name || '',
        unit: item.unit || material?.unit || '',
        quantity: item.quantity,
        unitPrice: item.unitPrice,
        amount: Number((item.quantity * item.unitPrice).toFixed(2)),
        remark: item.remark || ''
      }
    })
    const calculatedTotalAmount = Number(
      items.reduce((total, item) => total + item.amount, 0).toFixed(2)
    )
    // 报价单只提供整单总价时，明细单价可能来自询价估算，不能覆盖整单成交金额。
    const totalAmount =
      dto.totalAmount === undefined
        ? calculatedTotalAmount
        : Number(dto.totalAmount.toFixed(2))
    const expectedDate = dto.expectedDate ? new Date(dto.expectedDate) : null
    if (expectedDate && Number.isNaN(expectedDate.getTime())) {
      throw new BadRequestException('预计到货日期格式不正确')
    }
    return { items, totalAmount, expectedDate }
  }
}
