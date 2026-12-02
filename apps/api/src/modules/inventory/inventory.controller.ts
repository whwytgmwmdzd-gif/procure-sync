import { Body, Controller, Get, Post } from '@nestjs/common'

import { CreateStockMovementDto } from './dto/create-stock-movement.dto'
import { InventoryService } from './inventory.service'

/** 库存管理接口 */
@Controller('inventory')
export class InventoryController {
  constructor(private readonly inventoryService: InventoryService) {}

  /** 查询库存流水 */
  @Get('movements')
  findMovements() {
    return this.inventoryService.findMovements()
  }

  /** 创建库存流水 */
  @Post('movements')
  createMovement(@Body() dto: CreateStockMovementDto) {
    return this.inventoryService.createMovement(dto)
  }
}
