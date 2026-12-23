import {
  BadRequestException,
  ConflictException,
  ForbiddenException,
  Injectable,
  NotFoundException
} from '@nestjs/common'
import { Prisma } from '@prisma/client'

import { canPermission, type AuthUser } from '../../common/auth/auth-user'
import {
  assertDepartmentAccess,
  departmentWhere,
  resolveWriteDepartment
} from '../../common/auth/department-scope'
import { PrismaService } from '../../prisma/prisma.service'
import type { CreateSuppliersBatchDto } from './dto/create-suppliers-batch.dto'
import type { CreateSupplierDto } from './dto/create-supplier.dto'

/** 供应商服务：维护供应商档案 */
@Injectable()
export class SuppliersService {
  /** 注入数据库客户端 */
  constructor(private readonly prisma: PrismaService) {}

  /**
   * 查询供应商列表
   * @param keyword 编码或名称关键字
   * @returns 分页结果
   */
  async findAll(keyword: string | undefined, user: AuthUser) {
    const keywordWhere: Prisma.SupplierWhereInput = keyword
      ? {
          OR: [{ code: { contains: keyword } }, { name: { contains: keyword } }]
        }
      : {}
    // 部门条件与关键字条件通过 AND 合并，避免关键字 OR 覆盖部门隔离。
    const where: Prisma.SupplierWhereInput = {
      AND: [departmentWhere(user), keywordWhere]
    }

    const [items, total] = await Promise.all([
      this.prisma.supplier.findMany({ where, orderBy: { createdAt: 'desc' }, take: 100 }),
      this.prisma.supplier.count({ where })
    ])

    return { items, total, page: 1, pageSize: 100 }
  }

  /**
   * 查询供应商详情
   * @param id 供应商 ID
   * @returns 供应商信息
   */
  async findOne(id: string, user: AuthUser) {
    const supplier = await this.prisma.supplier.findUnique({ where: { id } })
    if (!supplier) {
      throw new NotFoundException('供应商不存在')
    }
    assertDepartmentAccess(user, supplier.department, '供应商')
    return supplier
  }

  /**
   * 创建供应商
   * @param dto 创建参数
   * @returns 新建供应商信息
   */
  async create(dto: CreateSupplierDto, user: AuthUser) {
    const data = this.normalizeSupplier(dto)
    if (!data.code || !data.name) {
      throw new BadRequestException('供应商编码和名称不能为空白')
    }

    try {
      return await this.prisma.supplier.create({
        data: {
          ...data,
          department: resolveWriteDepartment(user, dto.department)
        }
      })
    } catch (error) {
      // 重复编码属于用户可修正的输入冲突，转为 409 返回明确原因，避免前端只看到 500。
      if (error instanceof Prisma.PrismaClientKnownRequestError && error.code === 'P2002') {
        throw new ConflictException(`供应商编码已存在：${data.code}`)
      }
      throw error
    }
  }

  /**
   * 修改供应商档案
   * @param id 供应商 ID
   * @param dto 修改后的完整字段
   * @returns 更新后的供应商
   */
  async update(id: string, dto: CreateSupplierDto, user: AuthUser) {
    const existing = await this.prisma.supplier.findUnique({ where: { id } })
    if (!existing) throw new NotFoundException('供应商不存在')
    assertDepartmentAccess(user, existing.department, '供应商')
    const data = this.normalizeSupplier(dto)
    if (!data.code || !data.name) {
      throw new BadRequestException('供应商编码和名称不能为空白')
    }
    try {
      return await this.prisma.supplier.update({
        where: { id },
        data: {
          ...data,
          department: resolveWriteDepartment(user, dto.department, existing.department)
        }
      })
    } catch (error) {
      if (error instanceof Prisma.PrismaClientKnownRequestError && error.code === 'P2002') {
        throw new ConflictException(`供应商编码已存在：${data.code}`)
      }
      throw error
    }
  }

  /**
   * 删除尚未被报价或订单引用的供应商
   * @param id 供应商 ID
   * @returns 删除结果
   */
  async remove(id: string, user: AuthUser): Promise<{ success: boolean }> {
    const supplier = await this.prisma.supplier.findUnique({
      where: { id },
      include: {
        _count: { select: { quotations: true, purchaseOrders: true } }
      }
    })
    if (!supplier) throw new NotFoundException('供应商不存在')
    assertDepartmentAccess(user, supplier.department, '供应商')
    if (supplier._count.quotations || supplier._count.purchaseOrders) {
      throw new ConflictException('该供应商已被报价或订单引用，不能删除，可改为停用')
    }
    await this.prisma.supplier.delete({ where: { id } })
    return { success: true }
  }

  /**
   * 管理员批量创建供应商
   * @param dto 本次供应商列表
   * @param user 当前登录用户，写入权限只开放给管理员
   * @returns 真实写入后的供应商列表
   */
  async createBatch(dto: CreateSuppliersBatchDto, user: AuthUser) {
    if (!canPermission(user, 'suppliers:create')) {
      throw new ForbiddenException('当前账号没有批量创建供应商的权限')
    }

    const suppliers = dto.suppliers.map((supplier) => ({
      ...this.normalizeSupplier(supplier),
      department: resolveWriteDepartment(user, supplier.department)
    }))
    // 只有空格的编码或名称在清理后才为空，必须在事务前拦住，避免写入无意义主数据。
    if (suppliers.some((supplier) => !supplier.code || !supplier.name)) {
      throw new BadRequestException('供应商编码和名称不能为空白')
    }
    const codes = suppliers.map((supplier) => supplier.code)
    const duplicatedCodes = codes.filter((code, index) => codes.indexOf(code) !== index)
    if (duplicatedCodes.length) {
      throw new BadRequestException(`供应商编码重复：${[...new Set(duplicatedCodes)].join('、')}`)
    }

    // 预检查让常见重复编码直接返回可读原因，数据库唯一约束仍负责最终并发兜底。
    const existing = await this.prisma.supplier.findMany({
      where: { code: { in: codes } },
      select: { code: true }
    })
    if (existing.length) {
      throw new ConflictException(
        `以下供应商编码已存在：${existing.map((item) => item.code).join('、')}`
      )
    }

    // 使用数组事务确保任一条创建失败时整批回滚，不留下部分供应商。
    const items = await this.prisma.$transaction(
      suppliers.map((supplier) => this.prisma.supplier.create({ data: supplier }))
    )
    return { items, count: items.length }
  }

  /** 清理首尾空格并把空可选字段转为 null，避免批量写入出现空字符串。 */
  private normalizeSupplier(dto: CreateSupplierDto) {
    const optional = (value?: string | null) => {
      const normalized = value?.trim()
      return normalized ? normalized : null
    }
    return {
      code: dto.code.trim(),
      name: dto.name.trim(),
      contactName: optional(dto.contactName),
      contactPhone: optional(dto.contactPhone),
      email: optional(dto.email),
      address: optional(dto.address),
      status: dto.status ?? 'enabled'
    }
  }
}
