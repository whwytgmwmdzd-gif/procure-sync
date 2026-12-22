import { Body, Controller, Delete, Get, Param, Post, Put, Query } from '@nestjs/common'

import { RequirePermission } from '../../common/auth/permission.guard'
import { CreateQuotationDto, UpdateQuotationDto } from './dto/create-quotation.dto'
import { QuotationsService } from './quotations.service'

/** 供应商报价接口 */
@Controller('quotations')
export class QuotationsController {
  constructor(private readonly quotationsService: QuotationsService) {}

  /** 查询报价列表 */
  @Get()
  @RequirePermission('quotations:view')
  findAll(@Query('rfqId') rfqId?: string) {
    return this.quotationsService.findAll(rfqId)
  }

  /** 创建报价 */
  @Post()
  @RequirePermission('quotations:create')
  create(@Body() dto: CreateQuotationDto) {
    return this.quotationsService.create(dto)
  }

  /** 选中报价 */
  @Post(':id/select')
  @RequirePermission('quotations:select')
  select(@Param('id') id: string) {
    return this.quotationsService.select(id)
  }

  /** 淘汰报价 */
  @Post(':id/reject')
  @RequirePermission('quotations:reject')
  reject(@Param('id') id: string) {
    return this.quotationsService.reject(id)
  }

  /** 修改未处理的报价 */
  @Put(':id')
  @RequirePermission('quotations:edit')
  update(@Param('id') id: string, @Body() dto: UpdateQuotationDto) {
    return this.quotationsService.update(id, dto)
  }

  /** 删除未生成订单的报价 */
  @Delete(':id')
  @RequirePermission('quotations:delete')
  remove(@Param('id') id: string) {
    return this.quotationsService.remove(id)
  }
}
