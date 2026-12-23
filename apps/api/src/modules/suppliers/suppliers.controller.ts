import { Body, Controller, Delete, Get, Param, Post, Put, Query } from '@nestjs/common'

import { RequirePermission } from '../../common/auth/permission.guard'
import { CurrentUser, type AuthUser } from '../../common/auth/auth-user'
import { CreateSuppliersBatchDto } from './dto/create-suppliers-batch.dto'
import { CreateSupplierDto } from './dto/create-supplier.dto'
import { SuppliersService } from './suppliers.service'

/** 供应商管理接口 */
@Controller('suppliers')
export class SuppliersController {
  constructor(private readonly suppliersService: SuppliersService) {}

  /** 查询供应商列表 */
  @Get()
  @RequirePermission('suppliers:view')
  findAll(@Query('keyword') keyword: string | undefined, @CurrentUser() user: AuthUser) {
    return this.suppliersService.findAll(keyword, user)
  }

  /** 查询供应商详情 */
  @Get(':id')
  @RequirePermission('suppliers:view')
  findOne(@Param('id') id: string, @CurrentUser() user: AuthUser) {
    return this.suppliersService.findOne(id, user)
  }

  /** 管理员批量创建供应商，供 AI 写操作确认后调用 */
  @Post('batch')
  @RequirePermission('suppliers:create')
  createBatch(@Body() dto: CreateSuppliersBatchDto, @CurrentUser() user: AuthUser) {
    return this.suppliersService.createBatch(dto, user)
  }

  /** 创建供应商 */
  @Post()
  @RequirePermission('suppliers:create')
  create(@Body() dto: CreateSupplierDto, @CurrentUser() user: AuthUser) {
    return this.suppliersService.create(dto, user)
  }

  /** 修改供应商档案 */
  @Put(':id')
  @RequirePermission('suppliers:edit')
  update(@Param('id') id: string, @Body() dto: CreateSupplierDto, @CurrentUser() user: AuthUser) {
    return this.suppliersService.update(id, dto, user)
  }

  /** 删除未被业务单据引用的供应商 */
  @Delete(':id')
  @RequirePermission('suppliers:delete')
  remove(@Param('id') id: string, @CurrentUser() user: AuthUser) {
    return this.suppliersService.remove(id, user)
  }
}
