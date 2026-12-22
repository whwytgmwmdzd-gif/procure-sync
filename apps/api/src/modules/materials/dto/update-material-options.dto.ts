import { Transform } from 'class-transformer'
import { ArrayMaxSize, IsArray, IsNotEmpty, IsString, MaxLength } from 'class-validator'

/** 清理数组中的首尾空格，非字符串值保持原样交由校验器报错 */
const trimOptions = ({ value }: { value: unknown }) =>
  Array.isArray(value) ? value.map((item) => (typeof item === 'string' ? item.trim() : item)) : value

/**
 * 更新物料表单下拉预设
 * 每个字段都提交完整列表，服务端按顺序整体覆盖
 */
export class UpdateMaterialOptionsDto {
  /** 规格型号常用预设 */
  @Transform(trimOptions)
  @IsArray()
  @ArrayMaxSize(100, { message: '规格型号预设不能超过 100 项' })
  @IsString({ each: true, message: '规格型号预设必须是文本' })
  @IsNotEmpty({ each: true, message: '规格型号预设不能为空白' })
  @MaxLength(60, { each: true, message: '规格型号预设不能超过 60 个字符' })
  spec!: string[]

  /** 计量单位常用预设 */
  @Transform(trimOptions)
  @IsArray()
  @ArrayMaxSize(100, { message: '单位预设不能超过 100 项' })
  @IsString({ each: true, message: '单位预设必须是文本' })
  @IsNotEmpty({ each: true, message: '单位预设不能为空白' })
  @MaxLength(30, { each: true, message: '单位预设不能超过 30 个字符' })
  unit!: string[]

  /** 物料分类常用预设 */
  @Transform(trimOptions)
  @IsArray()
  @ArrayMaxSize(100, { message: '分类预设不能超过 100 项' })
  @IsString({ each: true, message: '分类预设必须是文本' })
  @IsNotEmpty({ each: true, message: '分类预设不能为空白' })
  @MaxLength(40, { each: true, message: '分类预设不能超过 40 个字符' })
  category!: string[]
}
