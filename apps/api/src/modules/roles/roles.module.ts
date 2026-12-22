import { Module } from '@nestjs/common'

import { RolesController } from './roles.controller'
import { RolesService } from './roles.service'

/** 角色权限模块 */
@Module({
  controllers: [RolesController],
  providers: [RolesService]
})
export class RolesModule {}
