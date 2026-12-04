import { BadRequestException, Controller, Get } from '@nestjs/common'
import { CurrentUser, type AuthUser, canReview } from '../../common/auth/auth-user'

import { ApprovalsService } from './approvals.service'

/** 审批中心接口 */
@Controller('approvals')
export class ApprovalsController {
  constructor(private readonly approvalsService: ApprovalsService) {}

  /** 查询待审批列表 */
  @Get('pending')
  findPending(@CurrentUser() user: AuthUser) {
    if (!canReview(user)) throw new BadRequestException('当前账号没有审批权限')
    return this.approvalsService.findPending(user.id)
  }

  /** 查询审批历史记录 */
  @Get('records')
  findRecords(@CurrentUser() user: AuthUser) {
    if (!canReview(user)) throw new BadRequestException('当前账号没有审批权限')
    return this.approvalsService.findRecords()
  }
}
