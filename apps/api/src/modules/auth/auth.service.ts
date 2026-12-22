import type { LoginResponseDto, RoleDto, UserDto } from '@procure-sync/shared'
import { Injectable, UnauthorizedException } from '@nestjs/common'
import type { Role, User } from '@prisma/client'
import bcrypt from 'bcryptjs'
import { createHash, randomBytes } from 'node:crypto'

import { ALL_PERMISSION_CODES } from '../../common/auth/permissions'
import { PrismaService } from '../../prisma/prisma.service'
import type { LoginDto } from './dto/login.dto'

/** 带角色按钮权限的数据库用户类型 */
type UserWithRolePermissions = User & {
  /** 当前角色及其权限映射 */
  role: Role & {
    /** 角色拥有的按钮权限记录 */
    permissions: Array<{ permission: string }>
  }
}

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
      include: { role: { include: { permissions: true } } }
    })

    if (!user || user.status !== 'enabled') {
      throw new UnauthorizedException('账号或密码错误')
    }

    const passwordMatched = await bcrypt.compare(dto.password, user.passwordHash)
    if (!passwordMatched) {
      throw new UnauthorizedException('账号或密码错误')
    }

    const accessToken = randomBytes(32).toString('hex')
    await this.prisma.$transaction([
      this.prisma.loginSession.deleteMany({ where: { expiresAt: { lte: new Date() } } }),
      this.prisma.loginSession.create({ data: {
        tokenHash: this.digest(accessToken), userId: user.id,
        expiresAt: new Date(Date.now() + 8 * 60 * 60 * 1000)
      } })
    ])
    return {
      accessToken,
      tokenType: 'Bearer',
      user: this.toUserDto(user)
    }
  }

  /** 登录令牌以摘要检索，数据库中不保存可直接使用的凭据 */
  private digest(token: string): string {
    return createHash('sha256').update(token).digest('hex')
  }

  /** 每次使用会话时核对有效期及账号的当前权限 */
  async authenticate(authorization?: string) {
    const token = authorization?.match(/^Bearer ([a-f0-9]{64})$/i)?.[1]
    const session = token ? await this.prisma.loginSession.findUnique({
      where: { tokenHash: this.digest(token) },
      include: {
        user: {
          select: {
            id: true,
            displayName: true,
            status: true,
            role: { select: { code: true, permissions: { select: { permission: true } } } }
          }
        }
      }
    }) : null
    if (!session || session.expiresAt <= new Date() || session.user.status !== 'enabled') {
      throw new UnauthorizedException('登录已失效，请重新登录')
    }
    const permissions =
      session.user.role.code === 'admin'
        ? [...ALL_PERMISSION_CODES]
        : session.user.role.permissions.map((item) => item.permission)
    return {
      id: session.user.id,
      displayName: session.user.displayName,
      role: session.user.role.code,
      permissions
    }
  }

  /** 仅注销当前终端提交的会话 */
  async logout(authorization?: string) {
    const token = authorization?.match(/^Bearer ([a-f0-9]{64})$/i)?.[1]
    if (token) await this.prisma.loginSession.deleteMany({ where: { tokenHash: this.digest(token) } })
  }

  /**
   * 将数据库用户转换为共享 DTO
   * @param user 带角色信息的数据库用户
   * @returns 前端可用的用户信息
   */
  private toUserDto(user: UserWithRolePermissions): UserDto {
    const permissions =
      user.role.code === 'admin'
        ? [...ALL_PERMISSION_CODES]
        : user.role.permissions.map((item) => item.permission)
    const role: RoleDto = {
      id: user.role.id,
      code: user.role.code,
      name: user.role.name,
      description: user.role.description ?? undefined,
      permissions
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
