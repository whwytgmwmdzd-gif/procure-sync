import { BadRequestException, ForbiddenException, Injectable, NotFoundException } from '@nestjs/common'
import { Prisma } from '@prisma/client'
import { canReview, type AuthUser } from '../../common/auth/auth-user'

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
  async findMovements() {
    const [items, total] = await Promise.all([
      this.prisma.stockMovement.findMany({
        include: { material: true },
        orderBy: { createdAt: 'desc' },
        take: 100
      }),
      this.prisma.stockMovement.count()
    ])
    return { items, total, page: 1, pageSize: 100 }
  }

  /**
   * 查询物料当前结存与安全库存
   * @param keyword 物料编码或名称关键字
   * @returns 每个物料的结存、安全库存、是否低于阈值与缺口数量
   */
  async findSummary(keyword?: string) {
    const where = keyword
      ? {
          OR: [{ code: { contains: keyword } }, { name: { contains: keyword } }]
        }
      : undefined
    const [materials, sums] = await Promise.all([
      this.prisma.material.findMany({ where, orderBy: { code: 'asc' }, take: 100 }),
      this.prisma.stockMovement.groupBy({ by: ['materialId', 'type'], _sum: { quantity: true } })
    ])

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
        const safetyStock = material.safetyStock === null ? null : Number(material.safetyStock)
        const belowSafety = safetyStock !== null && balance.lessThan(safetyStock)
        return {
          materialId: material.id,
          code: material.code,
          name: material.name,
          spec: material.spec,
          unit: material.unit,
          status: material.status,
          balance: Number(balance),
          safetyStock,
          belowSafety,
          // 缺口只对已配置安全库存且低于阈值的物料计算。
          shortage: belowSafety ? Number(new Prisma.Decimal(safetyStock).minus(balance)) : 0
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
    if (!canReview(user)) throw new ForbiddenException('库存登记需要管理员或审批员权限')
    if (dto.quantity === 0 || (dto.type !== 'ADJUST' && dto.quantity < 0)) throw new BadRequestException('出入库数量必须大于零，调整数量不能为零')
    if (dto.type === 'ADJUST' && !dto.remark?.trim()) throw new BadRequestException('库存调整必须填写原因')
    return this.prisma.$transaction(async (tx) => {
      const materials = await tx.$queryRaw<Array<{ status: string }>>(Prisma.sql`SELECT status FROM materials WHERE id = ${dto.materialId}::uuid FOR UPDATE`)
      if (!materials.length) throw new NotFoundException('物料不存在')
      if (materials[0].status !== 'enabled') throw new BadRequestException('物料已停用')
      const sums = await tx.stockMovement.groupBy({ by: ['type'], where: { materialId: dto.materialId }, _sum: { quantity: true } })
      const balance = sums.reduce((sum, row) => row.type === 'OUT' ? sum.minus(row._sum.quantity ?? 0) : sum.plus(row._sum.quantity ?? 0), new Prisma.Decimal(0))
      const delta = new Prisma.Decimal(dto.quantity).mul(dto.type === 'OUT' ? -1 : 1)
      if (balance.plus(delta).isNegative()) throw new BadRequestException('库存不足，操作后结存不能为负数')
      return tx.stockMovement.create({
        data: { materialId: dto.materialId, type: dto.type, quantity: dto.quantity, referenceNo: dto.referenceNo?.trim(), operatorId: user.id, remark: dto.remark?.trim() },
        include: { material: true }
      })
    })
  }
}
