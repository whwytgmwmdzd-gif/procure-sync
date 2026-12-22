import { Body, Controller, Delete, Get, Param, Post, Put } from '@nestjs/common'

import { RequirePermission } from '../../common/auth/permission.guard'
import { CreateInvoiceDto } from './dto/create-invoice.dto'
import { InvoicesService } from './invoices.service'

/** 采购发票接口 */
@Controller('invoices')
export class InvoicesController {
  constructor(private readonly invoicesService: InvoicesService) {}

  /** 查询发票列表 */
  @Get()
  @RequirePermission('invoices:view')
  findAll() {
    return this.invoicesService.findAll()
  }

  /** 登记发票 */
  @Post()
  @RequirePermission('invoices:create')
  create(@Body() dto: CreateInvoiceDto) {
    return this.invoicesService.create(dto)
  }

  /** 修改尚未付款的发票 */
  @Put(':id')
  @RequirePermission('invoices:edit')
  update(@Param('id') id: string, @Body() dto: CreateInvoiceDto) {
    return this.invoicesService.update(id, dto)
  }

  /** 删除尚未付款的发票 */
  @Delete(':id')
  @RequirePermission('invoices:delete')
  remove(@Param('id') id: string) {
    return this.invoicesService.remove(id)
  }
}
