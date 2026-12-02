import { Body, Controller, Get, Param, Post } from '@nestjs/common'

import { CreatePurchaseRequestDto } from './dto/create-purchase-request.dto'
import { PurchaseRequestsService } from './purchase-requests.service'

/** 采购申请接口 */
@Controller('purchase-requests')
export class PurchaseRequestsController {
  constructor(private readonly purchaseRequestsService: PurchaseRequestsService) {}

  /** 查询采购申请列表 */
  @Get()
  findAll() {
    return this.purchaseRequestsService.findAll()
  }

  /** 查询采购申请详情 */
  @Get(':id')
  findOne(@Param('id') id: string) {
    return this.purchaseRequestsService.findOne(id)
  }

  /** 创建采购申请 */
  @Post()
  create(@Body() dto: CreatePurchaseRequestDto) {
    return this.purchaseRequestsService.create(dto)
  }

  /** 提交采购申请 */
  @Post(':id/submit')
  submit(@Param('id') id: string) {
    return this.purchaseRequestsService.submit(id)
  }

  /** 审批通过采购申请 */
  @Post(':id/approve')
  approve(@Param('id') id: string) {
    return this.purchaseRequestsService.approve(id)
  }

  /** 驳回采购申请 */
  @Post(':id/reject')
  reject(@Param('id') id: string) {
    return this.purchaseRequestsService.reject(id)
  }
}
