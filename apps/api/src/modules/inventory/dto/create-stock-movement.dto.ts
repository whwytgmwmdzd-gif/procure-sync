import { IsIn, IsNotEmpty, IsNumber, IsOptional, IsString, IsUUID, MaxLength } from 'class-validator'

/** 创建库存流水参数 */
export class CreateStockMovementDto {
  /** 物料 ID */
  @IsUUID()
  @IsNotEmpty({ message: '物料不能为空' })
  materialId!: string

  /** 流水类型：IN 入库 / OUT 出库 / ADJUST 调整 */
  @IsIn(['IN', 'OUT', 'ADJUST'])
  type!: 'IN' | 'OUT' | 'ADJUST'

  /** 变动数量 */
  @IsNumber({ maxDecimalPlaces: 4 })
  quantity!: number

  /** 关联单号 */
  @IsOptional()
  @IsString()
  referenceNo?: string

  /** 流水归属部门；普通账号只能省略或填写本部门，跨部门授权账号可指定 */
  @IsOptional()
  @IsString()
  department?: string

  /** 备注 */
  @IsOptional()
  @IsString()
  @MaxLength(500)
  remark?: string
}
