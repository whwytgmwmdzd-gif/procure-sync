import { Injectable, NotFoundException } from '@nestjs/common'

import { PrismaService } from '../../prisma/prisma.service'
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
  async findAll(keyword?: string) {
    const where = keyword
      ? {
          OR: [{ code: { contains: keyword } }, { name: { contains: keyword } }]
        }
      : undefined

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
  async findOne(id: string) {
    const supplier = await this.prisma.supplier.findUnique({ where: { id } })
    if (!supplier) {
      throw new NotFoundException('供应商不存在')
    }
    return supplier
  }

  /**
   * 创建供应商
   * @param dto 创建参数
   * @returns 新建供应商信息
   */
  create(dto: CreateSupplierDto) {
    return this.prisma.supplier.create({
      data: {
        code: dto.code,
        name: dto.name,
        contactName: dto.contactName,
        contactPhone: dto.contactPhone,
        email: dto.email,
        address: dto.address,
        status: dto.status ?? 'enabled'
      }
    })
  }
}
