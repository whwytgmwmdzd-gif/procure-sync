import { Type } from 'class-transformer'
import { ArrayMaxSize, ArrayMinSize, IsArray, ValidateNested } from 'class-validator'

import { CreateMaterialDto } from './create-material.dto'

/** 批量创建物料参数；确认后由服务端在同一事务内一次写入。 */
export class CreateMaterialsBatchDto {
  /** 本次待创建的物料，最多 20 条，任一条失败都会整批回滚。 */
  @IsArray()
  @ArrayMinSize(1, { message: '至少提交一条物料' })
  @ArrayMaxSize(20, { message: '一次最多创建 20 条物料' })
  @ValidateNested({ each: true })
  @Type(() => CreateMaterialDto)
  materials!: CreateMaterialDto[]
}
