import { Body, Controller, Get, Param, Post } from '@nestjs/common'

import { CreateOrderDto } from './dto/create-order.dto'
import { OrdersService } from './orders.service'

/** 采购订单接口 */
@Controller('orders')
export class OrdersController {
  constructor(private readonly ordersService: OrdersService) {}

  /** 查询订单列表 */
  @Get()
  findAll() {
    return this.ordersService.findAll()
  }

  /** 查询订单详情 */
  @Get(':id')
  findOne(@Param('id') id: string) {
    return this.ordersService.findOne(id)
  }

  /** 创建采购订单 */
  @Post()
  create(@Body() dto: CreateOrderDto) {
    return this.ordersService.create(dto)
  }
}
