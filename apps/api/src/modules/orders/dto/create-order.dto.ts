import { Type } from 'class-transformer'
import {
  ArrayMaxSize,
  ArrayMinSize,
  IsArray,
  IsNotEmpty,
  IsNumber,
  IsOptional,
  IsString,
  Min,
  ValidateNested
} from 'class-validator'

/** 直接创建采购单时的一条明细。 */
export class CreateOrderItemDto {
  /** 物料 ID */
  @IsString()
  @IsNotEmpty({ message: '物料不能为空' })
  materialId!: string

  /** 物料名称快照，便于展示 */
  @IsOptional()
  @IsString()
  materialName?: string

  /** 物料编码快照 */
  @IsOptional()
  @IsString()
  materialCode?: string

  /** 计量单位 */
  @IsOptional()
  @IsString()
  unit?: string

  /** 采购数量 */
  @IsNumber()
  @Min(0.0001)
  quantity!: number

  /** 采购单价 */
  @IsNumber()
  @Min(0)
  unitPrice!: number

  /** 明细备注 */
  @IsOptional()
  @IsString()
  remark?: string
}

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

  /** 订单归属部门；有采购申请时继承申请部门，否则按当前账号或跨部门授权确定 */
  @IsOptional()
  @IsString()
  department?: string

  /** 预计到货日期，ISO 字符串 */
  @IsOptional()
  @IsString()
  expectedDate?: string

  /** 整单金额，报价单仅记录总价且缺少可靠分项单价时沿用 */
  @IsOptional()
  @IsNumber()
  @Min(0)
  totalAmount?: number

  /** 采购明细，至少一条 */
  @IsArray()
  @ArrayMinSize(1, { message: '采购单至少需要一条明细' })
  @ArrayMaxSize(50, { message: '采购单最多包含 50 条明细' })
  @ValidateNested({ each: true })
  @Type(() => CreateOrderItemDto)
  items!: CreateOrderItemDto[]
}
