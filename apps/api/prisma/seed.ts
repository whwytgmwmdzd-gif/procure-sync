import { PrismaClient } from '@prisma/client'
import bcrypt from 'bcryptjs'

import {
  DEFAULT_APPROVER_PERMISSIONS,
  DEFAULT_USER_PERMISSIONS
} from '../src/common/auth/permissions'

/** Prisma 客户端实例，用于写入初始化数据 */
const prisma = new PrismaClient()

/** 初始管理员账号，可通过环境变量覆盖 */
const adminUsername = process.env.ADMIN_USERNAME || 'admin'
/** 初始管理员密码，仅在首次创建用户时写入 */
const adminPassword = process.env.ADMIN_PASSWORD || 'Admin@123456'
/** 初始管理员显示名称 */
const adminDisplayName = process.env.ADMIN_DISPLAY_NAME || '系统管理员'
/** 新建管理员默认归属部门；不配置时归入采购主数据部门 */
const adminDepartment = process.env.ADMIN_DEPARTMENT?.trim() || '采购部'
/** 默认审批员账号可选，不配置时由管理员审批他人申请 */
const approverUsername = process.env.APPROVER_USERNAME?.trim()
/** 首次创建审批员账号的密码 */
const approverPassword = process.env.APPROVER_PASSWORD
/** 审批员显示名称 */
const approverDisplayName = process.env.APPROVER_DISPLAY_NAME || '采购审批员'

/**
 * 初始化角色与管理员账号
 * 说明：使用 upsert 保证可重复执行，已存在的管理员不会被重置密码
 */
async function main(): Promise<void> {
  if (approverUsername === adminUsername) throw new Error('审批员必须使用与管理员不同的账号')
  if (approverUsername && !approverPassword) throw new Error('配置审批员时必须同时配置 APPROVER_PASSWORD')
  const adminRole = await prisma.role.upsert({
    where: { code: 'admin' },
    update: { name: '系统管理员', description: '拥有系统全部管理权限' },
    create: { code: 'admin', name: '系统管理员', description: '拥有系统全部管理权限' }
  })
  const userRole = await prisma.role.upsert({
    where: { code: 'user' },
    update: {},
    create: { code: 'user', name: '普通员工', description: '提交本人采购申请并查看业务进度' }
  })
  // 仅在尚无权限映射时填充默认值，避免覆盖管理员在角色页面主动取消的权限。
  if (!(await prisma.rolePermission.count({ where: { roleId: userRole.id } }))) {
    await prisma.rolePermission.createMany({
      data: DEFAULT_USER_PERMISSIONS.map((permission) => ({
        roleId: userRole.id,
        permission
      }))
    })
  }

  const existingUser = await prisma.user.findUnique({ where: { username: adminUsername } })

  if (existingUser) {
    await prisma.user.update({
      where: { id: existingUser.id },
      data: {
        displayName: adminDisplayName,
        department: existingUser.department?.trim() || adminDepartment,
        roleId: adminRole.id,
        status: 'enabled'
      }
    })
    console.log(`管理员账号已存在，保留原密码：${adminUsername}`)
  } else {
    const passwordHash = await bcrypt.hash(adminPassword, 10)
    await prisma.user.create({
      data: {
        username: adminUsername,
        passwordHash,
        displayName: adminDisplayName,
        department: adminDepartment,
        roleId: adminRole.id,
        status: 'enabled'
      }
    })
    console.log(`初始管理员已创建：${adminUsername}`)
  }

  if (approverUsername) {
    if (!approverPassword) throw new Error('配置审批员账号时必须同时配置 APPROVER_PASSWORD')
    const approverRole = await prisma.role.upsert({
      where: { code: 'approver' },
      update: { name: '采购主管', description: '负责采购审批与全流程业务管理，不含系统配置' },
      create: { code: 'approver', name: '采购主管', description: '负责采购审批与全流程业务管理，不含系统配置' }
    })
    if (!(await prisma.rolePermission.count({ where: { roleId: approverRole.id } }))) {
      await prisma.rolePermission.createMany({
        data: DEFAULT_APPROVER_PERMISSIONS.map((permission) => ({
          roleId: approverRole.id,
          permission
        }))
      })
    }
    const existingApprover = await prisma.user.findUnique({ where: { username: approverUsername } })
    if (existingApprover) {
      await prisma.user.update({
        where: { id: existingApprover.id },
        data: {
          displayName: approverDisplayName,
          department: existingApprover.department?.trim() || adminDepartment,
          roleId: approverRole.id,
          status: 'enabled'
        }
      })
      console.log(`审批员账号已存在，保留原密码：${approverUsername}`)
    } else {
      await prisma.user.create({ data: {
        username: approverUsername,
        passwordHash: await bcrypt.hash(approverPassword, 10),
        displayName: approverDisplayName,
        department: adminDepartment,
        roleId: approverRole.id,
        status: 'enabled'
      } })
      console.log(`审批员账号已创建：${approverUsername}`)
    }
  }

  await prisma.supplier.upsert({
    where: { code: 'SUP-001' },
    update: {},
    create: {
      code: 'SUP-001',
      name: '华北机电设备有限公司',
      department: '采购部',
      contactName: '张经理',
      contactPhone: '13800000001',
      address: '河北省石家庄市'
    }
  })
  await prisma.supplier.upsert({
    where: { code: 'SUP-002' },
    update: {},
    create: {
      code: 'SUP-002',
      name: '中原物资供应中心',
      department: '采购部',
      contactName: '李经理',
      contactPhone: '13800000002',
      address: '河南省郑州市'
    }
  })

  await prisma.material.upsert({
    where: { code: 'MAT-001' },
    update: {},
    create: {
      code: 'MAT-001',
      name: '抗磨液压油',
      spec: '46# 200L',
      unit: '桶',
      category: '油品',
      safetyStock: 10
    }
  })
  await prisma.material.upsert({
    where: { code: 'MAT-002' },
    update: {},
    create: {
      code: 'MAT-002',
      name: '深沟球轴承',
      spec: '6208-2RS',
      unit: '套',
      category: '机械配件',
      safetyStock: 20
    }
  })
  await prisma.material.upsert({
    where: { code: 'MAT-003' },
    update: {},
    create: {
      code: 'MAT-003',
      name: '矿用电缆',
      spec: 'MY 3×35+1×16',
      unit: '米',
      category: '电气材料',
      safetyStock: 100
    }
  })
  console.log('示例供应商与物料已就绪')
}

main()
  .catch((error: unknown) => {
    console.error('初始化数据失败', error)
    process.exitCode = 1
  })
  .finally(async () => {
    await prisma.$disconnect()
  })
