import { IsDateString, IsNotEmpty, IsOptional, IsString } from 'class-validator'

/** 创建询价单参数 */
export class CreateRfqDto {
  /** 关联采购申请 ID，提供后自动带出物料明细 */
  @IsOptional()
  @IsString()
  requestId?: string

  /** 询价标题 */
  @IsString()
  @IsNotEmpty({ message: '询价标题不能为空' })
  title!: string

  /** 报价截止时间 */
  @IsOptional()
  @IsDateString()
  deadline?: string
}
