import { Module } from '@nestjs/common'

import { OrdersController } from './orders.controller'
import { OrdersService } from './orders.service'

/** 采购订单模块 */
@Module({
  controllers: [OrdersController],
  providers: [OrdersService]
})
export class OrdersModule {}
