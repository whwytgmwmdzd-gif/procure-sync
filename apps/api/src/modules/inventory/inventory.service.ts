import { BadRequestException, ForbiddenException, Injectable, NotFoundException } from '@nestjs/common'
import { Prisma } from '@prisma/client'
import { canPermission, type AuthUser } from '../../common/auth/auth-user'
import {
  assertDepartmentAccess,
  departmentWhere,
  normalizeDepartment,
  resolveWriteDepartment
} from '../../common/auth/department-scope'

import { PrismaService } from '../../prisma/prisma.service'
import type { CreateStockMovementDto } from './dto/create-stock-movement.dto'

/** 库存服务：记录采购入库与手工库存流水 */
@Injectable()
export class InventoryService {
  /** 注入数据库客户端 */
  constructor(private readonly prisma: PrismaService) {}

  /**
   * 查询库存流水
   * @returns 分页结果
   */
  async findMovements(user: AuthUser) {
    const where = departmentWhere(user)
    const [items, total] = await Promise.all([
      this.prisma.stockMovement.findMany({
        where,
        include: { material: true },
        orderBy: { createdAt: 'desc' },
        take: 100
      }),
      this.prisma.stockMovement.count({ where })
    ])
    return { items, total, page: 1, pageSize: 100 }
  }

  /**
   * 查询物料当前结存、待入库数量与安全库存
   * @param keyword 物料编码或名称关键字
   * @returns 每个物料的结存、待入库、预计结存、安全库存与补库建议
   */
  async findSummary(keyword: string | undefined, user: AuthUser) {
    const where = keyword
      ? {
          OR: [{ code: { contains: keyword } }, { name: { contains: keyword } }]
        }
      : undefined
    const scope = departmentWhere(user)
    const [materials, sums, pendingOrders] = await Promise.all([
      this.prisma.material.findMany({ where, orderBy: { code: 'asc' }, take: 100 }),
      this.prisma.stockMovement.groupBy({
        by: ['materialId', 'type'],
        where: scope,
        _sum: { quantity: true }
      }),
      // 只有已确认且尚未入库的订单才属于待入库数量，草稿订单不能提前占用补库建议。
      this.prisma.purchaseOrder.findMany({
        where: { AND: [{ status: 'confirmed' }, scope] },
        select: { items: true }
      })
    ])
    const pendingInbound = this.collectPendingInbound(pendingOrders)

    // OUT 扣减，IN 与带符号的 ADJUST 累加，与库存流水的结存算法保持一致。
    const balances = new Map<string, Prisma.Decimal>()
    for (const row of sums) {
      const quantity = row._sum.quantity ?? new Prisma.Decimal(0)
      const delta = row.type === 'OUT' ? quantity.negated() : quantity
      balances.set(row.materialId, (balances.get(row.materialId) ?? new Prisma.Decimal(0)).plus(delta))
    }

    return {
      items: materials.map((material) => {
        const balance = balances.get(material.id) ?? new Prisma.Decimal(0)
        const pending = pendingInbound.get(material.id) ?? new Prisma.Decimal(0)
        const projectedBalance = balance.plus(pending)
        const safetyStock = material.safetyStock === null ? null : Number(material.safetyStock)
        const belowSafety = safetyStock !== null && balance.lessThan(safetyStock)
        const projectedBelowSafety =
          safetyStock !== null && projectedBalance.lessThan(safetyStock)
        return {
          materialId: material.id,
          code: material.code,
          name: material.name,
          spec: material.spec,
          unit: material.unit,
          status: material.status,
          balance: Number(balance),
          pendingInbound: Number(pending),
          projectedBalance: Number(projectedBalance),
          safetyStock,
          belowSafety,
          // 缺口只对已配置安全库存且低于阈值的物料计算。
          shortage: belowSafety ? Number(new Prisma.Decimal(safetyStock).minus(balance)) : 0,
          projectedBelowSafety,
          // 补库建议会扣除已确认订单的待入库数量，避免重复采购。
          suggestedPurchase: projectedBelowSafety
            ? Number(new Prisma.Decimal(safetyStock).minus(projectedBalance))
            : 0
        }
      }),
      total: materials.length,
      page: 1,
      pageSize: 100
    }
  }

  /**
   * 创建库存流水
   * @param dto 流水参数
   * @returns 新建流水
   */
  async createMovement(dto: CreateStockMovementDto, user: AuthUser) {
    if (!canPermission(user, 'inventory:create')) throw new ForbiddenException('当前账号没有登记库存变动的权限')
    this.validateMovement(dto)
    const department = resolveWriteDepartment(user, dto.department)
    return this.prisma.$transaction(async (tx) => {
      const materials = await tx.$queryRaw<Array<{ status: string }>>(Prisma.sql`SELECT status FROM materials WHERE id = ${dto.materialId}::uuid FOR UPDATE`)
      if (!materials.length) throw new NotFoundException('物料不存在')
      if (materials[0].status !== 'enabled') throw new BadRequestException('物料已停用')
      const balance = await this.balanceOf(tx, dto.materialId, department)
      const delta = new Prisma.Decimal(dto.quantity).mul(dto.type === 'OUT' ? -1 : 1)
      if (balance.plus(delta).isNegative()) throw new BadRequestException('库存不足，操作后结存不能为负数')
      return tx.stockMovement.create({
        data: {
          materialId: dto.materialId,
          type: dto.type,
          quantity: dto.quantity,
          referenceNo: dto.referenceNo?.trim() || null,
          department,
          operatorId: user.id,
          remark: dto.remark?.trim() || null
        },
        include: { material: true }
      })
    })
  }

  /**
   * 修改库存流水并重新计算该物料结存
   * @param id 流水 ID
   * @param dto 修改后的流水字段
   * @param user 当前登录用户
   * @returns 更新后的流水
   */
  async updateMovement(id: string, dto: CreateStockMovementDto, user: AuthUser) {
    this.validateMovement(dto)
    const existing = await this.prisma.stockMovement.findUnique({ where: { id } })
    if (!existing) throw new NotFoundException('库存流水不存在')
    assertDepartmentAccess(user, existing.department, '库存流水')
    if (dto.department && normalizeDepartment(dto.department) !== existing.department) {
      throw new BadRequestException('库存流水不能更换归属部门')
    }
    if (dto.materialId !== existing.materialId) {
      throw new BadRequestException('库存流水不能更换物料，请删除后重新登记')
    }

    return this.prisma.$transaction(async (tx) => {
      const materials = await tx.$queryRaw<Array<{ status: string }>>(
        Prisma.sql`SELECT status FROM materials WHERE id = ${dto.materialId}::uuid FOR UPDATE`
      )
      if (!materials.length) throw new NotFoundException('物料不存在')
      if (materials[0].status !== 'enabled') throw new BadRequestException('物料已停用')
      const balanceWithoutCurrent = await this.balanceOf(
        tx,
        dto.materialId,
        existing.department,
        id
      )
      const delta = new Prisma.Decimal(dto.quantity).mul(dto.type === 'OUT' ? -1 : 1)
      if (balanceWithoutCurrent.plus(delta).isNegative()) {
        throw new BadRequestException('修改后库存结存将为负数')
      }
      return tx.stockMovement.update({
        where: { id },
        data: {
          type: dto.type,
          quantity: dto.quantity,
          referenceNo: dto.referenceNo?.trim() || null,
          operatorId: user.id,
          remark: dto.remark?.trim() || null
        },
        include: { material: true }
      })
    })
  }

  /**
   * 删除库存流水并确认删除后结存不为负数
   * @param id 流水 ID
   * @returns 删除结果
   */
  async removeMovement(id: string, user: AuthUser): Promise<{ success: boolean }> {
    const existing = await this.prisma.stockMovement.findUnique({ where: { id } })
    if (!existing) throw new NotFoundException('库存流水不存在')
    assertDepartmentAccess(user, existing.department, '库存流水')
    return this.prisma.$transaction(async (tx) => {
      await tx.$queryRaw<Array<{ status: string }>>(
        Prisma.sql`SELECT status FROM materials WHERE id = ${existing.materialId}::uuid FOR UPDATE`
      )
      const balanceWithoutCurrent = await this.balanceOf(
        tx,
        existing.materialId,
        existing.department,
        id
      )
      if (balanceWithoutCurrent.isNegative()) {
        throw new BadRequestException('删除该流水后库存结存将为负数，不能删除')
      }
      await tx.stockMovement.delete({ where: { id } })
      return { success: true }
    })
  }

  /** 校验库存流水的数量、类型与调整原因 */
  private validateMovement(dto: CreateStockMovementDto): void {
    if (dto.quantity === 0 || (dto.type !== 'ADJUST' && dto.quantity < 0)) {
      throw new BadRequestException('出入库数量必须大于零，调整数量不能为零')
    }
    if (dto.type === 'ADJUST' && !dto.remark?.trim()) {
      throw new BadRequestException('库存调整必须填写原因')
    }
  }

  /** 汇总已确认订单中尚未入库的物料数量 */
  private collectPendingInbound(
    orders: Array<{ items: Prisma.JsonValue }>
  ): Map<string, Prisma.Decimal> {
    const result = new Map<string, Prisma.Decimal>()
    for (const order of orders) {
      if (!Array.isArray(order.items)) continue
      for (const rawItem of order.items) {
        if (!rawItem || typeof rawItem !== 'object') continue
        const item = rawItem as { materialId?: unknown; quantity?: unknown }
        if (typeof item.materialId !== 'string' || !item.materialId) continue
        const quantity = Number(item.quantity)
        if (!Number.isFinite(quantity) || quantity <= 0) continue
        const current = result.get(item.materialId) ?? new Prisma.Decimal(0)
        result.set(item.materialId, current.plus(quantity))
      }
    }
    return result
  }

  /** 汇总指定物料的结存；修改流水时排除该流水本身 */
  private async balanceOf(
    tx: Prisma.TransactionClient,
    materialId: string,
    department: string,
    excludeMovementId?: string
  ): Promise<Prisma.Decimal> {
    const sums = await tx.stockMovement.groupBy({
      by: ['type'],
      where: {
        materialId,
        department,
        ...(excludeMovementId ? { id: { not: excludeMovementId } } : {})
      },
      _sum: { quantity: true }
    })
    return sums.reduce(
      (sum, row) =>
        row.type === 'OUT'
          ? sum.minus(row._sum.quantity ?? 0)
          : sum.plus(row._sum.quantity ?? 0),
      new Prisma.Decimal(0)
    )
  }
}
