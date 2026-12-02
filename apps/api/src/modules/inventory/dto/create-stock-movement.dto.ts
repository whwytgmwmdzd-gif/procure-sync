import { IsIn, IsNotEmpty, IsNumber, IsOptional, IsString } from 'class-validator'

/** 创建库存流水参数 */
export class CreateStockMovementDto {
  /** 物料 ID */
  @IsString()
  @IsNotEmpty({ message: '物料不能为空' })
  materialId!: string

  /** 流水类型：IN 入库 / OUT 出库 / ADJUST 调整 */
  @IsIn(['IN', 'OUT', 'ADJUST'])
  type!: 'IN' | 'OUT' | 'ADJUST'

  /** 变动数量 */
  @IsNumber()
  quantity!: number

  /** 关联单号 */
  @IsOptional()
  @IsString()
  referenceNo?: string

  /** 操作人 ID */
  @IsOptional()
  @IsString()
  operatorId?: string

  /** 备注 */
  @IsOptional()
  @IsString()
  remark?: string
}
