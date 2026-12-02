import { Body, Controller, Get, Post } from '@nestjs/common'

import { CreateInvoiceDto } from './dto/create-invoice.dto'
import { InvoicesService } from './invoices.service'

/** 采购发票接口 */
@Controller('invoices')
export class InvoicesController {
  constructor(private readonly invoicesService: InvoicesService) {}

  /** 查询发票列表 */
  @Get()
  findAll() {
    return this.invoicesService.findAll()
  }

  /** 登记发票 */
  @Post()
  create(@Body() dto: CreateInvoiceDto) {
    return this.invoicesService.create(dto)
  }
}
