import { Global, Module } from '@nestjs/common'

import { PrismaService } from './prisma.service'

/** 全局数据库模块，业务模块无需重复导入 */
@Global()
@Module({
  providers: [PrismaService],
  exports: [PrismaService]
})
export class PrismaModule {}
