import { Body, Controller, Get, Param, Post, Query } from '@nestjs/common'

import { CreateQuotationDto } from './dto/create-quotation.dto'
import { QuotationsService } from './quotations.service'

/** 供应商报价接口 */
@Controller('quotations')
export class QuotationsController {
  constructor(private readonly quotationsService: QuotationsService) {}

  /** 查询报价列表 */
  @Get()
  findAll(@Query('rfqId') rfqId?: string) {
    return this.quotationsService.findAll(rfqId)
  }

  /** 创建报价 */
  @Post()
  create(@Body() dto: CreateQuotationDto) {
    return this.quotationsService.create(dto)
  }

  /** 选中报价 */
  @Post(':id/select')
  select(@Param('id') id: string) {
    return this.quotationsService.select(id)
  }

  /** 淘汰报价 */
  @Post(':id/reject')
  reject(@Param('id') id: string) {
    return this.quotationsService.reject(id)
  }
}
