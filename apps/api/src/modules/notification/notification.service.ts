import { createHmac } from 'node:crypto'

import { Injectable, Logger } from '@nestjs/common'
import { ConfigService } from '@nestjs/config'

/** 飞书通知事件载荷 */
export interface FeishuNoticePayload {
  /** 事件类型：提交待审、审批通过、审批驳回 */
  event: 'submitted' | 'approved' | 'rejected'
  /** 采购申请单号 */
  requestNo: string
  /** 采购申请标题 */
  title: string
  /** 申请金额 */
  amount: string
  /** 操作人显示名 */
  operator: string
  /** 审批意见，可为空 */
  comment?: string
}

/** 飞书 webhook 响应结构，兼容新旧两套状态字段 */
interface FeishuWebhookResponse {
  /** 新版响应业务码，0 表示成功 */
  code?: number
  /** 新版响应提示 */
  msg?: string
  /** 旧版响应业务码，0 表示成功 */
  StatusCode?: number
  /** 旧版响应提示 */
  StatusMessage?: string
}

/** 飞书自定义机器人通知服务：只负责推送，不参与业务事务 */
@Injectable()
export class NotificationService {
  /** 日志句柄 */
  private readonly logger = new Logger(NotificationService.name)

  /** 注入配置服务 */
  constructor(private readonly config: ConfigService) {}

  /**
   * 推送采购申请事件到飞书群机器人
   * 未配置 webhook 时静默跳过；发送失败只记录日志，不影响采购主流程
   * @param payload 通知事件数据
   */
  async sendApprovalEvent(payload: FeishuNoticePayload): Promise<void> {
    const webhook = this.config.get<string>('FEISHU_WEBHOOK_URL')?.trim()
    if (!webhook) {
      return
    }

    const eventMeta = {
      submitted: { title: '待审批提醒', template: 'blue' },
      approved: { title: '采购申请已通过', template: 'green' },
      rejected: { title: '采购申请已驳回', template: 'red' }
    }[payload.event]

    const baseUrl = this.config.get<string>('WEB_BASE_URL')?.trim() || 'http://localhost:8080'
    const lines = [
      `**申请单号**：${payload.requestNo}`,
      `**申请标题**：${payload.title}`,
      `**申请金额**：¥${payload.amount}`,
      `**操作人**：${payload.operator}`
    ]
    if (payload.comment) {
      lines.push(`**审批意见**：${payload.comment}`)
    }

    try {
      const requestBody: Record<string, unknown> = {
        msg_type: 'interactive',
        card: {
          config: { wide_screen_mode: true },
          header: {
            title: { tag: 'plain_text', content: `采购协同 · ${eventMeta.title}` },
            template: eventMeta.template
          },
          elements: [
            { tag: 'div', text: { tag: 'lark_md', content: lines.join('\n') } },
            {
              tag: 'action',
              actions: [
                {
                  tag: 'button',
                  text: { tag: 'plain_text', content: '前往系统处理' },
                  type: 'primary',
                  url: `${baseUrl}/purchase-requests`
                }
              ]
            }
          ]
        }
      }

      // 机器人开启签名校验时，每次请求都必须携带当前秒级时间戳和签名
      const signSecret = this.config.get<string>('FEISHU_SIGN_SECRET')?.trim()
      if (signSecret) {
        const timestamp = Math.floor(Date.now() / 1000).toString()
        requestBody.timestamp = timestamp
        requestBody.sign = createFeishuSignature(timestamp, signSecret)
      }

      const response = await fetch(webhook, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(requestBody),
        signal: AbortSignal.timeout(3000)
      })

      // 飞书可能以 HTTP 200 返回业务错误，必须继续检查响应体中的业务码
      const result = (await response
        .json()
        .catch(() => null)) as FeishuWebhookResponse | null
      const businessCode = result?.code ?? result?.StatusCode
      const businessMessage = result?.msg ?? result?.StatusMessage ?? ''
      if (!response.ok || (businessCode !== undefined && businessCode !== 0)) {
        this.logger.warn(
          `飞书通知返回异常：HTTP ${response.status}，code=${businessCode ?? '-'}，${businessMessage || '无提示'}`
        )
      }
    } catch (error) {
      // 第三方通知失败降级：只记录，不向调用方抛出
      const message = error instanceof Error ? error.message : String(error)
      this.logger.warn(`飞书通知发送失败，已忽略：${message}`)
    }
  }
}

/**
 * 生成飞书自定义机器人签名
 * 飞书规则：以 `timestamp + \n + secret` 作为 HMAC-SHA256 密钥，对空字符串签名后 Base64 编码
 * @param timestamp 秒级时间戳
 * @param secret 飞书机器人签名校验密钥
 * @returns Base64 编码的签名
 */
function createFeishuSignature(timestamp: string, secret: string): string {
  return createHmac('sha256', `${timestamp}\n${secret}`).update('').digest('base64')
}
