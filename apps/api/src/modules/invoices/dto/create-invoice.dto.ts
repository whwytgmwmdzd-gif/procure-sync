import { IsNotEmpty, IsNumber, IsOptional, IsString, Min } from 'class-validator'

/** 登记采购发票参数 */
export class CreateInvoiceDto {
  /** 关联采购订单 ID */
  @IsString()
  @IsNotEmpty({ message: '采购订单不能为空' })
  orderId!: string

  /** 发票号码，留空自动生成 */
  @IsOptional()
  @IsString()
  invoiceNo?: string

  /** 发票金额 */
  @IsNumber({ maxDecimalPlaces: 2 })
  @Min(0.01, { message: '发票金额必须大于 0' })
  amount!: number

  /** 税额 */
  @IsOptional()
  @IsNumber({ maxDecimalPlaces: 2 })
  @Min(0)
  taxAmount?: number

  /** 备注 */
  @IsOptional()
  @IsString()
  remark?: string
}
