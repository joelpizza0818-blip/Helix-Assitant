/** Runtime guards for WebSocket messages coming from the Python agent. */

/**
 * Request responses carry `request_id` but no `type`. If the renderer expired
 * the request, Python may still answer later; that late response must not be
 * treated as an event.
 */
export function isLateAgentResponse(message: unknown): boolean {
  if (message === null || typeof message !== 'object') return false
  const candidate = message as { type?: unknown; request_id?: unknown }
  return typeof candidate.request_id === 'string' && typeof candidate.type !== 'string'
}

/** Only well-formed events may be forwarded to mobile/relay consumers. */
export function hasAgentEventType(message: unknown): boolean {
  if (message === null || typeof message !== 'object') return false
  return typeof (message as { type?: unknown }).type === 'string'
}
