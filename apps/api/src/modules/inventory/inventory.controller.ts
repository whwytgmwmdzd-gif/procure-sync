import { Body, Controller, Delete, Get, Param, Post, Put, Query } from '@nestjs/common'

import { RequirePermission } from '../../common/auth/permission.guard'
import { CreateStockMovementDto } from './dto/create-stock-movement.dto'
import { InventoryService } from './inventory.service'
import { CurrentUser, type AuthUser } from '../../common/auth/auth-user'

/** 库存管理接口 */
@Controller('inventory')
export class InventoryController {
  constructor(private readonly inventoryService: InventoryService) {}

  /** 查询库存流水 */
  @Get('movements')
  @RequirePermission('inventory:view')
  findMovements(@CurrentUser() user: AuthUser) {
    return this.inventoryService.findMovements(user)
  }

  /** 查询物料当前结存与安全库存，供库存页和 AI 工具共用 */
  @Get('summary')
  @RequirePermission('inventory:view')
  findSummary(@CurrentUser() user: AuthUser, @Query('keyword') keyword?: string) {
    return this.inventoryService.findSummary(keyword, user)
  }

  /** 创建库存流水 */
  @Post('movements')
  @RequirePermission('inventory:create')
  createMovement(@Body() dto: CreateStockMovementDto, @CurrentUser() user: AuthUser) {
    return this.inventoryService.createMovement(dto, user)
  }

  /** 修改库存流水并校验结存 */
  @Put('movements/:id')
  @RequirePermission('inventory:edit')
  updateMovement(
    @Param('id') id: string,
    @Body() dto: CreateStockMovementDto,
    @CurrentUser() user: AuthUser
  ) {
    return this.inventoryService.updateMovement(id, dto, user)
  }

  /** 删除库存流水并校验结存 */
  @Delete('movements/:id')
  @RequirePermission('inventory:delete')
  removeMovement(@Param('id') id: string, @CurrentUser() user: AuthUser) {
    return this.inventoryService.removeMovement(id, user)
  }
}
