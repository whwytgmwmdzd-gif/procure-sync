import { Body, Controller, Delete, Get, Param, Post, Put } from '@nestjs/common'

import { RequireAnyPermission, RequirePermission } from '../../common/auth/permission.guard'
import { CreateRoleDto, UpdateRoleDto, UpdateRolePermissionsDto } from './dto/create-role.dto'
import { RolesService } from './roles.service'

/** 角色与按钮权限接口 */
@Controller('roles')
export class RolesController {
  /** 注入角色服务 */
  constructor(private readonly rolesService: RolesService) {}

  /** 查询角色列表及每个角色的权限 */
  @Get()
  @RequireAnyPermission('users:view', 'roles:view')
  findAll() {
    return this.rolesService.findAll()
  }

  /** 查询可供勾选的完整权限目录 */
  @Get('permissions/catalog')
  @RequirePermission('roles:view')
  findPermissionCatalog() {
    return this.rolesService.findPermissionCatalog()
  }

  /** 新建自定义角色 */
  @Post()
  @RequirePermission('roles:edit')
  create(@Body() dto: CreateRoleDto) {
    return this.rolesService.create(dto)
  }

  /** 修改角色名称与说明 */
  @Put(':id')
  @RequirePermission('roles:edit')
  update(@Param('id') id: string, @Body() dto: UpdateRoleDto) {
    return this.rolesService.update(id, dto)
  }

  /** 整体保存某个角色的按钮权限 */
  @Put(':id/permissions')
  @RequirePermission('roles:edit')
  updatePermissions(
    @Param('id') id: string,
    @Body() dto: UpdateRolePermissionsDto
  ) {
    return this.rolesService.updatePermissions(id, dto.permissions)
  }

  /** 删除未使用的自定义角色 */
  @Delete(':id')
  @RequirePermission('roles:edit')
  remove(@Param('id') id: string) {
    return this.rolesService.remove(id)
  }
}
