import { Controller, Get } from '@nestjs/common'
import { RequirePermission } from '../../common/auth/permission.guard'
import { CurrentUser, type AuthUser } from '../../common/auth/auth-user'

import { ApprovalsService } from './approvals.service'

/** 审批中心接口 */
@Controller('approvals')
export class ApprovalsController {
  constructor(private readonly approvalsService: ApprovalsService) {}

  /** 查询待审批列表 */
  @Get('pending')
  @RequirePermission('approvals:view')
  findPending(@CurrentUser() user: AuthUser) {
    return this.approvalsService.findPending(user)
  }

  /** 查询审批历史记录 */
  @Get('records')
  @RequirePermission('approvals:view')
  findRecords(@CurrentUser() user: AuthUser) {
    return this.approvalsService.findRecords(user)
  }
}
