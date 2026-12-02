import { Injectable, NotFoundException } from '@nestjs/common'

import { PrismaService } from '../../prisma/prisma.service'
import type { CreateMaterialDto } from './dto/create-material.dto'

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
   * 创建物料
   * @param dto 创建参数
   * @returns 新建物料信息
   */
  create(dto: CreateMaterialDto) {
    return this.prisma.material.create({
      data: {
        code: dto.code,
        name: dto.name,
        spec: dto.spec,
        unit: dto.unit,
        category: dto.category,
        safetyStock: dto.safetyStock,
        status: dto.status ?? 'enabled'
      }
    })
  }
}
