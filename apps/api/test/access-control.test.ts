import 'reflect-metadata'

import assert from 'node:assert/strict'
import { ForbiddenException } from '@nestjs/common'
import { Prisma } from '@prisma/client'

import type { AuthUser } from '../src/common/auth/auth-user'
import {
  ALL_DEPARTMENTS_PERMISSION,
  DEFAULT_DEPARTMENT,
  assertDepartmentAccess,
  canAccessAllDepartments,
  departmentWhere,
  effectiveDepartment,
  resolveWriteDepartment
} from '../src/common/auth/department-scope'
import { ApprovalsService } from '../src/modules/approvals/approvals.service'
import type { NotificationService } from '../src/modules/notification/notification.service'
import { OrdersService } from '../src/modules/orders/orders.service'
import { PurchaseRequestsService } from '../src/modules/purchase-requests/purchase-requests.service'
import { SuppliersService } from '../src/modules/suppliers/suppliers.service'
import type { PrismaService } from '../src/prisma/prisma.service'

/** 采购部普通账号，只能访问本部门数据。 */
const localUser: AuthUser = {
  id: 'user-local',
  displayName: '采购员工',
  role: 'user',
  department: '采购部',
  permissions: [
    'suppliers:view',
    'suppliers:create',
    'purchase-requests:view',
    'purchase-requests:create',
    'orders:view'
  ]
}

/** 部门负责人，拥有审批按钮权限但没有跨部门数据授权。 */
const departmentHead: AuthUser = {
  id: 'user-head',
  displayName: '采购负责人',
  role: 'department-head',
  department: '采购部',
  permissions: ['approvals:view', 'approvals:approve', 'approvals:reject']
}

/** 获得显式跨部门授权的审批角色，可读取其他部门单据。 */
const crossDepartmentApprover: AuthUser = {
  id: 'user-approver',
  displayName: '采购审批员',
  role: 'approver',
  department: '采购部',
  permissions: ['approvals:view', 'approvals:approve', ALL_DEPARTMENTS_PERMISSION]
}

/** 管理员默认拥有全量数据范围。 */
const adminUser: AuthUser = {
  id: 'user-admin',
  displayName: '系统管理员',
  role: 'admin',
  department: '采购部',
  permissions: []
}

/** 测试用条件匹配器，支持本测试涉及的部门、状态、关键字与 AND/OR。 */
function matchesWhere(row: Record<string, unknown>, where?: Record<string, unknown>): boolean {
  if (!where) return true
  if (Array.isArray(where.AND)) {
    return (where.AND as Array<Record<string, unknown>>).every((item) =>
      matchesWhere(row, item)
    )
  }
  if (Array.isArray(where.OR)) {
    return (where.OR as Array<Record<string, unknown>>).some((item) =>
      matchesWhere(row, item)
    )
  }
  if (typeof where.department === 'string' && row.department !== where.department) {
    return false
  }
  if (typeof where.status === 'string' && row.status !== where.status) {
    return false
  }
  if (typeof where.code === 'object' && where.code) {
    const contains = (where.code as { contains?: string }).contains
    if (contains && !String(row.code ?? '').includes(contains)) return false
  }
  if (typeof where.name === 'object' && where.name) {
    const contains = (where.name as { contains?: string }).contains
    if (contains && !String(row.name ?? '').includes(contains)) return false
  }
  return true
}

/** 断言同步操作被明确拒绝为跨部门 403。 */
function expectForbidden(action: () => unknown, pattern: RegExp): void {
  assert.throws(
    action,
    (error: unknown) => error instanceof ForbiddenException && pattern.test(error.message)
  )
}

/** 断言异步操作被明确拒绝为跨部门 403。 */
async function expectForbiddenAsync(
  action: () => Promise<unknown>,
  pattern: RegExp
): Promise<void> {
  await assert.rejects(
    action,
    (error: unknown) => error instanceof ForbiddenException && pattern.test(error.message)
  )
}

/** 构造供应商假数据库，只实现当前用例会触达的方法。 */
function supplierPrisma(rows: Array<Record<string, unknown>>): PrismaService {
  return {
    supplier: {
      findMany: async ({ where }: { where?: Record<string, unknown> } = {}) =>
        rows.filter((row) => matchesWhere(row, where)),
      count: async ({ where }: { where?: Record<string, unknown> } = {}) =>
        rows.filter((row) => matchesWhere(row, where)).length,
      findUnique: async ({ where }: { where: { id: string } }) =>
        rows.find((row) => row.id === where.id) ?? null,
      create: async ({ data }: { data: Record<string, unknown> }) => ({ id: 'new', ...data })
    }
  } as unknown as PrismaService
}

/** 构造采购申请假数据库，供列表与单条归属校验。 */
function purchaseRequestPrisma(rows: Array<Record<string, unknown>>): PrismaService {
  return {
    user: {
      findUnique: async ({ where }: { where: { id: string } }) =>
        where.id === localUser.id ? { id: localUser.id, department: '采购部' } : null
    },
    purchaseRequest: {
      findMany: async ({ where }: { where?: Record<string, unknown> } = {}) =>
        rows.filter((row) => matchesWhere(row, where)),
      count: async ({ where }: { where?: Record<string, unknown> } = {}) =>
        rows.filter((row) => matchesWhere(row, where)).length,
      findUnique: async ({ where }: { where: { id?: string; requestNo?: string } }) =>
        rows.find(
          (row) =>
            (where.id && row.id === where.id) ||
            (where.requestNo && row.requestNo === where.requestNo)
        ) ?? null
    },
    $transaction: async <T>(callback: (tx: unknown) => Promise<T>) =>
      callback({
        purchaseRequest: {
          updateMany: async () => ({ count: 0 }),
          findUniqueOrThrow: async () => ({})
        },
        approvalRecord: { create: async () => ({}) }
      })
  } as unknown as PrismaService
}

/** 构造审批与订单共用假数据库，覆盖待办列表、审批记录和订单读取。 */
function workflowPrisma(
  requests: Array<Record<string, unknown>>,
  orders: Array<Record<string, unknown>>
): PrismaService {
  return {
    purchaseRequest: {
      findMany: async ({ where }: { where?: Record<string, unknown> } = {}) =>
        requests.filter((row) => matchesWhere(row, where)),
      count: async ({ where }: { where?: Record<string, unknown> } = {}) =>
        requests.filter((row) => matchesWhere(row, where)).length
    },
    purchaseOrder: {
      findMany: async ({ where }: { where?: Record<string, unknown> } = {}) =>
        orders
          .filter((row) => matchesWhere(row, where))
          .map((row) => ({ ...row, invoices: [] })),
      count: async ({ where }: { where?: Record<string, unknown> } = {}) =>
        orders.filter((row) => matchesWhere(row, where)).length,
      findUnique: async ({ where }: { where: { id: string } }) =>
        orders.find((row) => row.id === where.id) ?? null
    },
    $transaction: async <T>(callback: (tx: unknown) => Promise<T>) =>
      callback({
        purchaseOrder: {
          updateMany: async () => ({ count: 0 }),
          findUnique: async () => null
        },
        stockMovement: { create: async () => ({}) },
        purchaseRequest: { update: async () => ({}) }
      })
  } as unknown as PrismaService
}

async function run(): Promise<void> {
  // 部门范围函数先验证默认部门、跨部门权限与写入归属。
  assert.equal(effectiveDepartment({ ...localUser, department: ' ' }), DEFAULT_DEPARTMENT)
  assert.deepEqual(departmentWhere(localUser), { department: '采购部' })
  assert.deepEqual(departmentWhere(departmentHead), { department: '采购部' })
  assert.deepEqual(departmentWhere(adminUser), {})
  assert.deepEqual(departmentWhere(crossDepartmentApprover), {})
  assert.equal(canAccessAllDepartments(adminUser), true)
  assert.equal(canAccessAllDepartments(departmentHead), false)
  assert.doesNotThrow(() => assertDepartmentAccess(localUser, '采购部', '采购申请'))
  expectForbidden(
    () => assertDepartmentAccess(localUser, '财务部', '采购申请'),
    /无权访问其他部门的采购申请/
  )
  assert.equal(resolveWriteDepartment(localUser), '采购部')
  assert.equal(resolveWriteDepartment(adminUser, '财务部'), '财务部')
  assert.equal(resolveWriteDepartment(adminUser, undefined, '原部门'), '原部门')
  expectForbidden(
    () => resolveWriteDepartment(localUser, '财务部'),
    /只能写入本部门数据/
  )

  // 供应商：本部门列表、详情可用；跨部门详情、创建被拒；管理员与跨部门角色可读。
  const suppliers = [
    { id: 'supplier-a', code: 'SUP-A', name: '采购供应商', department: '采购部' },
    { id: 'supplier-b', code: 'SUP-B', name: '财务供应商', department: '财务部' }
  ]
  const supplierService = new SuppliersService(supplierPrisma(suppliers))
  const supplierList = await supplierService.findAll(undefined, localUser)
  assert.deepEqual(supplierList.items.map((item) => item.id), ['supplier-a'])
  assert.equal((await supplierService.findOne('supplier-b', adminUser)).id, 'supplier-b')
  assert.equal(
    (
      await supplierService.findOne('supplier-b', crossDepartmentApprover)
    ).id,
    'supplier-b'
  )
  await expectForbiddenAsync(
    () => supplierService.findOne('supplier-b', localUser),
    /无权访问其他部门的供应商/
  )
  await expectForbiddenAsync(
    () => supplierService.findOne('supplier-b', departmentHead),
    /无权访问其他部门的供应商/
  )
  await expectForbiddenAsync(
    () =>
      supplierService.create(
        { code: 'SUP-X', name: '越权供应商', department: '财务部' },
        localUser
      ),
    /只能写入本部门数据/
  )

  // 采购申请：列表按部门过滤；跨部门详情、按单号读取和写入均拒绝。
  const requestRows = [
    {
      id: 'request-a',
      requestNo: 'PR-A',
      title: '采购申请 A',
      department: '采购部',
      applicantId: 'user-local',
      applicant: { displayName: '采购员工' },
      status: 'submitted',
      updatedAt: new Date('2026-12-23T00:00:00Z'),
      items: [],
      approvals: []
    },
    {
      id: 'request-b',
      requestNo: 'PR-B',
      title: '采购申请 B',
      department: '财务部',
      applicantId: 'user-finance',
      applicant: { displayName: '财务员工' },
      status: 'submitted',
      updatedAt: new Date('2026-12-23T00:00:00Z'),
      items: [],
      approvals: []
    }
  ]
  const notification = {
    sendApprovalEvent: async () => undefined
  } as unknown as NotificationService
  const requestService = new PurchaseRequestsService(
    purchaseRequestPrisma(requestRows),
    notification
  )
  const requestList = await requestService.findAll(localUser)
  assert.deepEqual(requestList.items.map((item) => item.id), ['request-a'])
  assert.equal((await requestService.findOne('request-b', adminUser)).id, 'request-b')
  await expectForbiddenAsync(
    () => requestService.findOne('request-b', localUser),
    /无权访问其他部门的采购申请/
  )
  await expectForbiddenAsync(
    () => requestService.findByNo('PR-B', localUser),
    /无权访问其他部门的采购申请/
  )
  await expectForbiddenAsync(
    () => requestService.decide('request-b', departmentHead, 'approve'),
    /无权访问其他部门的采购申请/
  )
  await expectForbiddenAsync(
    () =>
      requestService.create(
        {
          title: '越权采购申请',
          department: '财务部',
          items: [{ materialId: 'material-a', quantity: 1 }]
        },
        localUser
      ),
    /只能写入本部门数据/
  )

  // 审批待办只返回本部门；获得 data:all-departments 的审批员可跨部门查看。
  const approvalsService = new ApprovalsService(
    workflowPrisma(
      requestRows.map((row) => ({ ...row, applicantId: `${row.applicantId}-other` })),
      []
    )
  )
  const localPending = await approvalsService.findPending(localUser)
  assert.deepEqual(localPending.items.map((item) => item.id), ['request-a'])
  const allPending = await approvalsService.findPending(crossDepartmentApprover)
  assert.deepEqual(
    allPending.items.map((item) => item.id).sort(),
    ['request-a', 'request-b']
  )

  // 订单：列表、详情按部门隔离；跨部门入库在进入事务前被拒绝。
  const orders = [
    {
      id: 'order-a',
      orderNo: 'PO-A',
      department: '采购部',
      status: 'confirmed',
      totalAmount: new Prisma.Decimal('100')
    },
    {
      id: 'order-b',
      orderNo: 'PO-B',
      department: '财务部',
      status: 'confirmed',
      totalAmount: new Prisma.Decimal('200')
    }
  ]
  const orderService = new OrdersService(workflowPrisma([], orders))
  const orderList = await orderService.findAll(undefined, undefined, localUser)
  assert.deepEqual(orderList.items.map((item) => item.id), ['order-a'])
  assert.equal((await orderService.findOne('order-b', adminUser)).id, 'order-b')
  await expectForbiddenAsync(
    () => orderService.findOne('order-b', localUser),
    /无权访问其他部门的采购订单/
  )
  await expectForbiddenAsync(
    () => orderService.receive('order-b', localUser),
    /无权访问其他部门的采购订单/
  )
  await expectForbiddenAsync(
    () => orderService.confirm('order-b', localUser),
    /无权访问其他部门的采购订单/
  )

  console.log('API access control tests passed: 1 suite')
}

run().catch((error) => {
  console.error(error)
  process.exitCode = 1
})
