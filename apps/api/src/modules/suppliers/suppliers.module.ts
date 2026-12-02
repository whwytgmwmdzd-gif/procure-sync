import { Module } from '@nestjs/common'

import { SuppliersController } from './suppliers.controller'
import { SuppliersService } from './suppliers.service'

/** 供应商模块 */
@Module({
  controllers: [SuppliersController],
  providers: [SuppliersService]
})
export class SuppliersModule {}
