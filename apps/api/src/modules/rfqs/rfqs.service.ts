import { BadRequestException, ConflictException, Injectable, NotFoundException } from '@nestjs/common'
import { Prisma } from '@prisma/client'

import type { AuthUser } from '../../common/auth/auth-user'
import { assertDepartmentAccess, departmentWhere } from '../../common/auth/department-scope'
import { createDocumentNo } from '../../common/utils/document-number'
import { PrismaService } from '../../prisma/prisma.service'
import type { CreateRfqDto, UpdateRfqDto } from './dto/create-rfq.dto'

/** 询价单服务：从采购申请生成询价并维护状态 */
@Injectable()
export class RfqsService {
  /** 注入数据库客户端 */
  constructor(private readonly prisma: PrismaService) {}

  /**
   * 查询询价单列表
   * @returns 分页结果
   */
  async findAll(user: AuthUser) {
    const where = departmentWhere(user)
    const [items, total] = await Promise.all([
      this.prisma.rfq.findMany({
        where,
        include: {
          request: true,
          quotations: { include: { supplier: true } }
        },
        orderBy: { createdAt: 'desc' },
        take: 100
      }),
      this.prisma.rfq.count({ where })
    ])
    return { items, total, page: 1, pageSize: 100 }
  }

  /**
   * 查询询价单详情
   * @param id 询价单 ID
   * @returns 询价详情
   */
  async findOne(id: string, user: AuthUser) {
    const rfq = await this.prisma.rfq.findUnique({
      where: { id },
      include: { request: true, quotations: { include: { supplier: true } } }
    })
    if (!rfq) {
      throw new NotFoundException('询价单不存在')
    }
    assertDepartmentAccess(user, rfq.department, '询价单')
    return rfq
  }

  /**
   * 创建询价单
   * @param dto 创建参数
   * @returns 新建询价单
   */
  async create(dto: CreateRfqDto, user: AuthUser) {
    let items: Prisma.InputJsonValue = []
    let department = ''
    if (dto.requestId) {
      const request = await this.prisma.purchaseRequest.findUnique({
        where: { id: dto.requestId },
        include: { items: { include: { material: true } } }
      })
      if (!request) {
        throw new BadRequestException('关联的采购申请不存在')
      }
      assertDepartmentAccess(user, request.department, '采购申请')
      department = request.department
      if (request.status !== 'approved') {
        throw new BadRequestException('只有审批通过的采购申请可以发起询价')
      }
      items = request.items.map((item) => ({
        materialId: item.materialId,
        materialName: item.material.name,
        quantity: Number(item.quantity),
        unitPrice: Number(item.unitPrice),
        amount: Number(item.amount)
      }))
    }
    if (!department) throw new BadRequestException('询价单必须关联采购申请')

    return this.prisma.rfq.create({
      data: {
        rfqNo: createDocumentNo('RFQ'),
        requestId: dto.requestId,
        title: dto.title,
        department,
        deadline: dto.deadline ? new Date(dto.deadline) : undefined,
        items,
        status: 'draft'
      },
      include: { request: true }
    })
  }

  /**
   * 修改尚未发送的草稿询价
   * @param id 询价单 ID
   * @param dto 标题与截止日期
   * @returns 更新后的询价单
   */
  async update(id: string, dto: UpdateRfqDto, user: AuthUser) {
    const title = dto.title.trim()
    if (!title) throw new BadRequestException('询价标题不能为空')
    const existing = await this.prisma.rfq.findUnique({
      where: { id },
      select: { status: true, department: true }
    })
    if (!existing) throw new NotFoundException('询价单不存在')
    assertDepartmentAccess(user, existing.department, '询价单')
    if (existing.status !== 'draft') throw new ConflictException('只有草稿询价单可以修改')
    const result = await this.prisma.rfq.updateMany({
      where: { id, status: 'draft', department: existing.department },
      data: {
        title,
        deadline: dto.deadline ? new Date(dto.deadline) : null
      }
    })
    if (!result.count) throw new ConflictException('询价单状态已变化，请刷新后重试')
    return this.findOne(id, user)
  }

  /**
   * 删除尚未产生报价或订单的草稿询价
   * @param id 询价单 ID
   * @returns 删除结果
   */
  async remove(id: string, user: AuthUser): Promise<{ success: boolean }> {
    const existing = await this.prisma.rfq.findUnique({
      where: { id },
      include: {
        _count: { select: { quotations: true, purchaseOrders: true } }
      }
    })
    if (!existing) throw new NotFoundException('询价单不存在')
    assertDepartmentAccess(user, existing.department, '询价单')
    if (existing.status !== 'draft') throw new ConflictException('只有草稿询价单可以删除')
    if (existing._count.quotations || existing._count.purchaseOrders) {
      throw new ConflictException('该询价单已产生报价或订单，不能删除')
    }
    await this.prisma.rfq.delete({ where: { id } })
    return { success: true }
  }

  /**
   * 发送询价单
   * @param id 询价单 ID
   * @returns 更新后的询价单
   */
  send(id: string, user: AuthUser) {
    return this.updateStatus(id, 'draft', 'sent', user)
  }

  /**
   * 关闭询价单
   * @param id 询价单 ID
   * @returns 更新后的询价单
   */
  close(id: string, user: AuthUser) {
    return this.updateStatus(id, ['sent', 'quoting'], 'closed', user)
  }

  /** 校验询价状态，避免重复发送或关闭已结束的询价 */
  private async updateStatus(
    id: string,
    allowed: string | string[],
    status: string,
    user: AuthUser
  ) {
    const existing = await this.prisma.rfq.findUnique({
      where: { id },
      select: { department: true }
    })
    if (!existing) throw new BadRequestException('询价单不存在或状态已变化，请刷新后重试')
    assertDepartmentAccess(user, existing.department, '询价单')
    const result = await this.prisma.rfq.updateMany({
      where: {
        id,
        status: Array.isArray(allowed) ? { in: allowed } : allowed,
        department: existing.department
      },
      data: { status }
    })
    if (!result.count) throw new BadRequestException('询价单不存在或状态已变化，请刷新后重试')
    return this.findOne(id, user)
  }
}
