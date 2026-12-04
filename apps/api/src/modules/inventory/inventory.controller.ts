import { Body, Controller, Get, Post, Query } from '@nestjs/common'

import { CreateStockMovementDto } from './dto/create-stock-movement.dto'
import { InventoryService } from './inventory.service'
import { CurrentUser, type AuthUser } from '../../common/auth/auth-user'

/** 库存管理接口 */
@Controller('inventory')
export class InventoryController {
  constructor(private readonly inventoryService: InventoryService) {}

  /** 查询库存流水 */
  @Get('movements')
  findMovements() {
    return this.inventoryService.findMovements()
  }

  /** 查询物料当前结存与安全库存，供库存页和 AI 工具共用 */
  @Get('summary')
  findSummary(@Query('keyword') keyword?: string) {
    return this.inventoryService.findSummary(keyword)
  }

  /** 创建库存流水 */
  @Post('movements')
  createMovement(@Body() dto: CreateStockMovementDto, @CurrentUser() user: AuthUser) {
    return this.inventoryService.createMovement(dto, user)
  }
}
