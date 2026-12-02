import type { PageResult, PurchaseRequestDto } from '@procure-sync/shared'
import { Injectable, NotFoundException } from '@nestjs/common'

import type { CreatePurchaseRequestDto } from './dto/create-purchase-request.dto'

/** 采购申请服务：仅保留空实现 */
@Injectable()
export class PurchaseRequestsService {
  /**
   * 查询采购申请列表（占位）
   * @returns 空分页结果
   */
  findAll(): PageResult<PurchaseRequestDto> {
    return { items: [], total: 0, page: 1, pageSize: 20 }
  }

  /**
   * 查询采购申请详情（占位）
   * @param _id 采购申请 ID
   */
  findOne(_id: string): PurchaseRequestDto {
    throw new NotFoundException('采购申请详情待实现')
  }

  /**
   * 创建采购申请（占位）
   * @param dto 创建参数
   * @returns 占位采购申请信息
   */
  create(dto: CreatePurchaseRequestDto): PurchaseRequestDto {
    const now = new Date().toISOString()
    return {
      id: 'placeholder',
      requestNo: 'PR-PLACEHOLDER',
      title: dto.title,
      applicantId: 'placeholder',
      department: dto.department,
      reason: dto.reason,
      status: 'draft',
      totalAmount: 0,
      items: [],
      createdAt: now,
      updatedAt: now
    }
  }
}
