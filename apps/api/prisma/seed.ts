import { PrismaClient } from '@prisma/client'
import bcrypt from 'bcryptjs'

/** Prisma 客户端实例，用于写入初始化数据 */
const prisma = new PrismaClient()

/** 初始管理员账号，可通过环境变量覆盖 */
const adminUsername = process.env.ADMIN_USERNAME || 'admin'
/** 初始管理员密码，仅在首次创建用户时写入 */
const adminPassword = process.env.ADMIN_PASSWORD || 'Admin@123456'
/** 初始管理员显示名称 */
const adminDisplayName = process.env.ADMIN_DISPLAY_NAME || '系统管理员'

/**
 * 初始化角色与管理员账号
 * 说明：使用 upsert 保证可重复执行，已存在的管理员不会被重置密码
 */
async function main(): Promise<void> {
  const adminRole = await prisma.role.upsert({
    where: { code: 'admin' },
    update: { name: '系统管理员', description: '拥有系统全部管理权限' },
    create: { code: 'admin', name: '系统管理员', description: '拥有系统全部管理权限' }
  })

  const existingUser = await prisma.user.findUnique({ where: { username: adminUsername } })

  if (existingUser) {
    await prisma.user.update({
      where: { id: existingUser.id },
      data: { displayName: adminDisplayName, roleId: adminRole.id, status: 'enabled' }
    })
    console.log(`管理员账号已存在，保留原密码：${adminUsername}`)
    return
  }

  const passwordHash = await bcrypt.hash(adminPassword, 10)
  await prisma.user.create({
    data: {
      username: adminUsername,
      passwordHash,
      displayName: adminDisplayName,
      roleId: adminRole.id,
      status: 'enabled'
    }
  })
  console.log(`初始管理员已创建：${adminUsername}`)
}

main()
  .catch((error: unknown) => {
    console.error('初始化数据失败', error)
    process.exitCode = 1
  })
  .finally(async () => {
    await prisma.$disconnect()
  })
