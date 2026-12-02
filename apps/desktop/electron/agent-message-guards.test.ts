import assert from 'node:assert/strict'
import { test } from 'node:test'

import { hasAgentEventType, isLateAgentResponse } from './agent-message-guards'

test('late request responses are not treated as events', () => {
  assert.equal(isLateAgentResponse({ request_id: 'req-1', payload: {} }), true)
  assert.equal(isLateAgentResponse({ request_id: 'req-1', error: 'timeout' }), true)
})

test('typed events and pending-request responses are not late responses', () => {
  assert.equal(isLateAgentResponse({ type: 'agent_message', request_id: 'req-1' }), false)
  assert.equal(isLateAgentResponse({ type: 'capability-required', payload: {} }), false)
  assert.equal(isLateAgentResponse({ payload: {} }), false)
})

test('only messages with a string type can be routed to mobile', () => {
  assert.equal(hasAgentEventType({ type: 'agent_message' }), true)
  assert.equal(hasAgentEventType({ type: '' }), true)
  assert.equal(hasAgentEventType({ type: undefined }), false)
  assert.equal(hasAgentEventType({}), false)
})
