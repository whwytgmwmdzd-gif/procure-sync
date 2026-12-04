import { Module } from '@nestjs/common'
import { APP_GUARD } from '@nestjs/core'
import { AuthGuard } from '../../common/auth/auth.guard'

import { AuthController } from './auth.controller'
import { AuthService } from './auth.service'

/** 认证模块 */
@Module({
  controllers: [AuthController],
  providers: [AuthService, { provide: APP_GUARD, useClass: AuthGuard }]
})
export class AuthModule {}
