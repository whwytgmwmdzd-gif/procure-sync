import { Controller, Get, Param, Post } from '@nestjs/common'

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

  /** 根据选中报价生成采购订单 */
  @Post('from-quotation/:quotationId')
  createFromQuotation(@Param('quotationId') quotationId: string) {
    return this.ordersService.createFromQuotation(quotationId)
  }

  /** 确认采购订单 */
  @Post(':id/confirm')
  confirm(@Param('id') id: string) {
    return this.ordersService.confirm(id)
  }

  /** 采购入库 */
  @Post(':id/receive')
  receive(@Param('id') id: string) {
    return this.ordersService.receive(id)
  }
}
