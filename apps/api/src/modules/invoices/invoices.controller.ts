import { Body, Controller, Delete, Get, Param, Post, Put } from '@nestjs/common'

import { RequirePermission } from '../../common/auth/permission.guard'
import { CurrentUser, type AuthUser } from '../../common/auth/auth-user'
import { CreateInvoiceDto } from './dto/create-invoice.dto'
import { InvoicesService } from './invoices.service'

/** 采购发票接口 */
@Controller('invoices')
export class InvoicesController {
  constructor(private readonly invoicesService: InvoicesService) {}

  /** 查询发票列表 */
  @Get()
  @RequirePermission('invoices:view')
  findAll(@CurrentUser() user: AuthUser) {
    return this.invoicesService.findAll(user)
  }

  /** 登记发票 */
  @Post()
  @RequirePermission('invoices:create')
  create(@Body() dto: CreateInvoiceDto, @CurrentUser() user: AuthUser) {
    return this.invoicesService.create(dto, user)
  }

  /** 修改尚未付款的发票 */
  @Put(':id')
  @RequirePermission('invoices:edit')
  update(@Param('id') id: string, @Body() dto: CreateInvoiceDto, @CurrentUser() user: AuthUser) {
    return this.invoicesService.update(id, dto, user)
  }

  /** 删除尚未付款的发票 */
  @Delete(':id')
  @RequirePermission('invoices:delete')
  remove(@Param('id') id: string, @CurrentUser() user: AuthUser) {
    return this.invoicesService.remove(id, user)
  }
}
