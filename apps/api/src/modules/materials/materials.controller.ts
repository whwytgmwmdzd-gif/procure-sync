import { Body, Controller, Get, Param, Post, Query } from '@nestjs/common'

import { CreateMaterialDto } from './dto/create-material.dto'
import { MaterialsService } from './materials.service'

/** 物料管理接口 */
@Controller('materials')
export class MaterialsController {
  constructor(private readonly materialsService: MaterialsService) {}

  /** 查询物料列表 */
  @Get()
  findAll(@Query('keyword') keyword?: string) {
    return this.materialsService.findAll(keyword)
  }

  /** 查询物料详情 */
  @Get(':id')
  findOne(@Param('id') id: string) {
    return this.materialsService.findOne(id)
  }

  /** 创建物料 */
  @Post()
  create(@Body() dto: CreateMaterialDto) {
    return this.materialsService.create(dto)
  }
}
