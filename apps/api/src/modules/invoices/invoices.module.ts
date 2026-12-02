import { Module } from '@nestjs/common'

import { InvoicesController } from './invoices.controller'
import { InvoicesService } from './invoices.service'

/** 采购发票模块 */
@Module({
  controllers: [InvoicesController],
  providers: [InvoicesService]
})
export class InvoicesModule {}
