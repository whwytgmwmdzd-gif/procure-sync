import { IsNotEmpty, IsOptional, IsString } from 'class-validator'

/** 创建采购订单参数 */
export class CreateOrderDto {
  /** 供应商 ID */
  @IsString()
  @IsNotEmpty({ message: '供应商不能为空' })
  supplierId!: string

  /** 关联采购申请 ID */
  @IsOptional()
  @IsString()
  requestId?: string

  /** 预计到货日期，ISO 字符串 */
  @IsOptional()
  @IsString()
  expectedDate?: string
}
