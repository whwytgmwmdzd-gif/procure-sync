import { Body, Controller, Delete, Get, Param, Post, Put } from '@nestjs/common'

import { RequirePermission } from '../../common/auth/permission.guard'
import { CurrentUser, type AuthUser } from '../../common/auth/auth-user'
import { CreateRfqDto, UpdateRfqDto } from './dto/create-rfq.dto'
import { RfqsService } from './rfqs.service'

/** 询价单接口 */
@Controller('rfqs')
export class RfqsController {
  constructor(private readonly rfqsService: RfqsService) {}

  /** 查询询价单列表 */
  @Get()
  @RequirePermission('rfqs:view')
  findAll(@CurrentUser() user: AuthUser) {
    return this.rfqsService.findAll(user)
  }

  /** 查询询价单详情 */
  @Get(':id')
  @RequirePermission('rfqs:view')
  findOne(@Param('id') id: string, @CurrentUser() user: AuthUser) {
    return this.rfqsService.findOne(id, user)
  }

  /** 创建询价单 */
  @Post()
  @RequirePermission('rfqs:create')
  create(@Body() dto: CreateRfqDto, @CurrentUser() user: AuthUser) {
    return this.rfqsService.create(dto, user)
  }

  /** 发送询价单 */
  @Post(':id/send')
  @RequirePermission('rfqs:send')
  send(@Param('id') id: string, @CurrentUser() user: AuthUser) {
    return this.rfqsService.send(id, user)
  }

  /** 关闭询价单 */
  @Post(':id/close')
  @RequirePermission('rfqs:close')
  close(@Param('id') id: string, @CurrentUser() user: AuthUser) {
    return this.rfqsService.close(id, user)
  }

  /** 修改草稿询价单 */
  @Put(':id')
  @RequirePermission('rfqs:edit')
  update(@Param('id') id: string, @Body() dto: UpdateRfqDto, @CurrentUser() user: AuthUser) {
    return this.rfqsService.update(id, dto, user)
  }

  /** 删除未产生报价或订单的草稿询价单 */
  @Delete(':id')
  @RequirePermission('rfqs:delete')
  remove(@Param('id') id: string, @CurrentUser() user: AuthUser) {
    return this.rfqsService.remove(id, user)
  }
}
