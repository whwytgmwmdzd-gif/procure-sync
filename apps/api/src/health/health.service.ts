import { Injectable } from '@nestjs/common'

import { PrismaService } from '../prisma/prisma.service'

/** 健康检查返回结构 */
export interface HealthStatus {
  /** 服务状态：ok 正常，degraded 降级 */
  status: 'ok' | 'degraded'
  /** 数据库状态：up 可用，down 不可用 */
  database: 'up' | 'down'
  /** 检查时间 */
  timestamp: string
}

/** 健康检查服务 */
@Injectable()
export class HealthService {
  constructor(private readonly prisma: PrismaService) {}

  /**
   * 执行数据库连通性检查
   * @returns 服务与数据库状态
   */
  async check(): Promise<HealthStatus> {
    try {
      await this.prisma.$queryRaw`SELECT 1`
      return { status: 'ok', database: 'up', timestamp: new Date().toISOString() }
    } catch {
      return { status: 'degraded', database: 'down', timestamp: new Date().toISOString() }
    }
  }
}
