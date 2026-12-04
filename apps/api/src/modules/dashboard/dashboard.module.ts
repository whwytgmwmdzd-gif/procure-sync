import { Module } from '@nestjs/common'

import { DashboardController } from './dashboard.controller'
import { DashboardService } from './dashboard.service'
import { OperationsService } from './operations.service'

/** 工作台模块 */
@Module({
  controllers: [DashboardController],
  providers: [DashboardService, OperationsService]
})
export class DashboardModule {}
