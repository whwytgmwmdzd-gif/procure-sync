import type { PageResult, RoleDto, UserDto } from '@procure-sync/shared'
import {
  BadRequestException,
  ConflictException,
  ForbiddenException,
  Injectable,
  NotFoundException
} from '@nestjs/common'
import { Prisma } from '@prisma/client'
import bcrypt from 'bcryptjs'

import { ALL_PERMISSION_CODES } from '../../common/auth/permissions'
import { DEFAULT_DEPARTMENT } from '../../common/auth/department-scope'
import { PrismaService } from '../../prisma/prisma.service'
import type { CreateUserDto } from './dto/create-user.dto'
import type { UpdateUserDto } from './dto/update-user.dto'

/** 用户服务：维护登录账号、角色与启停状态 */
@Injectable()
export class UsersService {
  /** 注入数据库客户端 */
  constructor(private readonly prisma: PrismaService) {}

  /**
   * 查询人员列表
   * @param keyword 账号或姓名关键字
   * @returns 人员分页结果
   */
  async findAll(keyword?: string): Promise<PageResult<UserDto>> {
    const where = keyword?.trim()
      ? {
          OR: [
            { username: { contains: keyword.trim() } },
            { displayName: { contains: keyword.trim() } }
          ]
        }
      : undefined
    const [users, total] = await Promise.all([
      this.prisma.user.findMany({
        where,
        include: { role: { include: { permissions: true } } },
        orderBy: [{ createdAt: 'asc' }],
        take: 100
      }),
      this.prisma.user.count({ where })
    ])
    const departments = await this.departmentMap(users.map((user) => user.id))
    return {
      items: users.map((user) => this.toUserDto(user, departments.get(user.id))),
      total,
      page: 1,
      pageSize: 100
    }
  }

  /**
   * 查询人员详情
   * @param id 用户 ID
   * @returns 人员信息
   */
  async findOne(id: string): Promise<UserDto> {
    const user = await this.prisma.user.findUnique({
      where: { id },
      include: { role: { include: { permissions: true } } }
    })
    if (!user) throw new NotFoundException('人员不存在')
    return this.toUserDto(user, await this.findDepartment(user.id))
  }

  /**
   * 创建人员账号
   * @param dto 创建参数
   * @returns 新建人员信息
   */
  async create(dto: CreateUserDto): Promise<UserDto> {
    const username = dto.username.trim()
    const displayName = dto.displayName.trim()
    if (!username || !displayName) {
      throw new BadRequestException('账号和显示名称不能为空白')
    }
    const role = await this.prisma.role.findUnique({ where: { id: dto.roleId } })
    if (!role) throw new BadRequestException('所选角色不存在')

    try {
      const user = await this.prisma.user.create({
        data: {
          username,
          displayName,
          passwordHash: await bcrypt.hash(dto.password, 10),
          roleId: role.id,
          status: dto.status ?? 'enabled'
        },
        include: { role: { include: { permissions: true } } }
      })
      await this.saveDepartment(user.id, dto.department ?? '')
      return this.toUserDto(user, dto.department ?? '')
    } catch (error) {
      if (error instanceof Prisma.PrismaClientKnownRequestError && error.code === 'P2002') {
        throw new ConflictException(`账号已存在：${username}`)
      }
      throw error
    }
  }

  /**
   * 修改人员信息、角色、状态并按需重置密码
   * @param id 用户 ID
   * @param dto 修改参数
   * @param currentUser 当前操作人
   * @returns 更新后的人员信息
   */
  async update(id: string, dto: UpdateUserDto, currentUser: { id: string }): Promise<UserDto> {
    const existing = await this.prisma.user.findUnique({
      where: { id },
      include: { role: true }
    })
    if (!existing) throw new NotFoundException('人员不存在')

    const nextRoleId = dto.roleId ?? existing.roleId
    const nextStatus = dto.status ?? existing.status
    const nextRole = nextRoleId === existing.roleId
      ? existing.role
      : await this.prisma.role.findUnique({ where: { id: nextRoleId } })
    if (!nextRole) throw new BadRequestException('所选角色不存在')
    if (id === currentUser.id && nextStatus === 'disabled') {
      throw new BadRequestException('不能停用当前登录账号')
    }

    // 至少保留一个启用的管理员，避免误操作导致系统无人可管理。
    if (
      existing.role.code === 'admin' &&
      (nextRole.code !== 'admin' || nextStatus !== 'enabled')
    ) {
      const otherAdmins = await this.prisma.user.count({
        where: {
          id: { not: id },
          status: 'enabled',
          role: { code: 'admin' }
        }
      })
      if (!otherAdmins) throw new BadRequestException('至少保留一个启用的管理员账号')
    }

    const data: Prisma.UserUpdateInput = {
      displayName: dto.displayName?.trim() || existing.displayName,
      role: { connect: { id: nextRoleId } },
      status: nextStatus
    }
    if (dto.password) {
      data.passwordHash = await bcrypt.hash(dto.password, 10)
      // 重置密码后让其他终端的旧会话失效，当前操作人修改自己时保留当前会话。
      if (id !== currentUser.id) {
        await this.prisma.loginSession.deleteMany({ where: { userId: id } })
      }
    }
    if (dto.department !== undefined) {
      // department 为可选扩展字段，使用参数化原始 SQL 写入以兼容未重新生成的 Prisma 客户端。
      await this.saveDepartment(id, dto.department)
    }

    const user = await this.prisma.user.update({
      where: { id },
      data,
      include: { role: { include: { permissions: true } } }
    })
    const department =
      dto.department !== undefined ? dto.department.trim() : await this.findDepartment(id)
    return this.toUserDto(user, department)
  }

  /**
   * 删除未被业务历史引用的人员账号
   * @param id 用户 ID
   * @param currentUser 当前操作人
   * @returns 删除结果
   */
  async remove(id: string, currentUser: { id: string }): Promise<{ success: boolean }> {
    if (id === currentUser.id) throw new ForbiddenException('不能删除当前登录账号')
    const existing = await this.prisma.user.findUnique({
      where: { id },
      include: {
        role: true,
        _count: { select: { purchaseRequests: true, approvalRecords: true } }
      }
    })
    if (!existing) throw new NotFoundException('人员不存在')
    if (existing.role.code === 'admin') {
      const adminCount = await this.prisma.user.count({ where: { role: { code: 'admin' } } })
      if (adminCount <= 1) throw new BadRequestException('至少保留一个管理员账号')
    }
    if (existing._count.purchaseRequests || existing._count.approvalRecords) {
      throw new ConflictException('该人员存在采购申请或审批记录，不能删除，可改为停用账号')
    }
    await this.prisma.user.delete({ where: { id } })
    return { success: true }
  }

  /** 将带角色权限的数据库用户转换为共享 DTO */
  private toUserDto(user: {
    id: string
    username: string
    displayName: string
    roleId: string
    status: string
    createdAt: Date
    updatedAt: Date
    role: {
      id: string
      code: string
      name: string
      description: string | null
      permissions: Array<{ permission: string }>
    }
  }, department?: string | null): UserDto {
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
      department: department?.trim() || DEFAULT_DEPARTMENT,
      roleId: user.roleId,
      role,
      status: user.status === 'disabled' ? 'disabled' : 'enabled',
      createdAt: user.createdAt.toISOString(),
      updatedAt: user.updatedAt.toISOString()
    }
  }

  /** 读取单个用户的部门；列尚未迁移或为空时回退默认部门。 */
  private async findDepartment(userId: string): Promise<string> {
    try {
      const rows = await this.prisma.$queryRaw<Array<{ department: string | null }>>`
        SELECT "department" FROM "users" WHERE "id" = ${userId}::uuid
      `
      return rows[0]?.department?.trim() || DEFAULT_DEPARTMENT
    } catch {
      return DEFAULT_DEPARTMENT
    }
  }

  /** 批量读取部门映射，避免人员列表产生 N+1 查询。 */
  private async departmentMap(userIds: string[]): Promise<Map<string, string>> {
    if (!userIds.length) return new Map()
    try {
      const rows = await this.prisma.$queryRaw<
        Array<{ id: string; department: string | null }>
      >`
        SELECT "id", "department" FROM "users" WHERE "id" = ANY(${userIds}::uuid[])
      `
      return new Map(
        rows.map((row) => [row.id, row.department?.trim() || DEFAULT_DEPARTMENT])
      )
    } catch {
      return new Map(userIds.map((userId) => [userId, DEFAULT_DEPARTMENT]))
    }
  }

  /** 更新可选部门字段；参数化 SQL 不引入字符串拼接。 */
  private async saveDepartment(userId: string, department: string): Promise<void> {
    try {
      await this.prisma.$executeRaw`
        UPDATE "users" SET "department" = ${department.trim() || DEFAULT_DEPARTMENT}
        WHERE "id" = ${userId}::uuid
      `
    } catch {
      // 兼容尚未执行部门列迁移的旧库，不阻断原有人员管理流程。
    }
  }
}
