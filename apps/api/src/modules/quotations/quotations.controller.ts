import { Body, Controller, Delete, Get, Param, Post, Put, Query } from '@nestjs/common'

import { RequirePermission } from '../../common/auth/permission.guard'
import { CurrentUser, type AuthUser } from '../../common/auth/auth-user'
import { CreateQuotationDto, UpdateQuotationDto } from './dto/create-quotation.dto'
import { QuotationsService } from './quotations.service'

/** 供应商报价接口 */
@Controller('quotations')
export class QuotationsController {
  constructor(private readonly quotationsService: QuotationsService) {}

  /** 查询报价列表 */
  @Get()
  @RequirePermission('quotations:view')
  findAll(@CurrentUser() user: AuthUser, @Query('rfqId') rfqId?: string) {
    return this.quotationsService.findAll(rfqId, user)
  }

  /** 创建报价 */
  @Post()
  @RequirePermission('quotations:create')
  create(@Body() dto: CreateQuotationDto, @CurrentUser() user: AuthUser) {
    return this.quotationsService.create(dto, user)
  }

  /** 选中报价 */
  @Post(':id/select')
  @RequirePermission('quotations:select')
  select(@Param('id') id: string, @CurrentUser() user: AuthUser) {
    return this.quotationsService.select(id, user)
  }

  /** 淘汰报价 */
  @Post(':id/reject')
  @RequirePermission('quotations:reject')
  reject(@Param('id') id: string, @CurrentUser() user: AuthUser) {
    return this.quotationsService.reject(id, user)
  }

  /** 修改未处理的报价 */
  @Put(':id')
  @RequirePermission('quotations:edit')
  update(
    @Param('id') id: string,
    @Body() dto: UpdateQuotationDto,
    @CurrentUser() user: AuthUser
  ) {
    return this.quotationsService.update(id, dto, user)
  }

  /** 删除未生成订单的报价 */
  @Delete(':id')
  @RequirePermission('quotations:delete')
  remove(@Param('id') id: string, @CurrentUser() user: AuthUser) {
    return this.quotationsService.remove(id, user)
  }
}
