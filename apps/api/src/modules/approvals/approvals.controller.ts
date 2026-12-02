import { Body, Controller, Get, Post } from '@nestjs/common'

import { ApprovalsService } from './approvals.service'
import { CreateApprovalDto } from './dto/create-approval.dto'

/** 审批中心接口 */
@Controller('approvals')
export class ApprovalsController {
  constructor(private readonly approvalsService: ApprovalsService) {}

  /** 查询待审批列表 */
  @Get('pending')
  findPending() {
    return this.approvalsService.findPending()
  }

  /** 创建审批记录 */
  @Post()
  create(@Body() dto: CreateApprovalDto) {
    return this.approvalsService.create(dto)
  }
}
