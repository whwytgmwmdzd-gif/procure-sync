import { Module } from '@nestjs/common'

import { QuotationsController } from './quotations.controller'
import { QuotationsService } from './quotations.service'

/** 供应商报价模块 */
@Module({
  controllers: [QuotationsController],
  providers: [QuotationsService]
})
export class QuotationsModule {}
