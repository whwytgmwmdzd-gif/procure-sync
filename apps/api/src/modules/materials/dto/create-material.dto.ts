import { IsIn, IsNotEmpty, IsNumber, IsOptional, IsString, Min } from 'class-validator'

/** 创建物料参数 */
export class CreateMaterialDto {
  /** 物料编码 */
  @IsString()
  @IsNotEmpty({ message: '物料编码不能为空' })
  code!: string

  /** 物料名称 */
  @IsString()
  @IsNotEmpty({ message: '物料名称不能为空' })
  name!: string

  /** 规格型号 */
  @IsOptional()
  @IsString()
  spec?: string

  /** 计量单位 */
  @IsString()
  @IsNotEmpty({ message: '计量单位不能为空' })
  unit!: string

  /** 物料分类 */
  @IsOptional()
  @IsString()
  category?: string

  /** 安全库存 */
  @IsOptional()
  @IsNumber()
  @Min(0)
  safetyStock?: number

  /** 状态 */
  @IsOptional()
  @IsIn(['enabled', 'disabled'])
  status?: 'enabled' | 'disabled'
}
