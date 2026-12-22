import * as XLSX from 'xlsx'

import type { MaterialRecord } from '@/api/procurement'

/** 单次导入允许的最大明细行数，避免误传大文件导致页面与接口阻塞 */
const MAX_IMPORT_ROWS = 500

/** 允许导入的文件大小上限（10 MB） */
const MAX_IMPORT_FILE_SIZE = 10 * 1024 * 1024

/** 导入明细 */
export interface PurchaseRequestImportItem {
  /** 匹配到的物料 ID */
  materialId: string
  /** 申请数量 */
  quantity: number
  /** 预估单价 */
  unitPrice: number
  /** 明细备注 */
  remark?: string
}

/** 导入解析结果 */
export interface PurchaseRequestImportResult {
  /** 可写入申请表单的明细 */
  items: PurchaseRequestImportItem[]
  /** 行级校验错误 */
  errors: string[]
}

/**
 * 下载采购申请明细导入模板
 * @param materials 当前可选物料，用于生成参考工作表
 */
export function downloadPurchaseRequestTemplate(materials: MaterialRecord[]): void {
  const workbook = XLSX.utils.book_new()

  const detailSheet = XLSX.utils.aoa_to_sheet([
    ['物料编码', '物料名称（参考）', '数量', '预估单价（选填）', '备注']
  ])
  detailSheet['!cols'] = [{ wch: 18 }, { wch: 26 }, { wch: 12 }, { wch: 14 }, { wch: 30 }]
  detailSheet['!autofilter'] = { ref: 'A1:E1' }
  XLSX.utils.book_append_sheet(workbook, detailSheet, '申请明细')

  const instructionSheet = XLSX.utils.aoa_to_sheet([
    ['填写说明'],
    ['1', '从“申请明细”工作表第 2 行开始填写，每行对应一条物料明细。'],
    ['2', '物料编码必填，必须与“物料管理”中的编码一致；物料名称仅作参考。'],
    ['3', '数量必须大于 0；预估单价仅用于申请预算，可不填，不填时按 0 计算。'],
    ['4', '一次最多导入 500 条明细，表头请勿修改。'],
    ['5', '如有同一物料的多个明细，可填写多行，导入后仍保留为多行。']
  ])
  instructionSheet['!cols'] = [{ wch: 8 }, { wch: 76 }]
  XLSX.utils.book_append_sheet(workbook, instructionSheet, '填写说明')

  const materialSheet = XLSX.utils.aoa_to_sheet([
    ['物料编码', '物料名称', '规格型号', '单位'],
    ...materials.map((material) => [
      material.code,
      material.name,
      material.spec ?? '',
      material.unit
    ])
  ])
  materialSheet['!cols'] = [{ wch: 18 }, { wch: 26 }, { wch: 24 }, { wch: 10 }]
  XLSX.utils.book_append_sheet(workbook, materialSheet, '物料参考')

  XLSX.writeFile(workbook, '采购申请明细导入模板.xlsx', { compression: true })
}

/**
 * 解析采购申请明细文件
 * @param file 用户选择的 Excel 文件
 * @param materials 当前可选物料
 * @returns 明细与行级错误
 */
export async function parsePurchaseRequestImportFile(
  file: File,
  materials: MaterialRecord[]
): Promise<PurchaseRequestImportResult> {
  if (!/\.(xlsx|xls)$/i.test(file.name)) {
    return { items: [], errors: ['仅支持 .xlsx 或 .xls 格式的文件'] }
  }
  if (file.size > MAX_IMPORT_FILE_SIZE) {
    return { items: [], errors: ['文件不能超过 10 MB'] }
  }

  const workbook = XLSX.read(await file.arrayBuffer(), { type: 'array' })
  const sheetName = workbook.SheetNames.includes('申请明细')
    ? '申请明细'
    : workbook.SheetNames[0]
  const worksheet = workbook.Sheets[sheetName]
  if (!worksheet) {
    return { items: [], errors: ['文件中未找到可读取的工作表'] }
  }

  const rows = XLSX.utils.sheet_to_json<Record<string, unknown>>(worksheet, {
    defval: '',
    raw: false
  })
  if (!rows.length) {
    return { items: [], errors: ['文件中没有可导入的明细，请从第 2 行开始填写'] }
  }
  if (rows.length > MAX_IMPORT_ROWS) {
    return { items: [], errors: [`单次最多导入 ${MAX_IMPORT_ROWS} 条明细`] }
  }

  const materialMap = new Map(
    materials.map((material) => [material.code.trim().toUpperCase(), material])
  )
  const items: PurchaseRequestImportItem[] = []
  const errors: string[] = []

  rows.forEach((row, index) => {
    const rowNumber = index + 2
    const code = getRowText(row, ['物料编码', '编码'])
    const quantityText = getRowText(row, ['数量', '申请数量'])
    // 同时兼容新模板“预估单价”和旧模板“预计单价”，避免历史文件无法导入。
    const unitPriceText = getRowText(row, ['预估单价', '预计单价', '单价'])
    const remark = getRowText(row, ['备注'])

    if (!code && !quantityText && !unitPriceText && !remark) {
      return
    }
    if (!code) {
      errors.push(`第 ${rowNumber} 行：物料编码不能为空`)
      return
    }

    const material = materialMap.get(code.toUpperCase())
    if (!material) {
      errors.push(`第 ${rowNumber} 行：物料编码“${code}”不存在`)
      return
    }

    const quantity = parseNumber(quantityText)
    if (quantity === null || quantity <= 0) {
      errors.push(`第 ${rowNumber} 行：数量必须大于 0`)
      return
    }

    const unitPrice = unitPriceText ? parseNumber(unitPriceText) : 0
    if (unitPrice === null || unitPrice < 0) {
      errors.push(`第 ${rowNumber} 行：预估单价不能小于 0`)
      return
    }

    items.push({
      materialId: material.id,
      quantity,
      unitPrice,
      remark: remark || undefined
    })
  })

  if (!items.length && !errors.length) {
    errors.push('文件中没有可导入的明细')
  }
  return { items, errors }
}

/**
 * 从一行数据中读取指定列
 * 兼容模板表头带星号、必填说明或空格的情况
 * @param row 行数据
 * @param aliases 列名别名
 * @returns 单元格文本
 */
function getRowText(row: Record<string, unknown>, aliases: string[]): string {
  const normalizedAliases = aliases.map(normalizeHeader)
  const key = Object.keys(row).find((header) =>
    normalizedAliases.includes(normalizeHeader(header))
  )
  return key ? String(row[key] ?? '').trim() : ''
}

/**
 * 规范化表头，忽略常用必填标记与空白
 * @param header 原始表头
 * @returns 规范化后的表头
 */
function normalizeHeader(header: string): string {
  return header
    .replace(/\s+/g, '')
    .replace(/[*＊]/g, '')
    .replace(/[（(](必填|参考|选填)[）)]/g, '')
    .trim()
}

/**
 * 解析数字文本
 * @param value 单元格文本
 * @returns 合法数字，无法解析时返回 null
 */
function parseNumber(value: string): number | null {
  const normalized = value.replace(/,/g, '').trim()
  if (!normalized) {
    return null
  }
  const parsed = Number(normalized)
  return Number.isFinite(parsed) ? parsed : null
}
