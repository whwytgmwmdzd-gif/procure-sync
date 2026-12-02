import { BadRequestException, Injectable, NotFoundException } from '@nestjs/common'

import { createDocumentNo } from '../../common/utils/document-number'
import { PrismaService } from '../../prisma/prisma.service'
import type { CreatePurchaseRequestDto } from './dto/create-purchase-request.dto'

/** 采购申请服务：负责物料申请与状态流转 */
@Injectable()
export class PurchaseRequestsService {
  /** 注入数据库客户端 */
  constructor(private readonly prisma: PrismaService) {}

  /**
   * 查询采购申请列表
   * @returns 分页结果
   */
  async findAll() {
    const [items, total] = await Promise.all([
      this.prisma.purchaseRequest.findMany({
        include: { items: { include: { material: true } } },
        orderBy: { createdAt: 'desc' },
        take: 100
      }),
      this.prisma.purchaseRequest.count()
    ])

    return { items, total, page: 1, pageSize: 100 }
  }

  /**
   * 查询采购申请详情
   * @param id 采购申请 ID
   * @returns 申请详情
   */
  async findOne(id: string) {
    const request = await this.prisma.purchaseRequest.findUnique({
      where: { id },
      include: { items: { include: { material: true } } }
    })
    if (!request) {
      throw new NotFoundException('采购申请不存在')
    }
    return request
  }

  /**
   * 创建采购申请
   * @param dto 创建参数
   * @returns 新建采购申请
   */
  async create(dto: CreatePurchaseRequestDto) {
    const applicant = await this.prisma.user.findFirst({ where: { username: 'admin' } })
    if (!applicant) {
      throw new BadRequestException('系统缺少默认申请人，请先执行数据库种子')
    }

    const items = dto.items.map((item) => ({
      materialId: item.materialId,
      quantity: item.quantity,
      unitPrice: item.unitPrice ?? 0,
      amount: Number((item.quantity * (item.unitPrice ?? 0)).toFixed(2)),
      remark: item.remark
    }))
    const totalAmount = items.reduce((sum, item) => sum + item.amount, 0)

    return this.prisma.purchaseRequest.create({
      data: {
        requestNo: createDocumentNo('PR'),
        title: dto.title,
        applicantId: applicant.id,
        department: dto.department,
        reason: dto.reason,
        status: 'draft',
        totalAmount,
        items: { create: items }
      },
      include: { items: { include: { material: true } } }
    })
  }

  /**
   * 提交采购申请
   * @param id 采购申请 ID
   * @returns 更新后的申请
   */
  submit(id: string) {
    return this.prisma.purchaseRequest.update({
      where: { id },
      data: { status: 'submitted', submittedAt: new Date() }
    })
  }

  /**
   * 审批通过采购申请
   * @param id 采购申请 ID
   * @returns 更新后的申请
   */
  async approve(id: string) {
    const approver = await this.prisma.user.findFirst({ where: { username: 'admin' } })
    if (!approver) {
      throw new BadRequestException('系统缺少默认审批人，请先执行数据库种子')
    }

    const [request] = await this.prisma.$transaction([
      this.prisma.purchaseRequest.update({ where: { id }, data: { status: 'approved' } }),
      this.prisma.approvalRecord.create({
        data: {
          requestId: id,
          approverId: approver.id,
          step: 1,
          action: 'approve',
          comment: '审批通过'
        }
      })
    ])
    return request
  }

  /**
   * 驳回采购申请
   * @param id 采购申请 ID
   * @returns 更新后的申请
   */
  reject(id: string) {
    return this.prisma.purchaseRequest.update({ where: { id }, data: { status: 'rejected' } })
  }
}
