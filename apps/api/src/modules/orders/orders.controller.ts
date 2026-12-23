import { Body, Controller, Delete, Get, Param, Post, Put, Query } from '@nestjs/common'

import { RequirePermission } from '../../common/auth/permission.guard'
import { CurrentUser, type AuthUser } from '../../common/auth/auth-user'
import { CreateOrderDto } from './dto/create-order.dto'
import { OrdersService } from './orders.service'

/** 采购订单接口 */
@Controller('orders')
export class OrdersController {
  constructor(private readonly ordersService: OrdersService) {}

  /** 查询订单列表；AI 工具可按状态或关键字缩小范围 */
  @Get()
  @RequirePermission('orders:view')
  findAll(
    @CurrentUser() user: AuthUser,
    @Query('status') status?: string,
    @Query('keyword') keyword?: string
  ) {
    return this.ordersService.findAll(status, keyword, user)
  }

  /** 查询订单详情 */
  @Get(':id')
  @RequirePermission('orders:view')
  findOne(@Param('id') id: string, @CurrentUser() user: AuthUser) {
    return this.ordersService.findOne(id, user)
  }

  /** 管理员直接创建采购单，供 AI 确认后调用 */
  @Post()
  @RequirePermission('orders:create')
  create(@Body() dto: CreateOrderDto, @CurrentUser() user: AuthUser) {
    return this.ordersService.create(dto, user)
  }

  /** 根据选中报价生成采购订单 */
  @Post('from-quotation/:quotationId')
  @RequirePermission('orders:create')
  createFromQuotation(
    @Param('quotationId') quotationId: string,
    @CurrentUser() user: AuthUser
  ) {
    return this.ordersService.createFromQuotation(quotationId, user)
  }

  /** 确认采购订单 */
  @Post(':id/confirm')
  @RequirePermission('orders:confirm')
  confirm(@Param('id') id: string, @CurrentUser() user: AuthUser) {
    return this.ordersService.confirm(id, user)
  }

  /** 采购入库 */
  @Post(':id/receive')
  @RequirePermission('orders:receive')
  receive(@Param('id') id: string, @CurrentUser() user: AuthUser) {
    return this.ordersService.receive(id, user)
  }

  /** 修改草稿订单 */
  @Put(':id')
  @RequirePermission('orders:edit')
  update(@Param('id') id: string, @Body() dto: CreateOrderDto, @CurrentUser() user: AuthUser) {
    return this.ordersService.update(id, dto, user)
  }

  /** 删除草稿订单 */
  @Delete(':id')
  @RequirePermission('orders:delete')
  remove(@Param('id') id: string, @CurrentUser() user: AuthUser) {
    return this.ordersService.remove(id, user)
  }
}
