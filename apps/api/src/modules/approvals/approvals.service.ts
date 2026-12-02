import type { ApprovalRecordDto, PageResult } from '@procure-sync/shared'
import { Injectable } from '@nestjs/common'

import type { CreateApprovalDto } from './dto/create-approval.dto'

/** 审批服务：仅保留空实现 */
@Injectable()
export class ApprovalsService {
  /**
   * 查询待审批列表（占位）
   * @returns 空分页结果
   */
  findPending(): PageResult<ApprovalRecordDto> {
    return { items: [], total: 0, page: 1, pageSize: 20 }
  }

  /**
   * 创建审批记录（占位）
   * @param dto 审批参数
   * @returns 占位审批记录
   */
  create(dto: CreateApprovalDto): ApprovalRecordDto {
    return {
      id: 'placeholder',
      requestId: dto.requestId,
      approverId: dto.approverId,
      step: dto.step,
      action: dto.action,
      comment: dto.comment,
      createdAt: new Date().toISOString()
    }
  }
}
