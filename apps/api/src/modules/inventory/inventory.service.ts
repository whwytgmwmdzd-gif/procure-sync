import { Injectable } from '@nestjs/common'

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
  createMovement(dto: CreateStockMovementDto) {
    return this.prisma.stockMovement.create({
      data: {
        materialId: dto.materialId,
        type: dto.type,
        quantity: dto.quantity,
        referenceNo: dto.referenceNo,
        operatorId: dto.operatorId,
        remark: dto.remark
      },
      include: { material: true }
    })
  }
}
