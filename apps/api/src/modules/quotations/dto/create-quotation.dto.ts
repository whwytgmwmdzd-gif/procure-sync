import { IsDateString, IsNotEmpty, IsNumber, IsOptional, IsString, Min } from 'class-validator'

/** 创建供应商报价参数 */
export class CreateQuotationDto {
  /** 询价单 ID */
  @IsString()
  @IsNotEmpty({ message: '询价单不能为空' })
  rfqId!: string

  /** 供应商 ID */
  @IsString()
  @IsNotEmpty({ message: '供应商不能为空' })
  supplierId!: string

  /** 报价总金额 */
  @IsNumber({ maxDecimalPlaces: 2 })
  @Min(0.01)
  totalAmount!: number

  /** 报价有效期 */
  @IsOptional()
  @IsDateString()
  validUntil?: string

  /** 报价备注 */
  @IsOptional()
  @IsString()
  remark?: string
}

/** 修改未处理报价的可调整字段 */
export class UpdateQuotationDto {
  /** 报价总金额 */
  @IsNumber({ maxDecimalPlaces: 2 })
  @Min(0.01)
  totalAmount!: number

  /** 报价有效期，留空表示清除 */
  @IsOptional()
  @IsDateString()
  validUntil?: string | null

  /** 报价备注 */
  @IsOptional()
  @IsString()
  remark?: string
}
