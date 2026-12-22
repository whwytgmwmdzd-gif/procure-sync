import { Type } from 'class-transformer'
import { ArrayMaxSize, ArrayMinSize, IsArray, ValidateNested } from 'class-validator'

import { CreateSupplierDto } from './create-supplier.dto'

/** 批量创建供应商参数；确认后由服务端在同一事务内一次写入。 */
export class CreateSuppliersBatchDto {
  /** 本次待创建的供应商，最多 20 家，任一条失败都会整批回滚。 */
  @IsArray()
  @ArrayMinSize(1, { message: '至少提交一家供应商' })
  @ArrayMaxSize(20, { message: '一次最多创建 20 家供应商' })
  @ValidateNested({ each: true })
  @Type(() => CreateSupplierDto)
  suppliers!: CreateSupplierDto[]
}
