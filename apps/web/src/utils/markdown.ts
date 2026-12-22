/**
 * 助手回复的轻量 Markdown 渲染。
 * 只支持表格、列表、标题、代码块与常见行内语法，原始 HTML 一律转义。
 */

/** 行内代码占位符，先摘除代码片段，避免后续强调规则破坏其中的符号。 */
const CODE_PLACEHOLDER = /\u0000(\d+)\u0000/g

/** 表格分隔行，要求至少两列，避免把水平分割线误判为表格。 */
const TABLE_SEPARATOR = /^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*$/

/** ATX 标题行，例如 `## 库存明细`。 */
const HEADING = /^(#{1,6})\s+(.*)$/

/** 水平分割线，单独一行且不含表格竖线。 */
const HORIZONTAL_RULE = /^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/

/** 列表项，依次捕获缩进、列表标记与正文。 */
const LIST_ITEM = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/

/** fenced 代码块起始行，允许附带语言名。 */
const FENCE = /^\s*```([\w+-]*)\s*$/

/** HTML 转义表，确保模型输出中的标签只作为文字展示。 */
const HTML_ESCAPES: Record<string, string> = {
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;'
}

/** 表格列对齐方式，与 Markdown 分隔行的冒号写法对应。 */
type TableAlign = 'left' | 'center' | 'right'

/** 转义 HTML 特殊字符，所有外部文本进入输出前都必须经过这里。 */
function escapeHtml(value: string): string {
  return value.replace(/[&<>"']/g, (char) => HTML_ESCAPES[char] ?? char)
}

/** 只允许 http、https 与 mailto 链接，阻断 javascript: 等危险协议。 */
function safeHref(value: string): string | null {
  const url = value.trim()
  return /^(https?:\/\/|mailto:)/i.test(url) ? url : null
}

/**
 * 渲染单行内的代码、链接、加粗、删除线与斜体。
 * @param value 原始 Markdown 文本
 * @returns 已转义并带行内标签的 HTML
 */
function renderInline(value: string): string {
  const codes: string[] = []
  let text = value.replace(/`([^`\n]+)`/g, (_, code: string) => {
    codes.push(`<code>${escapeHtml(code)}</code>`)
    return `\u0000${codes.length - 1}\u0000`
  })
  text = escapeHtml(text)
  text = text
    .replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (match, label: string, href: string) => {
      const safe = safeHref(href)
      return safe
        ? `<a href="${safe}" target="_blank" rel="noopener noreferrer">${label}</a>`
        : match
    })
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
    .replace(/__([^_]+)__/g, '<strong>$1</strong>')
    .replace(/~~([^~]+)~~/g, '<del>$1</del>')
    .replace(/\*([^*\n]+)\*/g, '<em>$1</em>')
  return text.replace(CODE_PLACEHOLDER, (_, index: string) => codes[Number(index)] ?? '')
}

/**
 * 拆分表格行，保留 `\|` 转义后的单元格内容。
 * @param line 以竖线分隔的表格行
 * @returns 去除首尾竖线后的单元格文本
 */
function splitRow(line: string): string[] {
  const trimmed = line.trim().replace(/^\|/, '').replace(/\|$/, '')
  const cells: string[] = []
  let current = ''
  let escaped = false
  for (const char of trimmed) {
    if (escaped) {
      current += char
      escaped = false
      continue
    }
    if (char === '\\') {
      escaped = true
      continue
    }
    if (char === '|') {
      cells.push(current.trim())
      current = ''
      continue
    }
    current += char
  }
  cells.push(current.trim())
  return cells
}

/**
 * 从分隔行解析每列对齐方式。
 * @param line 类似 `|:---|:---:|---:|` 的分隔行
 * @returns 与列顺序一致的对齐方式
 */
function parseAlignments(line: string): TableAlign[] {
  return splitRow(line).map((cell) => {
    const left = cell.startsWith(':')
    const right = cell.endsWith(':')
    if (left && right) return 'center'
    return right ? 'right' : 'left'
  })
}

/**
 * 生成表格 HTML，列宽不足时补空单元格，避免前端表格错位。
 * @param header 表头文本
 * @param alignments 每列对齐方式
 * @param rows 表体行
 * @returns 可横向滚动的表格容器
 */
function renderTable(header: string[], alignments: TableAlign[], rows: string[][]): string {
  const width = header.length
  const head = header
    .map((cell, index) => `<th class="is-${alignments[index] ?? 'left'}">${renderInline(cell)}</th>`)
    .join('')
  const body = rows
    .map((row) => {
      const cells = Array.from({ length: width }, (_, index) => {
        const align = alignments[index] ?? 'left'
        return `<td class="is-${align}">${renderInline(row[index] ?? '')}</td>`
      }).join('')
      return `<tr>${cells}</tr>`
    })
    .join('')
  return `<div class="ai-table-wrap"><table><thead><tr>${head}</tr></thead>${
    body ? `<tbody>${body}</tbody>` : ''
  }</table></div>`
}

/**
 * 判断当前行是否开启新的块级元素，用于结束段落收集。
 * @param lines 全部文本行
 * @param index 待检查的行号
 * @returns 是块级元素起始行时返回 true
 */
function isBlockStart(lines: string[], index: number): boolean {
  const line = lines[index]
  return (
    FENCE.test(line) ||
    HEADING.test(line) ||
    HORIZONTAL_RULE.test(line) ||
    line.trimStart().startsWith('>') ||
    LIST_ITEM.test(line) ||
    (line.includes('|') && index + 1 < lines.length && TABLE_SEPARATOR.test(lines[index + 1]))
  )
}

/**
 * 把助手回复转换为 HTML，支持标题、段落、列表、引用、代码块与 GFM 表格。
 * @param source 模型返回的 Markdown 文本
 * @returns 可直接交给 v-html 的安全 HTML
 */
export function renderMarkdown(source: string): string {
  const lines = source.replace(/\r\n?/g, '\n').split('\n')
  const html: string[] = []
  let index = 0

  while (index < lines.length) {
    const line = lines[index]
    if (!line.trim()) {
      index += 1
      continue
    }

    const fence = FENCE.exec(line)
    if (fence) {
      const code: string[] = []
      index += 1
      while (index < lines.length && !FENCE.test(lines[index])) {
        code.push(lines[index])
        index += 1
      }
      if (index < lines.length) index += 1
      const language = fence[1] ? ` class="language-${escapeHtml(fence[1])}"` : ''
      html.push(`<pre><code${language}>${escapeHtml(code.join('\n'))}</code></pre>`)
      continue
    }

    const heading = HEADING.exec(line)
    if (heading) {
      // 助手气泡内不宜出现 h1/h2，统一降两级保证字号层级。
      const level = Math.min(heading[1].length + 2, 6)
      html.push(`<h${level}>${renderInline(heading[2])}</h${level}>`)
      index += 1
      continue
    }

    if (HORIZONTAL_RULE.test(line)) {
      html.push('<hr>')
      index += 1
      continue
    }

    if (line.includes('|') && index + 1 < lines.length && TABLE_SEPARATOR.test(lines[index + 1])) {
      const header = splitRow(line)
      const alignments = parseAlignments(lines[index + 1])
      index += 2
      const rows: string[][] = []
      while (index < lines.length && lines[index].trim() && lines[index].includes('|')) {
        rows.push(splitRow(lines[index]))
        index += 1
      }
      html.push(renderTable(header, alignments, rows))
      continue
    }

    if (line.trimStart().startsWith('>')) {
      const quote: string[] = []
      while (index < lines.length && lines[index].trimStart().startsWith('>')) {
        quote.push(lines[index].trimStart().replace(/^>\s?/, ''))
        index += 1
      }
      html.push(`<blockquote>${quote.map(renderInline).join('<br>')}</blockquote>`)
      continue
    }

    const list = LIST_ITEM.exec(line)
    if (list) {
      const ordered = /\d/.test(list[2])
      const items: string[] = []
      while (index < lines.length) {
        const current = LIST_ITEM.exec(lines[index])
        if (!current || /\d/.test(current[2]) !== ordered) break
        items.push(current[3])
        index += 1
      }
      const tag = ordered ? 'ol' : 'ul'
      html.push(`<${tag}>${items.map((item) => `<li>${renderInline(item)}</li>`).join('')}</${tag}>`)
      continue
    }

    const paragraph: string[] = []
    while (index < lines.length && lines[index].trim()) {
      if (paragraph.length && isBlockStart(lines, index)) break
      paragraph.push(renderInline(lines[index]))
      index += 1
    }
    html.push(`<p>${paragraph.join('<br>')}</p>`)
  }

  return html.join('')
}
