import { Body, Controller, Delete, Get, Param, Post, Put } from '@nestjs/common'

import { RequirePermission } from '../../common/auth/permission.guard'
import { CurrentUser, type AuthUser } from '../../common/auth/auth-user'
import { CreatePaymentDto } from './dto/create-payment.dto'
import { PaymentsService } from './payments.service'

/** 付款录入接口 */
@Controller('payments')
export class PaymentsController {
  constructor(private readonly paymentsService: PaymentsService) {}

  /** 查询付款列表 */
  @Get()
  @RequirePermission('payments:view')
  findAll(@CurrentUser() user: AuthUser) {
    return this.paymentsService.findAll(user)
  }

  /** 登记付款 */
  @Post()
  @RequirePermission('payments:create')
  create(@Body() dto: CreatePaymentDto, @CurrentUser() user: AuthUser) {
    return this.paymentsService.create(dto, user)
  }

  /** 修改付款记录 */
  @Put(':id')
  @RequirePermission('payments:edit')
  update(@Param('id') id: string, @Body() dto: CreatePaymentDto, @CurrentUser() user: AuthUser) {
    return this.paymentsService.update(id, dto, user)
  }

  /** 删除付款记录并重算余额 */
  @Delete(':id')
  @RequirePermission('payments:delete')
  remove(@Param('id') id: string, @CurrentUser() user: AuthUser) {
    return this.paymentsService.remove(id, user)
  }
}
