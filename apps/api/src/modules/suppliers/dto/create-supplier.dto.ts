import { Transform } from 'class-transformer'
import { IsEmail, IsIn, IsNotEmpty, IsOptional, IsString } from 'class-validator'

/** 创建供应商参数 */
export class CreateSupplierDto {
  /** 供应商编码 */
  @IsString()
  @IsNotEmpty({ message: '供应商编码不能为空' })
  code!: string

  /** 供应商名称 */
  @IsString()
  @IsNotEmpty({ message: '供应商名称不能为空' })
  name!: string

  /** 供应商归属部门；普通账号只能省略或填写本部门，跨部门授权账号可指定 */
  @IsOptional()
  @IsString()
  department?: string

  /** 联系人 */
  @IsOptional()
  @IsString()
  contactName?: string

  /** 联系电话 */
  @IsOptional()
  @IsString()
  contactPhone?: string

  /** 邮箱 */
  @Transform(({ value }) => (typeof value === 'string' ? value.trim() : value))
  @IsOptional()
  @IsEmail({}, { message: '邮箱格式不正确' })
  email?: string

  /** 地址 */
  @IsOptional()
  @IsString()
  address?: string

  /** 状态 */
  @IsOptional()
  @IsIn(['enabled', 'disabled'])
  status?: 'enabled' | 'disabled'
}
