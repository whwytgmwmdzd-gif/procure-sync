import type { RoleDto } from '@procure-sync/shared'
import {
  BadRequestException,
  ConflictException,
  ForbiddenException,
  Injectable,
  NotFoundException
} from '@nestjs/common'
import { Prisma } from '@prisma/client'

import {
  ALL_PERMISSION_CODES,
  PERMISSION_CATALOG,
  isPermissionCode
} from '../../common/auth/permissions'
import { PrismaService } from '../../prisma/prisma.service'
import type { CreateRoleDto, UpdateRoleDto } from './dto/create-role.dto'

/** 内置角色编码，禁止删除以保证系统始终存在可管理角色 */
const BUILTIN_ROLE_CODES = ['admin', 'approver', 'user']

/** 角色服务：维护角色资料与按钮级权限映射 */
@Injectable()
export class RolesService {
  /** 注入数据库客户端 */
  constructor(private readonly prisma: PrismaService) {}

  /** 查询角色及其按钮权限和人员数量 */
  async findAll() {
    const roles = await this.prisma.role.findMany({
      include: {
        permissions: { select: { permission: true } },
        _count: { select: { users: true } }
      },
      orderBy: [{ createdAt: 'asc' }]
    })
    return roles.map((role) => ({
      ...this.toRoleDto(role),
      /** 当前角色下的人员数量，便于删除前提示 */
      userCount: role._count.users
    }))
  }

  /** 返回完整按钮权限目录，供前端分组勾选 */
  findPermissionCatalog() {
    return PERMISSION_CATALOG
  }

  /**
   * 新建自定义角色
   * @param dto 角色编码、名称、说明与初始权限
   * @returns 新建角色
   */
  async create(dto: CreateRoleDto) {
    const code = dto.code.trim().toLowerCase()
    if (code === 'admin') throw new BadRequestException('管理员角色编码为系统保留值')
    const permissions = this.normalizePermissions(dto.permissions ?? [])
    try {
      const role = await this.prisma.role.create({
        data: {
          code,
          name: dto.name.trim(),
          description: dto.description?.trim() || null,
          permissions: {
            create: permissions.map((permission) => ({ permission }))
          }
        },
        include: { permissions: { select: { permission: true } }, _count: { select: { users: true } } }
      })
      return { ...this.toRoleDto(role), userCount: role._count.users }
    } catch (error) {
      if (error instanceof Prisma.PrismaClientKnownRequestError && error.code === 'P2002') {
        throw new ConflictException(`角色编码已存在：${code}`)
      }
      throw error
    }
  }

  /**
   * 修改角色名称与说明，不修改已被业务引用的角色编码
   * @param id 角色 ID
   * @param dto 修改参数
   * @returns 更新后的角色
   */
  async update(id: string, dto: UpdateRoleDto) {
    const existing = await this.prisma.role.findUnique({ where: { id } })
    if (!existing) throw new NotFoundException('角色不存在')
    const role = await this.prisma.role.update({
      where: { id },
      data: {
        name: dto.name.trim(),
        description: dto.description?.trim() || null
      },
      include: { permissions: { select: { permission: true } }, _count: { select: { users: true } } }
    })
    return { ...this.toRoleDto(role), userCount: role._count.users }
  }

  /**
   * 整体替换角色的按钮权限
   * @param id 角色 ID
   * @param permissions 完整权限编码列表
   * @returns 更新后的角色
   */
  async updatePermissions(id: string, permissions: string[]) {
    const existing = await this.prisma.role.findUnique({ where: { id } })
    if (!existing) throw new NotFoundException('角色不存在')
    if (existing.code === 'admin') {
      throw new BadRequestException('系统管理员固定拥有全部权限，不能单独修改')
    }
    const normalized = this.normalizePermissions(permissions)
    const role = await this.prisma.$transaction(async (transaction) => {
      await transaction.rolePermission.deleteMany({ where: { roleId: id } })
      if (normalized.length) {
        await transaction.rolePermission.createMany({
          data: normalized.map((permission) => ({ roleId: id, permission }))
        })
      }
      return transaction.role.findUniqueOrThrow({
        where: { id },
        include: {
          permissions: { select: { permission: true } },
          _count: { select: { users: true } }
        }
      })
    })
    return { ...this.toRoleDto(role), userCount: role._count.users }
  }

  /**
   * 删除没有人员使用的自定义角色
   * @param id 角色 ID
   * @returns 删除结果
   */
  async remove(id: string): Promise<{ success: boolean }> {
    const existing = await this.prisma.role.findUnique({
      where: { id },
      include: { _count: { select: { users: true } } }
    })
    if (!existing) throw new NotFoundException('角色不存在')
    if (BUILTIN_ROLE_CODES.includes(existing.code)) {
      throw new ForbiddenException('系统内置角色不能删除')
    }
    if (existing._count.users) {
      throw new ConflictException('该角色仍有人员使用，请先调整人员角色')
    }
    await this.prisma.role.delete({ where: { id } })
    return { success: true }
  }

  /** 校验权限目录并去除重复项 */
  private normalizePermissions(permissions: string[]): string[] {
    const invalid = permissions.filter((permission) => !isPermissionCode(permission))
    if (invalid.length) {
      throw new BadRequestException(`包含未知权限编码：${[...new Set(invalid)].join('、')}`)
    }
    return [...new Set(permissions)]
  }

  /** 将数据库角色转换为 DTO，管理员始终返回完整权限 */
  private toRoleDto(role: {
    id: string
    code: string
    name: string
    description: string | null
    permissions: Array<{ permission: string }>
  }): RoleDto {
    return {
      id: role.id,
      code: role.code,
      name: role.name,
      description: role.description ?? undefined,
      permissions:
        role.code === 'admin'
          ? [...ALL_PERMISSION_CODES]
          : role.permissions.map((item) => item.permission)
    }
  }
}
