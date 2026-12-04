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
