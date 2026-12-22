import { BadRequestException, ConflictException, ForbiddenException, Injectable, NotFoundException } from '@nestjs/common'
import { Prisma } from '@prisma/client'

import { canPermission, type AuthUser } from '../../common/auth/auth-user'
import { PrismaService } from '../../prisma/prisma.service'
import type { CreateMaterialsBatchDto } from './dto/create-materials-batch.dto'
import type { CreateMaterialDto } from './dto/create-material.dto'
import type { UpdateMaterialOptionsDto } from './dto/update-material-options.dto'

/** 物料表单下拉字段标识与接口返回字段的映射 */
const MATERIAL_OPTION_FIELDS = [
  { field: 'material.spec', key: 'spec' },
  { field: 'material.unit', key: 'unit' },
  { field: 'material.category', key: 'category' }
] as const

/** 物料服务：维护物料主数据 */
@Injectable()
export class MaterialsService {
  /** 注入数据库客户端 */
  constructor(private readonly prisma: PrismaService) {}

  /**
   * 查询物料列表
   * @param keyword 编码或名称关键字
   * @returns 分页结果
   */
  async findAll(keyword?: string) {
    const where = keyword
      ? {
          OR: [{ code: { contains: keyword } }, { name: { contains: keyword } }]
        }
      : undefined

    const [items, total] = await Promise.all([
      this.prisma.material.findMany({ where, orderBy: { createdAt: 'desc' }, take: 100 }),
      this.prisma.material.count({ where })
    ])

    return { items, total, page: 1, pageSize: 100 }
  }

  /**
   * 查询物料详情
   * @param id 物料 ID
   * @returns 物料信息
   */
  async findOne(id: string) {
    const material = await this.prisma.material.findUnique({ where: { id } })
    if (!material) {
      throw new NotFoundException('物料不存在')
    }
    return material
  }

  /**
   * 查询物料表单下拉预设
   * @returns 规格型号、单位与分类的预设列表
   */
  async findOptions(): Promise<{ spec: string[]; unit: string[]; category: string[] }> {
    const rows = await this.prisma.dropdownOption.findMany({
      where: { field: { in: MATERIAL_OPTION_FIELDS.map((item) => item.field) } },
      orderBy: [{ field: 'asc' }, { sortOrder: 'asc' }]
    })
    const result: { spec: string[]; unit: string[]; category: string[] } = { spec: [], unit: [], category: [] }
    for (const row of rows) {
      const target = MATERIAL_OPTION_FIELDS.find((item) => item.field === row.field)
      if (target) result[target.key].push(row.value)
    }
    return result
  }

  /**
   * 管理员整体更新物料表单下拉预设
   * @param dto 三类字段的完整预设列表
   * @param user 当前登录用户
   * @returns 保存后的下拉预设
   */
  async updateOptions(
    dto: UpdateMaterialOptionsDto,
    user: AuthUser
  ): Promise<{ spec: string[]; unit: string[]; category: string[] }> {
    if (!canPermission(user, 'settings:edit')) {
      throw new ForbiddenException('当前账号没有修改物料下拉选项的权限')
    }
    const submitted: Record<(typeof MATERIAL_OPTION_FIELDS)[number]['key'], string[]> = {
      spec: dto.spec,
      unit: dto.unit,
      category: dto.category
    }
    const rows = MATERIAL_OPTION_FIELDS.flatMap(({ field, key }) => {
      // 同一字段内去重并保持管理员提交的顺序，避免唯一索引冲突。
      const uniqueValues = [...new Set(submitted[key].map((value) => value.trim()).filter(Boolean))]
      return uniqueValues.map((value, index) => ({ field, value, sortOrder: index }))
    })

    await this.prisma.$transaction(async (transaction) => {
      await transaction.dropdownOption.deleteMany({
        where: { field: { in: MATERIAL_OPTION_FIELDS.map((item) => item.field) } }
      })
      if (rows.length) {
        await transaction.dropdownOption.createMany({ data: rows })
      }
    })
    return this.findOptions()
  }

  /**
   * 创建物料
   * @param dto 创建参数
   * @returns 新建物料信息
   */
  async create(dto: CreateMaterialDto) {
    const data = this.normalizeMaterial(dto)
    if (!data.code || !data.name || !data.unit) {
      throw new BadRequestException('物料编码、名称和计量单位不能为空白')
    }

    try {
      return await this.prisma.material.create({ data })
    } catch (error) {
      // 重复编码属于可修正的输入冲突，转为 409 返回明确原因，避免前端只看到 500。
      if (error instanceof Prisma.PrismaClientKnownRequestError && error.code === 'P2002') {
        throw new ConflictException(`物料编码已存在：${data.code}`)
      }
      throw error
    }
  }

  /**
   * 修改物料主数据
   * @param id 物料 ID
   * @param dto 修改后的完整字段
   * @returns 更新后的物料
   */
  async update(id: string, dto: CreateMaterialDto) {
    const existing = await this.prisma.material.findUnique({ where: { id } })
    if (!existing) throw new NotFoundException('物料不存在')
    const data = this.normalizeMaterial(dto)
    if (!data.code || !data.name || !data.unit) {
      throw new BadRequestException('物料编码、名称和计量单位不能为空白')
    }
    try {
      return await this.prisma.material.update({ where: { id }, data })
    } catch (error) {
      if (error instanceof Prisma.PrismaClientKnownRequestError && error.code === 'P2002') {
        throw new ConflictException(`物料编码已存在：${data.code}`)
      }
      throw error
    }
  }

  /**
   * 删除尚未被申请明细或库存流水引用的物料
   * @param id 物料 ID
   * @returns 删除结果
   */
  async remove(id: string): Promise<{ success: boolean }> {
    const material = await this.prisma.material.findUnique({
      where: { id },
      include: {
        _count: { select: { requestItems: true, stockMovements: true } }
      }
    })
    if (!material) throw new NotFoundException('物料不存在')
    if (material._count.requestItems || material._count.stockMovements) {
      throw new ConflictException('该物料已被采购申请或库存流水引用，不能删除，可改为停用')
    }
    await this.prisma.material.delete({ where: { id } })
    return { success: true }
  }

  /**
   * 管理员批量创建物料
   * @param dto 本次物料列表
   * @param user 当前登录用户
   * @returns 真实写入后的物料列表
   */
  async createBatch(dto: CreateMaterialsBatchDto, user: AuthUser) {
    if (!canPermission(user, 'materials:create')) {
      throw new ForbiddenException('当前账号没有批量创建物料的权限')
    }

    const materials = dto.materials.map((material) => this.normalizeMaterial(material))
    if (materials.some((material) => !material.code || !material.name || !material.unit)) {
      throw new BadRequestException('物料编码、名称和计量单位不能为空白')
    }

    const codes = materials.map((material) => material.code)
    const duplicatedCodes = codes.filter((code, index) => codes.indexOf(code) !== index)
    if (duplicatedCodes.length) {
      throw new BadRequestException(`物料编码重复：${[...new Set(duplicatedCodes)].join('、')}`)
    }

    const existing = await this.prisma.material.findMany({
      where: { code: { in: codes } },
      select: { code: true }
    })
    if (existing.length) {
      throw new ConflictException(`以下物料编码已存在：${existing.map((item) => item.code).join('、')}`)
    }

    const items = await this.prisma.$transaction(
      materials.map((material) => this.prisma.material.create({ data: material }))
    )
    return { items, count: items.length }
  }

  /** 清理文本字段并把空可选值转为 null。 */
  private normalizeMaterial(dto: CreateMaterialDto) {
    const optional = (value?: string | null) => {
      const normalized = value?.trim()
      return normalized ? normalized : null
    }
    return {
      code: dto.code.trim(),
      name: dto.name.trim(),
      spec: optional(dto.spec),
      unit: dto.unit.trim(),
      category: optional(dto.category),
      safetyStock: dto.safetyStock ?? null,
      status: dto.status ?? 'enabled'
    }
  }
}
