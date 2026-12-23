import { Injectable } from '@nestjs/common'

import type { AuthUser } from '../../common/auth/auth-user'
import { departmentWhere } from '../../common/auth/department-scope'
import { PrismaService } from '../../prisma/prisma.service'

/** 审批服务：提供真实待办、审批记录与审批落库能力 */
@Injectable()
export class ApprovalsService {
  /** 注入数据库客户端 */
  constructor(private readonly prisma: PrismaService) {}

  /**
   * 查询待审批的采购申请
   * @returns 待审批分页结果
   */
  async findPending(user: AuthUser) {
    // 部门负责人只看到本部门待办；跨部门角色保留全公司审批池。
    const where = {
      AND: [
        { status: 'submitted', applicantId: { not: user.id } },
        departmentWhere(user)
      ]
    }
    const [items, total] = await Promise.all([
      this.prisma.purchaseRequest.findMany({
        where,
        include: {
          applicant: { select: { displayName: true } },
          items: { include: { material: true } },
          approvals: { orderBy: { createdAt: 'desc' }, take: 1 }
        },
        orderBy: { submittedAt: 'desc' },
        take: 100
      }),
      this.prisma.purchaseRequest.count({ where })
    ])

    return { items, total, page: 1, pageSize: 100 }
  }

  /**
   * 查询审批历史记录，带申请单号与审批人名称
   * @returns 审批记录列表
   */
  async findRecords(user: AuthUser) {
    const scope = departmentWhere(user)
    const where = scope.department
      ? { request: { department: scope.department } }
      : undefined
    const records = await this.prisma.approvalRecord.findMany({
      where,
      include: { request: true, approver: true },
      orderBy: { createdAt: 'desc' },
      take: 100
    })

    return records.map((record) => ({
      id: record.id,
      requestId: record.requestId,
      requestNo: record.request.requestNo,
      title: record.request.title,
      approverName: record.approver.displayName,
      step: record.step,
      action: record.action,
      comment: record.comment,
      createdAt: record.createdAt.toISOString()
    }))
  }

}
