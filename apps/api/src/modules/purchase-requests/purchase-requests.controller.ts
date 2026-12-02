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
}
