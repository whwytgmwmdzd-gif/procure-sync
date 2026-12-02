import { Injectable, OnModuleDestroy } from '@nestjs/common'
import { PrismaClient } from '@prisma/client'

/** Prisma 数据库客户端封装 */
@Injectable()
export class PrismaService extends PrismaClient implements OnModuleDestroy {
  /** 应用关闭时断开数据库连接 */
  async onModuleDestroy(): Promise<void> {
    await this.$disconnect()
  }
}
