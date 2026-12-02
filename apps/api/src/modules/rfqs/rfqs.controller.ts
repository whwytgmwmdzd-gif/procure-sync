import { Body, Controller, Get, Param, Post } from '@nestjs/common'

import { CreateRfqDto } from './dto/create-rfq.dto'
import { RfqsService } from './rfqs.service'

/** 询价单接口 */
@Controller('rfqs')
export class RfqsController {
  constructor(private readonly rfqsService: RfqsService) {}

  /** 查询询价单列表 */
  @Get()
  findAll() {
    return this.rfqsService.findAll()
  }

  /** 查询询价单详情 */
  @Get(':id')
  findOne(@Param('id') id: string) {
    return this.rfqsService.findOne(id)
  }

  /** 创建询价单 */
  @Post()
  create(@Body() dto: CreateRfqDto) {
    return this.rfqsService.create(dto)
  }

  /** 发送询价单 */
  @Post(':id/send')
  send(@Param('id') id: string) {
    return this.rfqsService.send(id)
  }

  /** 关闭询价单 */
  @Post(':id/close')
  close(@Param('id') id: string) {
    return this.rfqsService.close(id)
  }
}
