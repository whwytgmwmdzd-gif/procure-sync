import { Type } from 'class-transformer'
import { IsIn } from 'class-validator'

/** 限制趋势窗口，避免客户端发起无限区间聚合。 */
export class OperationsQueryDto {
  /** 包含今天在内的北京时间自然日数量 */
  @Type(() => Number)
  @IsIn([7, 30, 90], { message: '统计周期仅支持 7、30 或 90 天' })
  days = 7
}
