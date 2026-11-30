import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import test from 'node:test'

const mainSource = readFileSync(path.join(__dirname, 'main.ts'), 'utf8')

test('startup refreshes the signed catalog in the background before creating windows', () => {
  const loadIndex = mainSource.indexOf('await capabilityManager.load()')
  const refreshIndex = mainSource.indexOf('void capabilityManager.refreshCatalog().catch(')
  const windowsIndex = mainSource.indexOf('// Create windows')

  assert.ok(loadIndex >= 0, 'startup must load the cached capability catalog')
  assert.ok(refreshIndex > loadIndex, 'refresh must be scheduled after the cached catalog is loaded')
  assert.ok(windowsIndex >= 0, 'startup must still create windows')
  assert.ok(refreshIndex < windowsIndex, 'refresh must not be awaited before window creation')
  assert.equal(
    mainSource.includes('await capabilityManager.refreshCatalog()'),
    false,
    'an awaited catalog refresh would block startup on its HTTPS request',
  )
})

test('background catalog refresh keeps the original failure message', () => {
  assert.match(
    mainSource,
    /void capabilityManager\.refreshCatalog\(\)\.catch\([\s\S]*?Could not refresh the signed capability catalog:/,
  )
})
