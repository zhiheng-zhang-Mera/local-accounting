export class ApiError extends Error {
  status: number
  code: string

  constructor(message: string, status: number, code = 'REQUEST_FAILED') {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
  }
}

type JsonRecord = Record<string, any>

export async function api<T = JsonRecord>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  if (init.body && !(init.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  const response = await fetch(`/api/v1${path}`, { ...init, headers })
  if (!response.ok) {
    let message = `请求失败（${response.status}）`
    let code = 'REQUEST_FAILED'
    try {
      const body = (await response.json()) as { error?: { message?: string; code?: string } }
      if (body.error?.message) message = body.error.message
      if (body.error?.code) code = body.error.code
    } catch {
      // Keep the generic Chinese message when a non-JSON error is returned.
    }
    throw new ApiError(message, response.status, code)
  }
  if (response.status === 204) {
    return undefined as T
  }
  return (await response.json()) as T
}

export function errorMessage(error: unknown): string {
  const raw = error instanceof Error ? error.message : String(error ?? '')
  if (/failed to fetch|fetch failed|networkerror|network error|load failed|econnrefused|err_connection_refused/i.test(raw)) {
    return '暂时无法连接本机记账服务。请确认衡账程序仍在运行、没有关闭最后的页面，然后刷新页面重试。'
  }
  return raw || '操作失败，请稍后重试'
}

export function queryString(params: Record<string, string | number | boolean | undefined | null>): string {
  const search = new URLSearchParams()
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== '') {
      search.set(key, String(value))
    }
  })
  const text = search.toString()
  return text ? `?${text}` : ''
}

export type AnyRecord = Record<string, any>
