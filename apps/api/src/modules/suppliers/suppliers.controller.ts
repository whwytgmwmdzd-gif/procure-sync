import { Body, Controller, Get, Param, Post } from '@nestjs/common'

import { CreateSupplierDto } from './dto/create-supplier.dto'
import { SuppliersService } from './suppliers.service'

/** 供应商管理接口 */
@Controller('suppliers')
export class SuppliersController {
  constructor(private readonly suppliersService: SuppliersService) {}

  /** 查询供应商列表 */
  @Get()
  findAll() {
    return this.suppliersService.findAll()
  }

  /** 查询供应商详情 */
  @Get(':id')
  findOne(@Param('id') id: string) {
    return this.suppliersService.findOne(id)
  }

  /** 创建供应商 */
  @Post()
  create(@Body() dto: CreateSupplierDto) {
    return this.suppliersService.create(dto)
  }
}
