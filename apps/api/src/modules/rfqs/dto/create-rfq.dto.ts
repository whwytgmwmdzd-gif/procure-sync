import { IsDateString, IsNotEmpty, IsOptional, IsString, IsUUID } from 'class-validator'

/** 创建询价单参数 */
export class CreateRfqDto {
  /** 只能从通过审批的原单带出物料明细 */
  @IsUUID('4', { message: '请选择已审批的采购申请' })
  requestId!: string

  /** 询价标题 */
  @IsString()
  @IsNotEmpty({ message: '询价标题不能为空' })
  title!: string

  /** 报价截止时间 */
  @IsOptional()
  @IsDateString()
  deadline?: string
}

/** 修改草稿询价单参数 */
export class UpdateRfqDto {
  /** 询价标题 */
  @IsString()
  @IsNotEmpty({ message: '询价标题不能为空' })
  title!: string

  /** 报价截止时间，留空表示清除截止日期 */
  @IsOptional()
  @IsDateString()
  deadline?: string | null
}
