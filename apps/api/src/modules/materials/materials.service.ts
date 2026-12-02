import type { MaterialDto, PageResult } from '@procure-sync/shared'
import { Injectable, NotFoundException } from '@nestjs/common'

import type { CreateMaterialDto } from './dto/create-material.dto'

/** 物料服务：仅保留空实现 */
@Injectable()
export class MaterialsService {
  /**
   * 查询物料列表（占位）
   * @returns 空分页结果
   */
  findAll(): PageResult<MaterialDto> {
    return { items: [], total: 0, page: 1, pageSize: 20 }
  }

  /**
   * 查询物料详情（占位）
   * @param _id 物料 ID
   */
  findOne(_id: string): MaterialDto {
    throw new NotFoundException('物料详情待实现')
  }

  /**
   * 创建物料（占位）
   * @param dto 创建参数
   * @returns 占位物料信息
   */
  create(dto: CreateMaterialDto): MaterialDto {
    const now = new Date().toISOString()
    return {
      id: 'placeholder',
      code: dto.code,
      name: dto.name,
      spec: dto.spec,
      unit: dto.unit,
      category: dto.category,
      safetyStock: dto.safetyStock,
      status: dto.status ?? 'enabled',
      createdAt: now,
      updatedAt: now
    }
  }
}
