import { Module } from '@nestjs/common'

import { RfqsController } from './rfqs.controller'
import { RfqsService } from './rfqs.service'

/** 询价单模块 */
@Module({
  controllers: [RfqsController],
  providers: [RfqsService]
})
export class RfqsModule {}
