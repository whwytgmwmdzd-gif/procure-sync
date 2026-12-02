import type { PageResult, SupplierDto } from '@procure-sync/shared'
import { Injectable, NotFoundException } from '@nestjs/common'

import type { CreateSupplierDto } from './dto/create-supplier.dto'

/** 供应商服务：仅保留空实现 */
@Injectable()
export class SuppliersService {
  /**
   * 查询供应商列表（占位）
   * @returns 空分页结果
   */
  findAll(): PageResult<SupplierDto> {
    return { items: [], total: 0, page: 1, pageSize: 20 }
  }

  /**
   * 查询供应商详情（占位）
   * @param _id 供应商 ID
   */
  findOne(_id: string): SupplierDto {
    throw new NotFoundException('供应商详情待实现')
  }

  /**
   * 创建供应商（占位）
   * @param dto 创建参数
   * @returns 占位供应商信息
   */
  create(dto: CreateSupplierDto): SupplierDto {
    const now = new Date().toISOString()
    return {
      id: 'placeholder',
      code: dto.code,
      name: dto.name,
      contactName: dto.contactName,
      contactPhone: dto.contactPhone,
      email: dto.email,
      address: dto.address,
      status: dto.status ?? 'enabled',
      createdAt: now,
      updatedAt: now
    }
  }
}
