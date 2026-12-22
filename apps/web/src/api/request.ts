import type { ApiResponse } from '@procure-sync/shared'
import axios, { type AxiosError, type AxiosInstance, type AxiosRequestConfig } from 'axios'
import { ElMessage } from 'element-plus'

import { useUserStore } from '@/stores/user'

/** Axios 实例：统一 baseURL、超时时间与请求头 */
const request: AxiosInstance = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL ?? '/api',
  timeout: 15000,
  headers: {
    'Content-Type': 'application/json'
  }
})

/**
 * 判断响应体是否为统一包装结构
 * 供应商、物料等业务对象自身带有字符串 `code` 编码，只有数值型 `code` 且含 `data` 才是状态包装。
 */
function isApiEnvelope<T>(body: unknown): body is ApiResponse<T> {
  if (!body || typeof body !== 'object') return false
  const candidate = body as { code?: unknown; data?: unknown }
  return typeof candidate.code === 'number' && 'data' in candidate
}

/**
 * 解包接口响应
 * 兼容统一包装 { code, message, data } 与直接返回业务数据两种形式
 * @param body 接口原始响应体
 * @returns 业务数据
 */
function unwrapResponse<T>(body: ApiResponse<T> | T): T {
  if (isApiEnvelope<T>(body)) {
    return body.data
  }
  return body as T
}

// 请求拦截器：自动携带访问令牌
request.interceptors.request.use((config) => {
  const userStore = useUserStore()
  if (userStore.token) {
    config.headers.Authorization = `Bearer ${userStore.token}`
  }
  return config
})

// 响应拦截器：统一解包业务数据并提示错误
request.interceptors.response.use(
  (response) => {
    const body: unknown = response.data
    if (isApiEnvelope<unknown>(body) && body.code !== 0) {
      ElMessage.error(body.message || '请求失败')
      return Promise.reject(new Error(body.message || '请求失败'))
    }
    return response
  },
  (error: AxiosError<ApiResponse<unknown>>) => {
    if (error.code === 'ERR_CANCELED') return Promise.reject(error)
    const status = error.response?.status
    const message = error.response?.data?.message || error.message || '网络异常，请稍后重试'

    if (status === 401 && window.location.pathname !== '/login') {
      const userStore = useUserStore()
      userStore.logout()
      window.location.href = '/login'
    }

    ElMessage.error(message)
    return Promise.reject(error)
  }
)

/** 统一的 GET 请求封装，返回业务数据 */
export async function get<T>(url: string, params?: Record<string, unknown>): Promise<T> {
  const response = await request.get<ApiResponse<T>>(url, { params })
  return unwrapResponse<T>(response.data)
}

/** 统一的 POST 请求封装，返回业务数据 */
export async function post<T>(url: string, data?: unknown, config?: AxiosRequestConfig): Promise<T> {
  const response = await request.post<ApiResponse<T>>(url, data, config)
  return unwrapResponse<T>(response.data)
}

/** 统一的 PUT 请求封装，返回业务数据 */
export async function put<T>(url: string, data?: unknown, config?: AxiosRequestConfig): Promise<T> {
  const response = await request.put<ApiResponse<T>>(url, data, config)
  return unwrapResponse<T>(response.data)
}

/** 统一的 DELETE 请求封装，用于删除业务数据 */
export async function del<T>(url: string, config?: AxiosRequestConfig): Promise<T> {
  const response = await request.delete<ApiResponse<T>>(url, config)
  return unwrapResponse<T>(response.data)
}

export default request
