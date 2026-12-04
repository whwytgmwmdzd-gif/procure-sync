import { Module } from '@nestjs/common'

import { NotificationModule } from '../notification/notification.module'
import { PurchaseRequestsController } from './purchase-requests.controller'
import { PurchaseRequestsService } from './purchase-requests.service'

/** 采购申请模块 */
@Module({
  imports: [NotificationModule],
  controllers: [PurchaseRequestsController],
  providers: [PurchaseRequestsService]
})
export class PurchaseRequestsModule {}
