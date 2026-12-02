import { IsInt, IsNotEmpty, IsOptional, IsString, Min } from 'class-validator'

/** 创建审批记录参数 */
export class CreateApprovalDto {
  /** 采购申请 ID */
  @IsString()
  @IsNotEmpty({ message: '采购申请不能为空' })
  requestId!: string

  /** 审批人 ID */
  @IsString()
  @IsNotEmpty({ message: '审批人不能为空' })
  approverId!: string

  /** 审批步骤 */
  @IsInt()
  @Min(1)
  step!: number

  /** 审批动作：approve / reject */
  @IsString()
  @IsNotEmpty({ message: '审批动作不能为空' })
  action!: string

  /** 审批意见 */
  @IsOptional()
  @IsString()
  comment?: string
}
