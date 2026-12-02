import type { LoginResponseDto, RoleDto, UserDto } from '@procure-sync/shared'
import { Injectable, UnauthorizedException } from '@nestjs/common'
import type { Role, User } from '@prisma/client'
import bcrypt from 'bcryptjs'
import { randomUUID } from 'node:crypto'

import { PrismaService } from '../../prisma/prisma.service'
import type { LoginDto } from './dto/login.dto'

/** 认证服务：校验数据库中的用户密码并签发临时令牌 */
@Injectable()
export class AuthService {
  /** 注入数据库客户端，用于查询用户与角色 */
  constructor(private readonly prisma: PrismaService) {}

  /**
   * 账号登录
   * @param dto 登录参数
   * @returns 登录令牌与用户信息
   */
  async login(dto: LoginDto): Promise<LoginResponseDto> {
    const user = await this.prisma.user.findUnique({
      where: { username: dto.username.trim() },
      include: { role: true }
    })

    if (!user || user.status !== 'enabled') {
      throw new UnauthorizedException('账号或密码错误')
    }

    const passwordMatched = await bcrypt.compare(dto.password, user.passwordHash)
    if (!passwordMatched) {
      throw new UnauthorizedException('账号或密码错误')
    }

    return {
      accessToken: randomUUID(),
      tokenType: 'Bearer',
      user: this.toUserDto(user)
    }
  }

  /**
   * 将数据库用户转换为共享 DTO
   * @param user 带角色信息的数据库用户
   * @returns 前端可用的用户信息
   */
  private toUserDto(user: User & { role: Role }): UserDto {
    const role: RoleDto = {
      id: user.role.id,
      code: user.role.code,
      name: user.role.name,
      description: user.role.description ?? undefined
    }

    return {
      id: user.id,
      username: user.username,
      displayName: user.displayName,
      roleId: user.roleId,
      role,
      status: user.status === 'disabled' ? 'disabled' : 'enabled',
      createdAt: user.createdAt.toISOString(),
      updatedAt: user.updatedAt.toISOString()
    }
  }
}
