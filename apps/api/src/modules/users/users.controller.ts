import { Body, Controller, Delete, Get, Param, Post, Put, Query } from '@nestjs/common'

import { RequirePermission } from '../../common/auth/permission.guard'
import { CurrentUser } from '../../common/auth/auth-user'
import { CreateUserDto } from './dto/create-user.dto'
import { UpdateUserDto } from './dto/update-user.dto'
import { UsersService } from './users.service'

/** 用户管理接口 */
@Controller('users')
export class UsersController {
  constructor(private readonly usersService: UsersService) {}

  /** 查询用户列表 */
  @Get()
  @RequirePermission('users:view')
  findAll(@Query('keyword') keyword?: string) {
    return this.usersService.findAll(keyword)
  }

  /** 查询用户详情 */
  @Get(':id')
  @RequirePermission('users:view')
  findOne(@Param('id') id: string) {
    return this.usersService.findOne(id)
  }

  /** 创建用户 */
  @Post()
  @RequirePermission('users:create')
  create(@Body() dto: CreateUserDto) {
    return this.usersService.create(dto)
  }

  /** 修改人员信息、角色或状态 */
  @Put(':id')
  @RequirePermission('users:edit')
  update(
    @Param('id') id: string,
    @Body() dto: UpdateUserDto,
    @CurrentUser() user: { id: string }
  ) {
    return this.usersService.update(id, dto, user)
  }

  /** 删除未被业务历史引用的人员 */
  @Delete(':id')
  @RequirePermission('users:delete')
  remove(@Param('id') id: string, @CurrentUser() user: { id: string }) {
    return this.usersService.remove(id, user)
  }
}
