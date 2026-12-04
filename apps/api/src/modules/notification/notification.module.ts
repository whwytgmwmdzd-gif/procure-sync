import { Module } from '@nestjs/common'

import { NotificationService } from './notification.service'

/** 通知模块：封装第三方 webhook 对接能力 */
@Module({
  providers: [NotificationService],
  exports: [NotificationService]
})
export class NotificationModule {}
