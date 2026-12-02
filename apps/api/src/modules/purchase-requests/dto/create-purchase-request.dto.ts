import { Type } from 'class-transformer'
import {
  ArrayMinSize,
  IsArray,
  IsNotEmpty,
  IsNumber,
  IsOptional,
  IsString,
  Min,
  ValidateNested
} from 'class-validator'

/** 采购申请明细入参 */
export class CreatePurchaseRequestItemDto {
  /** 物料 ID */
  @IsString()
  @IsNotEmpty({ message: '物料不能为空' })
  materialId!: string

  /** 申请数量 */
  @IsNumber()
  @Min(0.0001, { message: '申请数量必须大于 0' })
  quantity!: number

  /** 预计单价 */
  @IsOptional()
  @IsNumber()
  @Min(0)
  unitPrice?: number

  /** 备注 */
  @IsOptional()
  @IsString()
  remark?: string
}

/** 创建采购申请参数 */
export class CreatePurchaseRequestDto {
  /** 申请标题 */
  @IsString()
  @IsNotEmpty({ message: '申请标题不能为空' })
  title!: string

  /** 申请部门 */
  @IsOptional()
  @IsString()
  department?: string

  /** 申请事由 */
  @IsOptional()
  @IsString()
  reason?: string

  /** 申请明细 */
  @IsArray()
  @ArrayMinSize(1, { message: '至少添加一条申请明细' })
  @ValidateNested({ each: true })
  @Type(() => CreatePurchaseRequestItemDto)
  items!: CreatePurchaseRequestItemDto[]
}
