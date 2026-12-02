import { Module } from '@nestjs/common'

import { PurchaseRequestsController } from './purchase-requests.controller'
import { PurchaseRequestsService } from './purchase-requests.service'

/** 采购申请模块 */
@Module({
  controllers: [PurchaseRequestsController],
  providers: [PurchaseRequestsService]
})
export class PurchaseRequestsModule {}
