import { Body, Controller, Get, Param, Post } from '@nestjs/common'
import { CurrentUser, type AuthUser } from '../../common/auth/auth-user'
import { ReviewRequestDto } from './dto/review-request.dto'

import { CreatePurchaseRequestDto } from './dto/create-purchase-request.dto'
import { PurchaseRequestsService } from './purchase-requests.service'

/** 采购申请接口 */
@Controller('purchase-requests')
export class PurchaseRequestsController {
  constructor(private readonly purchaseRequestsService: PurchaseRequestsService) {}

  /** 查询采购申请列表 */
  @Get()
  findAll(@CurrentUser() user: AuthUser) {
    return this.purchaseRequestsService.findAll(user)
  }

  /** 按业务单号查询采购申请，供 AI 工具与人工核对使用 */
  @Get('by-no/:requestNo')
  findByNo(@Param('requestNo') requestNo: string, @CurrentUser() user: AuthUser) {
    return this.purchaseRequestsService.findByNo(requestNo, user)
  }

  /** 查询采购申请详情 */
  @Get(':id')
  findOne(@Param('id') id: string, @CurrentUser() user: AuthUser) {
    return this.purchaseRequestsService.findOne(id, user)
  }

  /** 创建采购申请 */
  @Post()
  create(@Body() dto: CreatePurchaseRequestDto, @CurrentUser() user: AuthUser) {
    return this.purchaseRequestsService.create(dto, user)
  }

  /** 提交采购申请 */
  @Post(':id/submit')
  submit(@Param('id') id: string, @CurrentUser() user: AuthUser) {
    return this.purchaseRequestsService.submit(id, user)
  }

  /** 审批通过采购申请 */
  @Post(':id/approve')
  approve(@Param('id') id: string, @Body() body: ReviewRequestDto, @CurrentUser() user: AuthUser) {
    return this.purchaseRequestsService.decide(id, user, 'approve', body?.comment)
  }

  /** 驳回采购申请 */
  @Post(':id/reject')
  reject(@Param('id') id: string, @Body() body: ReviewRequestDto, @CurrentUser() user: AuthUser) {
    return this.purchaseRequestsService.decide(id, user, 'reject', body?.comment)
  }

  /** 更新被驳回的原申请后直接再次提交 */
  @Post(':id/resubmit')
  resubmit(@Param('id') id: string, @Body() dto: CreatePurchaseRequestDto, @CurrentUser() user: AuthUser) {
    return this.purchaseRequestsService.resubmit(id, dto, user)
  }
}
