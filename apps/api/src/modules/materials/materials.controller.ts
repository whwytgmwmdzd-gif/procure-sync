import { Body, Controller, Delete, Get, Param, Post, Put, Query } from '@nestjs/common'

import { RequirePermission } from '../../common/auth/permission.guard'
import { CurrentUser, type AuthUser } from '../../common/auth/auth-user'
import { CreateMaterialsBatchDto } from './dto/create-materials-batch.dto'
import { CreateMaterialDto } from './dto/create-material.dto'
import { UpdateMaterialOptionsDto } from './dto/update-material-options.dto'
import { MaterialsService } from './materials.service'

/** 物料管理接口 */
@Controller('materials')
export class MaterialsController {
  constructor(private readonly materialsService: MaterialsService) {}

  /** 查询物料列表 */
  @Get()
  @RequirePermission('materials:view')
  findAll(@Query('keyword') keyword?: string) {
    return this.materialsService.findAll(keyword)
  }

  /** 查询物料表单下拉预设，供新建物料弹窗使用 */
  @Get('options')
  @RequirePermission('materials:view')
  findOptions() {
    return this.materialsService.findOptions()
  }

  /** 管理员整体更新物料表单下拉预设 */
  @Put('options')
  @RequirePermission('settings:edit')
  updateOptions(@Body() dto: UpdateMaterialOptionsDto, @CurrentUser() user: AuthUser) {
    return this.materialsService.updateOptions(dto, user)
  }

  /** 查询物料详情 */
  @Get(':id')
  @RequirePermission('materials:view')
  findOne(@Param('id') id: string) {
    return this.materialsService.findOne(id)
  }

  /** 管理员批量创建物料，供 AI 确认后调用 */
  @Post('batch')
  @RequirePermission('materials:create')
  createBatch(
    @Body() dto: CreateMaterialsBatchDto,
    @CurrentUser() user: AuthUser
  ) {
    return this.materialsService.createBatch(dto, user)
  }

  /** 创建物料 */
  @Post()
  @RequirePermission('materials:create')
  create(@Body() dto: CreateMaterialDto) {
    return this.materialsService.create(dto)
  }

  /** 修改物料主数据 */
  @Put(':id')
  @RequirePermission('materials:edit')
  update(@Param('id') id: string, @Body() dto: CreateMaterialDto) {
    return this.materialsService.update(id, dto)
  }

  /** 删除未被业务单据引用的物料 */
  @Delete(':id')
  @RequirePermission('materials:delete')
  remove(@Param('id') id: string) {
    return this.materialsService.remove(id)
  }
}
