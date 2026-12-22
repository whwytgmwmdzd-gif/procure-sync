import { IsArray, IsNotEmpty, IsOptional, IsString, Matches, MaxLength } from 'class-validator'

/** 创建角色参数 */
export class CreateRoleDto {
  /** 角色编码，仅允许小写字母、数字、下划线和连字符 */
  @IsString()
  @IsNotEmpty({ message: '角色编码不能为空' })
  @Matches(/^[a-z][a-z0-9_-]{1,31}$/, { message: '角色编码需以小写字母开头，长度 2 到 32 位' })
  code!: string

  /** 角色名称 */
  @IsString()
  @IsNotEmpty({ message: '角色名称不能为空' })
  @MaxLength(40, { message: '角色名称不能超过 40 个字符' })
  name!: string

  /** 角色说明 */
  @IsOptional()
  @IsString()
  @MaxLength(200, { message: '角色说明不能超过 200 个字符' })
  description?: string

  /** 初始按钮权限，可留空后再配置 */
  @IsOptional()
  @IsArray()
  @IsString({ each: true, message: '权限编码必须是文本' })
  permissions?: string[]
}

/** 修改角色名称与说明 */
export class UpdateRoleDto {
  /** 角色名称 */
  @IsString()
  @IsNotEmpty({ message: '角色名称不能为空' })
  @MaxLength(40, { message: '角色名称不能超过 40 个字符' })
  name!: string

  /** 角色说明 */
  @IsOptional()
  @IsString()
  @MaxLength(200, { message: '角色说明不能超过 200 个字符' })
  description?: string
}

/** 更新角色按钮权限 */
export class UpdateRolePermissionsDto {
  /** 该角色需要拥有的完整权限编码列表 */
  @IsArray()
  @IsString({ each: true, message: '权限编码必须是文本' })
  permissions!: string[]
}
