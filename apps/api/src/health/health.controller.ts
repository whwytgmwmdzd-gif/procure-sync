import { Controller, Get } from '@nestjs/common'
import { Public } from '../common/auth/auth-user'

import { HealthService, type HealthStatus } from './health.service'

/** 健康检查接口 */
@Controller('health')
@Public()
export class HealthController {
  constructor(private readonly healthService: HealthService) {}

  /**
   * 查询服务与数据库状态
   * @returns 服务状态与数据库连通状态
   */
  @Get()
  check(): Promise<HealthStatus> {
    return this.healthService.check()
  }
}
