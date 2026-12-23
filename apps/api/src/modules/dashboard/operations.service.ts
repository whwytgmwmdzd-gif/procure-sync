import { ForbiddenException, Injectable } from '@nestjs/common'
import { Prisma } from '@prisma/client'
import type { OperationsDto, StockBalanceDto } from '@procure-sync/shared'

import { canPermission, type AuthUser } from '../../common/auth/auth-user'
import { departmentWhere } from '../../common/auth/department-scope'
import { PrismaService } from '../../prisma/prisma.service'

/** 经营聚合在数据库完成，避免加载全部历史单据。 */
@Injectable()
export class OperationsService {
  /** 所有图表复用连接池及同一读取快照。 */
  constructor(private readonly prisma: PrismaService) {}

  /** 首页经营概览对所有拥有工作台查看权限的登录用户只读开放。 */
  private authorize(user: AuthUser): void {
    if (!canPermission(user, 'dashboard:view')) {
      throw new ForbiddenException('当前账号没有经营数据查看权限')
    }
  }

  /** 左连接使尚无流水的启用物料也参与安全库存检查。 */
  private stocks(tx: Prisma.TransactionClient, department?: string) {
    // 本部门库存结存仅汇总本部门流水；跨部门账号不附加条件，看到全公司结存。
    const movementDepartment = department
      ? Prisma.sql`AND s.department = ${department}`
      : Prisma.empty
    return tx.$queryRaw<Array<StockBalanceDto & { total: number; lowCount: number }>>(Prisma.sql`
      WITH balances AS (
        SELECT m.id, m.code, m.name, COALESCE(m.category, '未分类') AS category, m.unit,
          COALESCE(SUM(CASE WHEN s.type = 'OUT' THEN -s.quantity ELSE s.quantity END), 0)::float8 AS quantity,
          m.safety_stock::float8 AS "safetyStock",
          (m.safety_stock IS NOT NULL AND COALESCE(SUM(CASE WHEN s.type = 'OUT' THEN -s.quantity ELSE s.quantity END), 0) < m.safety_stock) AS "lowStock"
        FROM materials m LEFT JOIN stock_movements s
          ON s.material_id = m.id ${movementDepartment}
        WHERE m.status = 'enabled' GROUP BY m.id
      ) SELECT *, COUNT(*) OVER()::int AS total,
        COUNT(*) FILTER (WHERE "lowStock") OVER()::int AS "lowCount"
      FROM balances ORDER BY "lowStock" DESC, code ASC LIMIT 60
    `)
  }

  /** 金额使用 Decimal 聚合，日期以北京时间自然日补零。 */
  async overview(user: AuthUser, days: number): Promise<OperationsDto> {
    this.authorize(user)
    const scope = departmentWhere(user)
    const department = scope.department
    const orderDepartment = department
      ? Prisma.sql`AND o.department = ${department}`
      : Prisma.empty
    const pendingDepartment = department
      ? Prisma.sql`AND o.department = ${department}`
      : Prisma.empty
    const now = new Date()
    const today = new Date(now.getTime() + 8 * 3600000).toISOString().slice(0, 10)
    const start = new Date(`${today}T00:00:00+08:00`)
    start.setUTCDate(start.getUTCDate() - days + 1)
    const end = new Date(`${today}T00:00:00+08:00`)
    end.setUTCDate(end.getUTCDate() + 1)

    return this.prisma.$transaction(async (tx) => {
      const [orders, payments, invoices, pendingRequests, awaitingReceipt, overdueOrders, statuses, stock, suppliers, trend, activity] = await Promise.all([
        tx.purchaseOrder.aggregate({ where: scope, _sum: { totalAmount: true } }),
        tx.payment.aggregate({ where: { AND: [{ status: 'paid' }, scope] }, _sum: { amount: true } }),
        tx.purchaseInvoice.aggregate({ where: scope, _sum: { amount: true } }),
        tx.purchaseRequest.count({ where: { AND: [{ status: 'submitted' }, scope] } }),
        tx.purchaseOrder.count({ where: { AND: [{ status: 'confirmed' }, scope] } }),
        tx.purchaseOrder.count({
          where: { AND: [{ status: 'confirmed', expectedDate: { lt: now } }, scope] }
        }),
        tx.purchaseOrder.groupBy({
          by: ['status'],
          where: scope,
          _count: { _all: true },
          orderBy: { status: 'asc' }
        }),
        this.stocks(tx, department),
        tx.$queryRaw<OperationsDto['suppliers']>(Prisma.sql`
          SELECT s.id, s.name, SUM(o.total_amount)::float8 AS amount, COUNT(*)::int AS orders
          FROM purchase_orders o JOIN suppliers s ON s.id = o.supplier_id
          ${orderDepartment}
          GROUP BY s.id ORDER BY amount DESC, s.id LIMIT 5
        `),
        tx.$queryRaw<OperationsDto['trend']>(Prisma.sql`
          WITH dates AS (SELECT generate_series(${start}::timestamp, ${end}::timestamp - interval '1 day', interval '1 day') AS day),
          orders AS (SELECT (created_at + interval '8 hours')::date AS day, SUM(total_amount) AS amount
            FROM purchase_orders o WHERE o.created_at >= ${start} AND o.created_at < ${end}
            ${pendingDepartment} GROUP BY 1),
          payments AS (SELECT (created_at + interval '8 hours')::date AS day, SUM(amount) AS amount
            FROM payments p WHERE p.status = 'paid' AND p.created_at >= ${start} AND p.created_at < ${end}
            ${department ? Prisma.sql`AND p.department = ${department}` : Prisma.empty} GROUP BY 1)
          SELECT to_char(d.day + interval '8 hours', 'YYYY-MM-DD') AS date,
            COALESCE(o.amount, 0)::float8 AS "orderAmount", COALESCE(p.amount, 0)::float8 AS "paidAmount"
          FROM dates d LEFT JOIN orders o ON o.day = (d.day + interval '8 hours')::date
            LEFT JOIN payments p ON p.day = (d.day + interval '8 hours')::date ORDER BY d.day
        `),
        tx.approvalRecord.findMany({
          where: department ? { request: { department } } : undefined,
          take: 10, orderBy: [{ createdAt: 'desc' }, { id: 'desc' }],
          select: { id: true, action: true, createdAt: true, approver: { select: { displayName: true } }, request: { select: { requestNo: true, title: true } } } })
      ])
      return {
        generatedAt: now.toISOString(), days,
        metrics: {
          orderAmount: Number(orders._sum.totalAmount ?? 0), paidAmount: Number(payments._sum.amount ?? 0),
          outstandingAmount: new Prisma.Decimal(invoices._sum.amount ?? 0).minus(payments._sum.amount ?? 0).toNumber(),
          pendingRequests, awaitingReceipt, overdueOrders, lowStockCount: stock[0]?.lowCount ?? 0, materialCount: stock[0]?.total ?? 0
        },
        trend, suppliers, stock: stock.map(({ total, lowCount, ...balance }) => balance),
        orderStatuses: statuses.map((row) => ({ status: row.status, count: row._count._all })),
        activity: activity.map((row) => ({ id: row.id, requestNo: row.request.requestNo, title: row.request.title, actor: row.approver.displayName, action: row.action, createdAt: row.createdAt.toISOString() }))
      }
    }, { isolationLevel: Prisma.TransactionIsolationLevel.RepeatableRead, timeout: 15000 })
  }

  /** 与页面保持同一统计口径，并防止名称被电子表格解释为公式。 */
  async exportCsv(user: AuthUser, days: number): Promise<string> {
    const data = await this.overview(user, days)
    const rows: Array<Array<string | number>> = [
      ['采购经营快照', data.generatedAt], ['指标', '金额或数量'],
      ['累计订单金额', data.metrics.orderAmount], ['累计已付款', data.metrics.paidAmount],
      ['已开票未付金额', data.metrics.outstandingAmount], ['待审批申请', data.metrics.pendingRequests],
      ['待入库订单', data.metrics.awaitingReceipt], ['逾期到货订单', data.metrics.overdueOrders],
      ['低库存物料', data.metrics.lowStockCount], [], ['日期（北京时间）', '订单金额', '登记付款金额'],
      ...data.trend.map((row) => [row.date, row.orderAmount, row.paidAmount]), [],
      ['物料编码（最多60项，预警优先）', '名称', '单位', '结存', '安全库存', '状态'],
      ...data.stock.map((row) => [row.code, row.name, row.unit, row.quantity, row.safetyStock ?? '未设置', row.lowStock ? '库存偏低' : '正常'])
    ]
    const quote = String.fromCharCode(34)
    return String.fromCharCode(65279) + rows.map((row) => row.map((value) => {
      const text = typeof value === 'string' && /^[\s]*[=+@-]/.test(value) ? `'${value}` : String(value)
      return quote + text.split(quote).join(quote + quote) + quote
    }).join(',')).join(String.fromCharCode(13, 10))
  }
}
