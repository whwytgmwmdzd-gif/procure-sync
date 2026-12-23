import { BadRequestException, ConflictException, ForbiddenException, Injectable, NotFoundException } from '@nestjs/common'

import { createDocumentNo } from '../../common/utils/document-number'
import {
  type AuthUser,
  canReview
} from '../../common/auth/auth-user'
import {
  assertDepartmentAccess,
  departmentWhere,
  resolveWriteDepartment
} from '../../common/auth/department-scope'
import { NotificationService } from '../notification/notification.service'
import { PrismaService } from '../../prisma/prisma.service'
import type { CreatePurchaseRequestDto } from './dto/create-purchase-request.dto'

/** 采购申请服务：负责物料申请与状态流转 */
@Injectable()
export class PurchaseRequestsService {
  /**
   * 注入数据库客户端与通知服务
   * @param prisma 数据库客户端
   * @param notification 飞书通知服务
   */
  constructor(
    private readonly prisma: PrismaService,
    private readonly notification: NotificationService
  ) {}

  /** 当前账号可见的采购申请范围：跨部门授权看全部，其余账号仅看本部门 */
  private visibilityScope(user: AuthUser) {
    return departmentWhere(user)
  }

  /**
   * 查询采购申请列表
   * @returns 分页结果
   */
  async findAll(user: AuthUser) {
    const where = this.visibilityScope(user)
    const [items, total] = await Promise.all([
      this.prisma.purchaseRequest.findMany({
        where,
        include: {
          applicant: { select: { displayName: true } },
          items: { include: { material: true } },
          approvals: { orderBy: { createdAt: 'desc' }, take: 1 }
        },
        orderBy: { createdAt: 'desc' },
        take: 100
      }),
      this.prisma.purchaseRequest.count({ where })
    ])

    return {
      items,
      total,
      page: 1,
      pageSize: 100
    }
  }

  /**
   * 查询采购申请详情
   * @param id 采购申请 ID
   * @returns 申请详情
   */
  async findOne(id: string, user: AuthUser) {
    const request = await this.prisma.purchaseRequest.findUnique({
      where: { id },
      include: {
        applicant: { select: { displayName: true } },
        items: { include: { material: true } },
        approvals: { orderBy: { createdAt: 'desc' }, take: 1 }
      }
    })
    if (!request) {
      throw new NotFoundException('采购申请不存在')
    }
    assertDepartmentAccess(user, request.department, '采购申请')
    return request
  }

  /**
   * 按申请单号查询详情
   * @param requestNo 业务单号
   * @param user 当前登录账号，普通账号仅能查看本部门单据
   * @returns 申请详情与审批记录
   */
  async findByNo(requestNo: string, user: AuthUser) {
    const request = await this.prisma.purchaseRequest.findUnique({
      where: { requestNo },
      include: {
        applicant: { select: { displayName: true } },
        items: { include: { material: true } },
        approvals: {
          orderBy: { createdAt: 'desc' },
          include: { approver: { select: { displayName: true } } }
        }
      }
    })
    if (!request) {
      throw new NotFoundException('采购申请不存在')
    }
    assertDepartmentAccess(user, request.department, '采购申请')
    return request
  }

  /**
   * 创建采购申请
   * @param dto 创建参数
   * @returns 新建采购申请
   */
  async create(dto: CreatePurchaseRequestDto, user: AuthUser) {
    const applicant = await this.prisma.user.findUnique({ where: { id: user.id } })
    if (!applicant) {
      throw new BadRequestException('系统缺少默认申请人，请先执行数据库种子')
    }

    const { items, totalAmount } = this.buildItems(dto)
    // 幂等键来自调用方的建单意图；空值表示普通创建，不做去重。
    const idempotencyKey = dto.idempotencyKey?.trim() || undefined
    if (idempotencyKey) {
      const existing = await this.prisma.purchaseRequest.findUnique({
        where: { idempotencyKey },
        include: { items: { include: { material: true } } }
      })
      // 重放同一意图时直接返回已创建的单据，避免重复占用库存和审批额度。
      if (existing) {
        assertDepartmentAccess(user, existing.department, '采购申请')
        return existing
      }
    }

    try {
      return await this.prisma.purchaseRequest.create({
        data: {
          requestNo: createDocumentNo('PR'),
          title: dto.title,
          applicantId: applicant.id,
          department: resolveWriteDepartment(user, dto.department),
          reason: dto.reason,
          status: 'draft',
          totalAmount,
          idempotencyKey,
          items: { create: items }
        },
        include: { items: { include: { material: true } } }
      })
    } catch (error) {
      // 并发重放时唯一索引可能先被另一个请求占用，回查并返回先写入的单据。
      if (idempotencyKey && (error as { code?: string }).code === 'P2002') {
        const existing = await this.prisma.purchaseRequest.findUnique({
          where: { idempotencyKey },
          include: { items: { include: { material: true } } }
        })
      if (existing) {
        assertDepartmentAccess(user, existing.department, '采购申请')
        return existing
      }
      }
      throw error
    }
  }

  /**
   * 提交采购申请
   * @param id 采购申请 ID
   * @returns 更新后的申请
   */
  async submit(id: string, user: AuthUser) {
    const request = await this.prisma.purchaseRequest.findUnique({
      where: { id },
      include: { applicant: true }
    })
    if (!request) {
      throw new NotFoundException('采购申请不存在')
    }
    assertDepartmentAccess(user, request.department, '采购申请')
    if (request.applicantId !== user.id) throw new BadRequestException('不能提交其他申请人的单据')
    if (request.status !== 'draft') throw new ConflictException('只有草稿可以提交，已驳回的申请请修改重提')

    const result = await this.prisma.purchaseRequest.updateMany({
      where: { id, status: request.status, applicantId: request.applicantId },
      data: { status: 'submitted', submittedAt: new Date() }
    })
    if (result.count !== 1) throw new BadRequestException('申请状态已变化，请刷新后重试')
    const updated = await this.prisma.purchaseRequest.findUniqueOrThrow({ where: { id } })

    // 飞书通知不参与主流程：发起后不等待结果
    void this.notification.sendApprovalEvent({
      event: 'submitted',
      requestNo: request.requestNo,
      title: request.title,
      amount: String(request.totalAmount),
      operator: request.applicant.displayName
    })

    return updated
  }

  /**
   * 审批通过采购申请
   * @param id 采购申请 ID
   * @returns 更新后的申请
   */
  async decide(id: string, user: AuthUser, action: 'approve' | 'reject', comment?: string) {
    if (!canReview(user)) throw new ForbiddenException('当前账号没有审批权限')
    const target = await this.prisma.purchaseRequest.findUnique({ where: { id } })
    if (!target) {
      throw new NotFoundException('采购申请不存在')
    }
    assertDepartmentAccess(user, target.department, '采购申请')
    if (target.status !== 'submitted') {
      throw new ConflictException('该申请已不在待办中，请刷新')
    }
    if (target.applicantId === user.id) throw new ForbiddenException('申请人不能审批自己的申请')

    const opinion = comment?.trim() || (action === 'approve' ? '审批通过' : '')
    const status = action === 'approve' ? 'approved' : 'rejected'
    if (!opinion) {
      throw new BadRequestException('驳回时必须填写处理意见')
    }

    const updated = await this.prisma.$transaction(async (transaction) => {
      const result = await transaction.purchaseRequest.updateMany({
        where: { id, status: 'submitted', updatedAt: target.updatedAt },
        data: { status }
      })
      if (result.count !== 1) {
        throw new ConflictException('申请状态已变化，请刷新后重试')
      }
      await transaction.approvalRecord.create({
        data: {
          requestId: id,
          approverId: user.id,
          step: 1,
          action,
          comment: opinion
        }
      })
      return transaction.purchaseRequest.findUniqueOrThrow({ where: { id } })
    })

    void this.notification.sendApprovalEvent({
      event: status,
      requestNo: target.requestNo,
      title: target.title,
      amount: String(target.totalAmount),
      operator: user.displayName,
      comment: opinion
    })

    return updated
  }

  /**
   * 修改尚未审批完成的申请
   * 草稿保存后仍为草稿，待审批申请保存后保持待审批，不改变审批流程状态。
   * @param id 采购申请 ID
   * @param dto 修改后的申请内容
   * @param user 当前登录用户
   * @returns 更新后的申请
   */
  async update(id: string, dto: CreatePurchaseRequestDto, user: AuthUser) {
    const existing = await this.prisma.purchaseRequest.findUnique({ where: { id } })
    if (!existing) {
      throw new NotFoundException('采购申请不存在')
    }
    assertDepartmentAccess(user, existing.department, '采购申请')
    if (existing.applicantId !== user.id) {
      throw new ForbiddenException('只能修改本人的申请')
    }
    if (existing.status !== 'draft' && existing.status !== 'submitted') {
      throw new ConflictException('只有草稿或待审批的申请可以直接修改，已审批的申请不能修改')
    }
    const title = dto.title.trim()
    if (!title) {
      throw new BadRequestException('申请标题不能为空')
    }
    const { items, totalAmount } = this.buildItems(dto)

    return this.prisma.$transaction(async (transaction) => {
      // 带上原更新时间做乐观锁，防止修改与审批并发时覆盖审批结果。
      const result = await transaction.purchaseRequest.updateMany({
        where: {
          id,
          status: existing.status,
          applicantId: user.id,
          updatedAt: existing.updatedAt
        },
        data: {
          title,
          department: resolveWriteDepartment(user, dto.department, existing.department),
          reason: dto.reason?.trim() || null,
          totalAmount
        }
      })
      if (result.count !== 1) {
        throw new ConflictException('申请状态已变化，请刷新后重试')
      }
      await transaction.purchaseRequestItem.deleteMany({ where: { requestId: id } })
      await transaction.purchaseRequestItem.createMany({
        data: items.map((item) => ({ ...item, requestId: id }))
      })
      return transaction.purchaseRequest.findUniqueOrThrow({
        where: { id },
        include: { items: { include: { material: true } } }
      })
    })
  }

  /** 更新被驳回的申请并重新提交，保留此前的审批记录 */
  async resubmit(id: string, dto: CreatePurchaseRequestDto, user: AuthUser) {
    const existing = await this.prisma.purchaseRequest.findUnique({ where: { id } })
    if (!existing) {
      throw new NotFoundException('采购申请不存在')
    }
    assertDepartmentAccess(user, existing.department, '采购申请')
    if (existing.status !== 'rejected') {
      throw new BadRequestException('只有已驳回的申请可以修改并重新提交')
    }
    if (existing.applicantId !== user.id) throw new BadRequestException('只能修改本人被驳回的申请')

    const { items, totalAmount } = this.buildItems(dto)

    const updated = await this.prisma.$transaction(async (transaction) => {
      const result = await transaction.purchaseRequest.updateMany({
        where: { id, status: 'rejected' },
        data: {
          title: dto.title,
          department: resolveWriteDepartment(user, dto.department, existing.department),
          reason: dto.reason,
          status: 'submitted',
          submittedAt: new Date(),
          totalAmount
        }
      })
      if (result.count !== 1) {
        throw new BadRequestException('申请状态已变化，请刷新后重试')
      }
      await transaction.purchaseRequestItem.deleteMany({ where: { requestId: id } })
      await transaction.purchaseRequestItem.createMany({
        data: items.map((item) => ({ ...item, requestId: id }))
      })
      return transaction.purchaseRequest.findUniqueOrThrow({
        where: { id },
        include: { items: { include: { material: true } } }
      })
    })
    void this.notification.sendApprovalEvent({
      event: 'submitted', requestNo: updated.requestNo, title: updated.title,
      amount: String(updated.totalAmount), operator: user.displayName
    })
    return updated
  }

  /**
   * 删除尚未进入审批结果或下游流程的申请
   * @param id 采购申请 ID
   * @param user 当前登录用户
   * @returns 删除结果
   */
  async remove(id: string, user: AuthUser): Promise<{ success: boolean }> {
    const existing = await this.prisma.purchaseRequest.findUnique({
      where: { id },
      include: { _count: { select: { rfqs: true, purchaseOrders: true } } }
    })
    if (!existing) throw new NotFoundException('采购申请不存在')
    assertDepartmentAccess(user, existing.department, '采购申请')
    if (existing.applicantId !== user.id && user.role !== 'admin') {
      throw new ForbiddenException('只能删除本人的采购申请')
    }
    if (existing.status !== 'draft' && existing.status !== 'rejected') {
      throw new ConflictException('只有草稿或被驳回的申请可以删除')
    }
    if (existing._count.rfqs || existing._count.purchaseOrders) {
      throw new ConflictException('该申请已关联询价或订单，不能删除')
    }
    await this.prisma.purchaseRequest.delete({ where: { id } })
    return { success: true }
  }

  /**
   * 生成申请明细及总金额，创建、修改与重新提交共用同一金额算法
   * @param dto 申请入参
   * @returns 明细列表与总金额
   */
  private buildItems(dto: CreatePurchaseRequestDto) {
    const items = dto.items.map((item) => ({
      materialId: item.materialId,
      quantity: item.quantity,
      unitPrice: item.unitPrice ?? 0,
      amount: Number((item.quantity * (item.unitPrice ?? 0)).toFixed(2)),
      remark: item.remark
    }))
    return { items, totalAmount: items.reduce((sum, item) => sum + item.amount, 0) }
  }
}
