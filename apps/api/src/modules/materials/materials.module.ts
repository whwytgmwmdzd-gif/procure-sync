import { Module } from '@nestjs/common'

import { MaterialsController } from './materials.controller'
import { MaterialsService } from './materials.service'

/** 物料模块 */
@Module({
  controllers: [MaterialsController],
  providers: [MaterialsService]
})
export class MaterialsModule {}
