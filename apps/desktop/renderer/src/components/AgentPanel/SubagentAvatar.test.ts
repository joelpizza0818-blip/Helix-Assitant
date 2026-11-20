import assert from 'node:assert/strict'
import { test } from 'node:test'
import { getSubagentColor } from './SubagentAvatar'
import { blobatar } from 'blobatar'

test('getSubagentColor produces deterministic valid hex color for subagents', () => {
  const color1 = getSubagentColor('CodeReviewer')
  const color2 = getSubagentColor('CodeReviewer')
  const color3 = getSubagentColor('Researcher')

  assert.equal(color1, color2, 'Same subagent name must produce identical color')
  assert.match(color1, /^#[0-9a-fA-F]{6}$/, 'Must be a 6-digit hex color')
  assert.match(color3, /^#[0-9a-fA-F]{6}$/, 'Must be a 6-digit hex color')
})

test('getSubagentColor respects explicit custom hex color when provided', () => {
  const customColor = '#a855f7'
  const resolved = getSubagentColor('CustomAgent', customColor)
  assert.equal(resolved, customColor)
})

test('Blobatar SVG head fill always matches the subagent color exactly', () => {
  const agentName = 'DataAnalyst'
  const agentColor = getSubagentColor(agentName)
  const svg = blobatar(agentName, { palette: { head: agentColor } })

  assert.match(svg, new RegExp(`fill="${agentColor}"`, 'i'), 'Blobatar head fill must strictly equal subagent color')
})

test('Explicit subagent color matches Blobatar SVG head fill always', () => {
  const customColor = '#10b981'
  const svg = blobatar('AnyAgent', { palette: { head: customColor } })
  assert.match(svg, new RegExp(`fill="${customColor}"`, 'i'), 'Blobatar must render with the exact explicit subagent color')
})
