import { Injectable } from '@nestjs/common'
import {
  type AuthUser,
  canPermission,
  canReview,
  canViewAllPurchaseRequests
} from '../../common/auth/auth-user'

import { PrismaService } from '../../prisma/prisma.service'

/** 工作台汇总数据 */
export interface DashboardSummary {
  /** 采购流程各阶段数据量 */
  counts: {
    /** 采购申请数 */
    requests: number
    /** 询价单数 */
    rfqs: number
    /** 供应商报价数 */
    quotations: number
    /** 采购订单数 */
    orders: number
    /** 库存流水数 */
    movements: number
    /** 采购发票数 */
    invoices: number
    /** 付款记录数 */
    payments: number
  }
  /** 待审批申请数 */
  pendingCount: number
  /** 采购订单总金额 */
  orderAmount: number
  /** 已登记付款金额 */
  paidAmount: number
  /** 采购申请状态分布 */
  statusDistribution: Array<{ status: string; count: number }>
  /** 近 7 天采购申请趋势 */
  trend: Array<{ date: string; count: number; amount: number }>
  /** 最近提交的采购申请 */
  latestRequests: Array<{
    id: string
    requestNo: string
    title: string
    status: string
    totalAmount: number
    createdAt: string
  }>
}

/** 工作台统计服务：一次请求聚合首页所需的全部指标 */
@Injectable()
export class DashboardService {
  /** 注入数据库客户端 */
  constructor(private readonly prisma: PrismaService) {}

  /**
   * 聚合工作台统计数据
   * @returns 汇总指标、状态分布、趋势与最近申请
   */
  async summary(user: AuthUser): Promise<DashboardSummary> {
    const where = canViewAllPurchaseRequests(user)
      ? {}
      : canPermission(user, 'rfqs:create')
        ? {
            OR: [
              { applicantId: user.id },
              { status: { in: ['approved', 'ordered', 'received'] } }
            ]
          }
        : { applicantId: user.id }
    const requestRows = await this.prisma.purchaseRequest.findMany({
      where,
      select: { status: true, totalAmount: true, createdAt: true }
    })
    const pendingCount = canReview(user)
      ? await this.prisma.purchaseRequest.count({ where: { status: 'submitted', applicantId: { not: user.id } } })
      : 0
    const [requests, rfqs, quotations, orders, movements, invoices, payments] = await Promise.all([
      Promise.resolve(requestRows),
      this.prisma.rfq.count(),
      this.prisma.quotation.count(),
      this.prisma.purchaseOrder.findMany({ select: { totalAmount: true } }),
      this.prisma.stockMovement.count(),
      this.prisma.purchaseInvoice.count(),
      this.prisma.payment.findMany({ select: { amount: true } })
    ])

    const statusMap = new Map<string, number>()
    for (const request of requests) {
      statusMap.set(request.status, (statusMap.get(request.status) ?? 0) + 1)
    }
    const statusDistribution = [...statusMap.entries()]
      .map(([status, count]) => ({ status, count }))
      .sort((a, b) => b.count - a.count)

    const trend = this.buildTrend(requests.map((request) => ({
      date: this.formatDay(request.createdAt),
      amount: Number(request.totalAmount)
    })))

    const latest = await this.prisma.purchaseRequest.findMany({
      where,
      orderBy: { createdAt: 'desc' },
      take: 5,
      select: { id: true, requestNo: true, title: true, status: true, totalAmount: true, createdAt: true }
    })

    return {
      counts: {
        requests: requests.length,
        rfqs,
        quotations,
        orders: orders.length,
        movements,
        invoices,
        payments: payments.length
      },
      pendingCount,
      orderAmount: orders.reduce((sum, order) => sum + Number(order.totalAmount), 0),
      paidAmount: payments.reduce((sum, payment) => sum + Number(payment.amount), 0),
      statusDistribution,
      trend,
      latestRequests: latest.map((request) => ({
        id: request.id,
        requestNo: request.requestNo,
        title: request.title,
        status: request.status,
        totalAmount: Number(request.totalAmount),
        createdAt: request.createdAt.toISOString()
      }))
    }
  }

  /**
   * 生成近 7 天的申请趋势，缺失日期补零
   * @param records 申请日期与金额
   * @returns 按日期升序排列的趋势数据
   */
  private buildTrend(records: Array<{ date: string; amount: number }>) {
    const days: string[] = []
    const today = new Date()
    today.setHours(0, 0, 0, 0)
    for (let offset = 6; offset >= 0; offset -= 1) {
      const day = new Date(today)
      day.setDate(day.getDate() - offset)
      days.push(this.formatDay(day))
    }

    return days.map((date) => {
      const matched = records.filter((record) => record.date === date)
      return {
        date,
        count: matched.length,
        amount: matched.reduce((sum, record) => sum + record.amount, 0)
      }
    })
  }

  /**
   * 按本地时区格式化日期为 YYYY-MM-DD
   * @param date 日期对象
   * @returns 日期字符串
   */
  private formatDay(date: Date): string {
    const pad = (value: number): string => String(value).padStart(2, '0')
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
  }
}
