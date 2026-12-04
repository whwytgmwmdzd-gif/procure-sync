import { IsIn, IsNotEmpty, IsNumber, IsOptional, IsString, Min } from 'class-validator'

/** 付款录入参数 */
export class CreatePaymentDto {
  /** 关联发票 ID */
  @IsString()
  @IsNotEmpty({ message: '发票不能为空' })
  invoiceId!: string

  /** 付款金额 */
  @IsNumber({ maxDecimalPlaces: 2 })
  @Min(0.01, { message: '付款金额必须大于 0' })
  amount!: number

  /** 付款方式 */
  @IsOptional()
  @IsIn(['bank', 'cash', 'other'])
  method?: 'bank' | 'cash' | 'other'

  /** 付款备注 */
  @IsOptional()
  @IsString()
  remark?: string
}
