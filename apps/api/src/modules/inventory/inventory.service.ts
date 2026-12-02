import type { PageResult, StockMovementDto } from '@procure-sync/shared'
import { Injectable } from '@nestjs/common'

import type { CreateStockMovementDto } from './dto/create-stock-movement.dto'

/** 库存服务：仅保留空实现 */
@Injectable()
export class InventoryService {
  /**
   * 查询库存流水（占位）
   * @returns 空分页结果
   */
  findMovements(): PageResult<StockMovementDto> {
    return { items: [], total: 0, page: 1, pageSize: 20 }
  }

  /**
   * 创建库存流水（占位）
   * @param dto 流水参数
   * @returns 占位流水信息
   */
  createMovement(dto: CreateStockMovementDto): StockMovementDto {
    return {
      id: 'placeholder',
      materialId: dto.materialId,
      type: dto.type,
      quantity: dto.quantity,
      referenceNo: dto.referenceNo,
      operatorId: dto.operatorId,
      remark: dto.remark,
      createdAt: new Date().toISOString()
    }
  }
}
