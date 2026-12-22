import { IsIn, IsNotEmpty, IsOptional, IsString, MaxLength, MinLength } from 'class-validator'

/** 修改用户参数，密码留空时保持原密码不变 */
export class UpdateUserDto {
  /** 显示名称 */
  @IsOptional()
  @IsString()
  @IsNotEmpty({ message: '显示名称不能为空' })
  displayName?: string

  /** 所属部门，传空字符串可清空 */
  @IsOptional()
  @IsString()
  @MaxLength(128, { message: '部门名称不能超过 128 个字符' })
  department?: string

  /** 角色 ID */
  @IsOptional()
  @IsString()
  @IsNotEmpty({ message: '角色不能为空' })
  roleId?: string

  /** 账号状态 */
  @IsOptional()
  @IsIn(['enabled', 'disabled'])
  status?: 'enabled' | 'disabled'

  /** 新登录密码，留空时不修改 */
  @IsOptional()
  @IsString()
  @MinLength(6, { message: '密码至少 6 位' })
  password?: string
}
