import { IsIn, IsNotEmpty, IsOptional, IsString, MinLength } from 'class-validator'

/** 创建用户参数 */
export class CreateUserDto {
  /** 登录账号 */
  @IsString()
  @IsNotEmpty({ message: '账号不能为空' })
  username!: string

  /** 登录密码 */
  @IsString()
  @MinLength(6, { message: '密码至少 6 位' })
  password!: string

  /** 显示名称 */
  @IsString()
  @IsNotEmpty({ message: '显示名称不能为空' })
  displayName!: string

  /** 角色 ID */
  @IsString()
  @IsNotEmpty({ message: '角色不能为空' })
  roleId!: string

  /** 账号状态 */
  @IsOptional()
  @IsIn(['enabled', 'disabled'])
  status?: 'enabled' | 'disabled'
}
