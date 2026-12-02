import type { OrderDto, PageResult } from '@procure-sync/shared'
import { Injectable, NotFoundException } from '@nestjs/common'

import type { CreateOrderDto } from './dto/create-order.dto'

/** 采购订单服务：仅保留空实现 */
@Injectable()
export class OrdersService {
  /**
   * 查询订单列表（占位）
   * @returns 空分页结果
   */
  findAll(): PageResult<OrderDto> {
    return { items: [], total: 0, page: 1, pageSize: 20 }
  }

  /**
   * 查询订单详情（占位）
   * @param _id 订单 ID
   */
  findOne(_id: string): OrderDto {
    throw new NotFoundException('订单详情待实现')
  }

  /**
   * 创建采购订单（占位）
   * @param dto 创建参数
   * @returns 占位订单信息
   */
  create(dto: CreateOrderDto): OrderDto {
    const now = new Date().toISOString()
    return {
      id: 'placeholder',
      orderNo: 'PO-PLACEHOLDER',
      supplierId: dto.supplierId,
      requestId: dto.requestId,
      status: 'draft',
      totalAmount: 0,
      expectedDate: dto.expectedDate,
      items: [],
      createdAt: now,
      updatedAt: now
    }
  }
}
