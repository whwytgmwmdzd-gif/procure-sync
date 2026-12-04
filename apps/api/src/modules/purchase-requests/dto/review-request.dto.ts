import { IsOptional, IsString, MaxLength } from 'class-validator'

/** 单级审批决定的补充说明 */
export class ReviewRequestDto {
  /** 通过时选填，退回时由审批服务校验非空 */
  @IsOptional()
  @IsString()
  @MaxLength(500, { message: '审批意见不能超过 500 字' })
  comment?: string
}
