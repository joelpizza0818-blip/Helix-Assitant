import assert from 'node:assert/strict'
import { test } from 'node:test'
import { executeSandboxScript } from './sandbox-runner'

test('sandbox runner executes simple python script successfully', async () => {
  const result = await executeSandboxScript('python', 'print("Hello from sandbox")')
  assert.equal(result.exitCode, 0)
  assert.match(result.stdout, /Hello from sandbox/)
})

test('sandbox runner captures stderr and exit code on script error', async () => {
  const result = await executeSandboxScript('python', 'import sys; sys.stderr.write("Test error"); sys.exit(2)')
  assert.equal(result.exitCode, 2)
  assert.match(result.stderr, /Test error/)
})

test('sandbox runner supports object parameter style', async () => {
  const result = await executeSandboxScript({
    language: 'python',
    code: 'print("Object style test")',
  })
  assert.equal(result.exitCode, 0)
  assert.match(result.stdout, /Object style test/)
})

test('sandbox runner rejects unsupported language safely', async () => {
  const result = await executeSandboxScript('unsupported_xyz', 'echo 1')
  assert.equal(result.exitCode, 1)
  assert.match(result.stderr, /Unsupported sandbox language/)
})
