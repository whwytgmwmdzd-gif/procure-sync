import { Body, Controller, Delete, Get, Param, Post, Put } from '@nestjs/common'

import { RequirePermission } from '../../common/auth/permission.guard'
import { CreatePaymentDto } from './dto/create-payment.dto'
import { PaymentsService } from './payments.service'

/** 付款录入接口 */
@Controller('payments')
export class PaymentsController {
  constructor(private readonly paymentsService: PaymentsService) {}

  /** 查询付款列表 */
  @Get()
  @RequirePermission('payments:view')
  findAll() {
    return this.paymentsService.findAll()
  }

  /** 登记付款 */
  @Post()
  @RequirePermission('payments:create')
  create(@Body() dto: CreatePaymentDto) {
    return this.paymentsService.create(dto)
  }

  /** 修改付款记录 */
  @Put(':id')
  @RequirePermission('payments:edit')
  update(@Param('id') id: string, @Body() dto: CreatePaymentDto) {
    return this.paymentsService.update(id, dto)
  }

  /** 删除付款记录并重算余额 */
  @Delete(':id')
  @RequirePermission('payments:delete')
  remove(@Param('id') id: string) {
    return this.paymentsService.remove(id)
  }
}
