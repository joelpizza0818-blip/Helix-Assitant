import assert from 'node:assert/strict'
import test from 'node:test'
import type { AgentMessage } from '../types/global'
import {
  appendAgentMessageForConversation,
  replacesStreamingMessage,
} from './agentMessageStream'

function message(patch: Partial<AgentMessage> = {}): AgentMessage {
  return {
    role: 'assistant',
    content: 'texto',
    timestamp: '2026-11-20T00:00:00.000Z',
    ...patch,
  }
}

test('un fragmento reemplaza al fragmento anterior', () => {
  assert.equal(
    replacesStreamingMessage(
      message({ content: 'Hola ', streaming: true, task_id: 't1' }),
      message({ content: 'Hola mun', streaming: true, task_id: 't1' }),
    ),
    true,
  )
})

test('el mensaje final reemplaza al ultimo fragmento del mismo task', () => {
  assert.equal(
    replacesStreamingMessage(
      message({ content: 'Hola mundo', streaming: true, task_id: 't1' }),
      message({ content: 'Hola mundo', task_id: 't1' }),
    ),
    true,
  )
})

test('un mensaje final de otro task no borra el fragmento anterior', () => {
  assert.equal(
    replacesStreamingMessage(
      message({ content: 'Hola mundo', streaming: true, task_id: 't1' }),
      message({ content: 'Otra respuesta', task_id: 't2' }),
    ),
    false,
  )
})

test('un mensaje final sin task no reemplaza un fragmento en curso', () => {
  assert.equal(
    replacesStreamingMessage(
      message({ content: 'Hola', streaming: true, task_id: 't1' }),
      message({ content: 'Hola' }),
    ),
    false,
  )
})

test('no se reemplaza nada si el ultimo mensaje no esta en streaming', () => {
  assert.equal(
    replacesStreamingMessage(
      message({ content: 'Hola', task_id: 't1' }),
      message({ content: 'Adios', task_id: 't1' }),
    ),
    false,
  )
})

test('no se reemplaza un mensaje del usuario', () => {
  assert.equal(
    replacesStreamingMessage(
      message({ streaming: true, task_id: 't1' }),
      message({ role: 'user', task_id: 't1' }),
    ),
    false,
  )
})

test('a late message from another conversation is ignored', () => {
  const currentMessages = [message({ content: 'current' })]
  const result = appendAgentMessageForConversation(
    currentMessages,
    message({ content: 'late', conversation_id: 'previous' }),
    'current',
  )

  assert.equal(result, currentMessages)
})

test('messages without a conversation id are ignored', () => {
  const currentMessages = [message({ content: 'current' })]
  const result = appendAgentMessageForConversation(
    currentMessages,
    message({ content: 'unscoped' }),
    'current',
  )

  assert.equal(result, currentMessages)
})

test('a message for the active conversation is appended', () => {
  const currentMessages = [message({ content: 'current' })]
  const incoming = message({ content: 'next', conversation_id: 'current' })

  assert.deepEqual(
    appendAgentMessageForConversation(currentMessages, incoming, 'current'),
    [...currentMessages, incoming],
  )
})
