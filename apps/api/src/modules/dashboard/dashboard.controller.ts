import { Controller, Get, Header, Query, Res } from '@nestjs/common'
import type { Response } from 'express'
import { CurrentUser, type AuthUser } from '../../common/auth/auth-user'
import { RequirePermission } from '../../common/auth/permission.guard'

import { DashboardService } from './dashboard.service'
import { OperationsService } from './operations.service'
import { OperationsQueryDto } from './dto/operations-query.dto'

/** 工作台统计接口 */
@Controller('dashboard')
export class DashboardController {
  /** 注入统计服务 */
  constructor(private readonly dashboardService: DashboardService, private readonly operationsService: OperationsService) {}

  /** 全量经营指标与受限日期窗口。 */
  @Get('operations')
  @RequirePermission('dashboard:view')
  @Header('Cache-Control', 'no-store')
  operations(@CurrentUser() user: AuthUser, @Query() query: OperationsQueryDto) {
    return this.operationsService.overview(user, query.days)
  }

  /** 导出经会话鉴权，通过 Blob 下载而非公开链接。 */
  @Get('operations/export')
  @RequirePermission('approvals:view')
  async exportOperations(@CurrentUser() user: AuthUser, @Query() query: OperationsQueryDto, @Res() response: Response) {
    const csv = await this.operationsService.exportCsv(user, query.days)
    response.setHeader('Content-Type', 'text/csv; charset=utf-8')
    response.setHeader('Content-Disposition', 'attachment; filename=procurement-overview.csv')
    response.setHeader('Cache-Control', 'no-store')
    response.send(csv)
  }

  /**
   * 查询工作台汇总数据
   * @returns 统计指标与趋势
   */
  @Get('summary')
  @RequirePermission('dashboard:view')
  summary(@CurrentUser() user: AuthUser) {
    return this.dashboardService.summary(user)
  }
}
