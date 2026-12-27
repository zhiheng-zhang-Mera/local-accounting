const HEARTBEAT_MS = 3000

type SessionResponse = { heartbeat_seconds?: number }

async function postSession(path: string, payload: Record<string, unknown>, keepalive = false): Promise<Response> {
  return fetch(`/api/v1/session/${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    keepalive,
  })
}

/**
 * A browser page owns a lease on the local Go server. Each tab uses an independent
 * random client id. Closing the last tab leaves the lease set; the Go server then
 * checkpoints SQLite and exits. Refreshing closes one lease and opens a new one
 * within the server's grace period, so it does not stop the app.
 */
export function startBrowserSession(): () => void {
  const clientId = typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
    ? crypto.randomUUID()
    : `${Date.now()}-${Math.random().toString(16).slice(2)}`
  let closed = false
  let heartbeatTimer: number | undefined

  const beat = () => {
    if (closed) return
    postSession('heartbeat', { client_id: clientId }).catch(() => { /* server may already be stopped */ })
  }

  const start = () => {
    closed = false
    postSession('hello', { client_id: clientId })
      .then((response) => response.json())
      .then((data: SessionResponse) => {
        const interval = Math.max(1000, Math.min(HEARTBEAT_MS, (data.heartbeat_seconds ?? 3) * 1000))
        if (heartbeatTimer) window.clearInterval(heartbeatTimer)
        heartbeatTimer = window.setInterval(beat, interval)
      })
      .catch(() => { /* the initial GET requests surface a real server failure */ })
  }

  const leave = () => {
    if (closed) return
    closed = true
    if (heartbeatTimer) {
      window.clearInterval(heartbeatTimer)
      heartbeatTimer = undefined
    }
    const body = JSON.stringify({ client_id: clientId })
    if (navigator.sendBeacon) {
      navigator.sendBeacon('/api/v1/session/leave', new Blob([body], { type: 'application/json' }))
    } else {
      postSession('leave', { client_id: clientId }, true).catch(() => {})
    }
  }

  const handlePageHide = () => leave()
  const handleBeforeUnload = () => leave()
  const handlePageShow = (event: PageTransitionEvent) => {
    if (event.persisted) start()
  }

  start()
  window.addEventListener('pagehide', handlePageHide)
  window.addEventListener('beforeunload', handleBeforeUnload)
  window.addEventListener('pageshow', handlePageShow)
  return () => {
    window.removeEventListener('pagehide', handlePageHide)
    window.removeEventListener('beforeunload', handleBeforeUnload)
    window.removeEventListener('pageshow', handlePageShow)
    leave()
  }
}
