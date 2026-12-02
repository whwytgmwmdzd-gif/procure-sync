import { Body, Controller, Get, Post } from '@nestjs/common'

import { CreatePaymentDto } from './dto/create-payment.dto'
import { PaymentsService } from './payments.service'

/** 付款录入接口 */
@Controller('payments')
export class PaymentsController {
  constructor(private readonly paymentsService: PaymentsService) {}

  /** 查询付款列表 */
  @Get()
  findAll() {
    return this.paymentsService.findAll()
  }

  /** 登记付款 */
  @Post()
  create(@Body() dto: CreatePaymentDto) {
    return this.paymentsService.create(dto)
  }
}
