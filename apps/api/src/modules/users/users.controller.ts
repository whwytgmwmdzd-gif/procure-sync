import { Body, Controller, Get, Param, Post } from '@nestjs/common'

import { CreateUserDto } from './dto/create-user.dto'
import { UsersService } from './users.service'

/** 用户管理接口 */
@Controller('users')
export class UsersController {
  constructor(private readonly usersService: UsersService) {}

  /** 查询用户列表 */
  @Get()
  findAll() {
    return this.usersService.findAll()
  }

  /** 查询用户详情 */
  @Get(':id')
  findOne(@Param('id') id: string) {
    return this.usersService.findOne(id)
  }

  /** 创建用户 */
  @Post()
  create(@Body() dto: CreateUserDto) {
    return this.usersService.create(dto)
  }
}
