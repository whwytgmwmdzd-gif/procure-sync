import type { PageResult, UserDto } from '@procure-sync/shared'
import { Injectable, NotFoundException } from '@nestjs/common'

import type { CreateUserDto } from './dto/create-user.dto'

/** 用户服务：仅保留空实现 */
@Injectable()
export class UsersService {
  /**
   * 查询用户列表（占位）
   * @returns 空分页结果
   */
  findAll(): PageResult<UserDto> {
    return { items: [], total: 0, page: 1, pageSize: 20 }
  }

  /**
   * 查询用户详情（占位）
   * @param _id 用户 ID
   */
  findOne(_id: string): UserDto {
    throw new NotFoundException('用户详情待实现')
  }

  /**
   * 创建用户（占位）
   * @param dto 创建参数
   * @returns 占位用户信息
   */
  create(dto: CreateUserDto): UserDto {
    const now = new Date().toISOString()
    return {
      id: 'placeholder',
      username: dto.username,
      displayName: dto.displayName,
      roleId: dto.roleId,
      status: dto.status ?? 'enabled',
      createdAt: now,
      updatedAt: now
    }
  }
}
