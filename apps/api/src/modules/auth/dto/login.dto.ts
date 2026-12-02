import { IsNotEmpty, IsString } from 'class-validator'

/** 登录请求参数 */
export class LoginDto {
  /** 登录账号 */
  @IsString()
  @IsNotEmpty({ message: '账号不能为空' })
  username!: string

  /** 登录密码 */
  @IsString()
  @IsNotEmpty({ message: '密码不能为空' })
  password!: string
}
