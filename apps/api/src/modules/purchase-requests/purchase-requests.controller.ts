import { Body, Controller, Delete, Get, Param, Post, Put } from '@nestjs/common'
import { RequirePermission } from '../../common/auth/permission.guard'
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
  @RequirePermission('purchase-requests:view')
  findAll(@CurrentUser() user: AuthUser) {
    return this.purchaseRequestsService.findAll(user)
  }

  /** 按业务单号查询采购申请，供 AI 工具与人工核对使用 */
  @Get('by-no/:requestNo')
  @RequirePermission('purchase-requests:view')
  findByNo(@Param('requestNo') requestNo: string, @CurrentUser() user: AuthUser) {
    return this.purchaseRequestsService.findByNo(requestNo, user)
  }

  /** 查询采购申请详情 */
  @Get(':id')
  @RequirePermission('purchase-requests:view')
  findOne(@Param('id') id: string, @CurrentUser() user: AuthUser) {
    return this.purchaseRequestsService.findOne(id, user)
  }

  /** 创建采购申请 */
  @Post()
  @RequirePermission('purchase-requests:create')
  create(@Body() dto: CreatePurchaseRequestDto, @CurrentUser() user: AuthUser) {
    return this.purchaseRequestsService.create(dto, user)
  }

  /** 提交采购申请 */
  @Post(':id/submit')
  @RequirePermission('purchase-requests:submit')
  submit(@Param('id') id: string, @CurrentUser() user: AuthUser) {
    return this.purchaseRequestsService.submit(id, user)
  }

  /** 修改草稿或待审批的采购申请 */
  @Put(':id')
  @RequirePermission('purchase-requests:edit')
  update(@Param('id') id: string, @Body() dto: CreatePurchaseRequestDto, @CurrentUser() user: AuthUser) {
    return this.purchaseRequestsService.update(id, dto, user)
  }

  /** 审批通过采购申请 */
  @Post(':id/approve')
  @RequirePermission('approvals:approve')
  approve(@Param('id') id: string, @Body() body: ReviewRequestDto, @CurrentUser() user: AuthUser) {
    return this.purchaseRequestsService.decide(id, user, 'approve', body?.comment)
  }

  /** 驳回采购申请 */
  @Post(':id/reject')
  @RequirePermission('approvals:reject')
  reject(@Param('id') id: string, @Body() body: ReviewRequestDto, @CurrentUser() user: AuthUser) {
    return this.purchaseRequestsService.decide(id, user, 'reject', body?.comment)
  }

  /** 更新被驳回的原申请后直接再次提交 */
  @Post(':id/resubmit')
  @RequirePermission('purchase-requests:submit')
  resubmit(@Param('id') id: string, @Body() dto: CreatePurchaseRequestDto, @CurrentUser() user: AuthUser) {
    return this.purchaseRequestsService.resubmit(id, dto, user)
  }

  /** 删除草稿或被驳回的采购申请 */
  @Delete(':id')
  @RequirePermission('purchase-requests:delete')
  remove(@Param('id') id: string, @CurrentUser() user: AuthUser) {
    return this.purchaseRequestsService.remove(id, user)
  }
}
