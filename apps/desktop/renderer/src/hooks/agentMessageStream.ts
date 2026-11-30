import type { AgentMessage } from '../types/global'

/**
 * Decide si un evento AGENT_MESSAGE reemplaza al último mensaje del chat.
 *
 * - Cada fragmento de streaming sustituye al fragmento anterior.
 * - El mensaje final (sin `streaming`) sustituye al último fragmento solo si
 *   pertenece al mismo task; así no se duplica la respuesta al terminar.
 */
export function replacesStreamingMessage(
  last: AgentMessage | undefined,
  incoming: AgentMessage,
): boolean {
  if (!last || last.role !== 'assistant' || incoming.role !== 'assistant' || !last.streaming) {
    return false
  }
  if (incoming.streaming) return true
  return Boolean(incoming.task_id) && incoming.task_id === last.task_id
}

export function appendAgentMessageForConversation(
  messages: AgentMessage[],
  incoming: AgentMessage,
  conversationId: string,
): AgentMessage[] {
  if (incoming.conversation_id !== conversationId) return messages

  const last = messages[messages.length - 1]
  if (replacesStreamingMessage(last, incoming)) {
    return [...messages.slice(0, -1), incoming]
  }
  return [...messages, incoming]
}
