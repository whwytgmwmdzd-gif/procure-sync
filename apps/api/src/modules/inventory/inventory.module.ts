import { Module } from '@nestjs/common'

import { InventoryController } from './inventory.controller'
import { InventoryService } from './inventory.service'

/** 库存模块 */
@Module({
  controllers: [InventoryController],
  providers: [InventoryService]
})
export class InventoryModule {}
