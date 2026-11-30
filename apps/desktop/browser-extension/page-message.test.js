const assert = require('node:assert/strict')
const { test } = require('node:test')
const { sendPageMessage } = require('./page-message')

function createChromeApi({ sendErrors = [], response, injectError = null } = {}) {
  const calls = {
    sendMessage: [],
    executeScript: [],
  }
  const chromeApi = {
    tabs: {
      async sendMessage(tabId, message) {
        calls.sendMessage.push({ tabId, message })
        const error = sendErrors[calls.sendMessage.length - 1]
        if (error) throw error
        return response
      },
    },
    scripting: {
      async executeScript(options) {
        calls.executeScript.push(options)
        if (injectError) throw injectError
      },
    },
  }
  return { chromeApi, calls }
}

test('a "No matching signature" rejection injects the content script and retries once', async () => {
  const message = { type: 'HELIX_REFRESH_PAGE' }
  const { chromeApi, calls } = createChromeApi({
    sendErrors: [new Error('No matching signature'), null],
    response: { title: 'Recovered', url: 'https://example.org/' },
  })

  const snapshot = await sendPageMessage(chromeApi, 42, message)

  assert.deepEqual(snapshot, { title: 'Recovered', url: 'https://example.org/' })
  assert.equal(calls.sendMessage.length, 2)
  assert.deepEqual(calls.sendMessage[1], { tabId: 42, message })
  assert.deepEqual(calls.executeScript, [{
    target: { tabId: 42 },
    files: ['content.js'],
  }])
})

test('a missing receiving end also triggers one explicit content-script injection', async () => {
  const { chromeApi, calls } = createChromeApi({
    sendErrors: [new Error('Could not establish connection. Receiving end does not exist.'), null],
    response: { ok: true },
  })

  await sendPageMessage(chromeApi, 7, { type: 'HELIX_GET_VIEWPORT' })

  assert.equal(calls.sendMessage.length, 2)
  assert.equal(calls.executeScript.length, 1)
})

test('a failed retry is reported instead of being treated as a page read', async () => {
  const retryError = new Error('No matching signature after injection')
  const { chromeApi, calls } = createChromeApi({
    sendErrors: [new Error('No matching signature'), retryError],
  })

  await assert.rejects(
    sendPageMessage(chromeApi, 9, { type: 'HELIX_REFRESH_PAGE' }),
    /No matching signature after injection/,
  )
  assert.equal(calls.sendMessage.length, 2)
  assert.equal(calls.executeScript.length, 1)
})

test('unrelated message errors are not retried or injected', async () => {
  const originalError = new Error('Permission denied by page')
  const { chromeApi, calls } = createChromeApi({ sendErrors: [originalError] })

  await assert.rejects(
    sendPageMessage(chromeApi, 11, { type: 'HELIX_REFRESH_PAGE' }),
    /Permission denied by page/,
  )
  assert.equal(calls.sendMessage.length, 1)
  assert.deepEqual(calls.executeScript, [])
})

test('injection failures include the original bridge diagnostic', async () => {
  const { chromeApi, calls } = createChromeApi({
    sendErrors: [new Error('No matching signature')],
    injectError: new Error('Cannot access contents of url'),
  })

  await assert.rejects(
    sendPageMessage(chromeApi, 13, { type: 'HELIX_REFRESH_PAGE' }),
    /No matching signature.*Cannot access contents of url/,
  )
  assert.equal(calls.sendMessage.length, 1)
  assert.equal(calls.executeScript.length, 1)
})

test('retry can be disabled for messages whose delivery must not inject scripts', async () => {
  const { chromeApi, calls } = createChromeApi({
    sendErrors: [new Error('No matching signature')],
  })

  await assert.rejects(
    sendPageMessage(
      chromeApi,
      15,
      { type: 'HELIX_BROWSER_CONTROL', action: 'set_controlled', active: false },
      { injectContentScript: false },
    ),
    /No matching signature/,
  )
  assert.equal(calls.sendMessage.length, 1)
  assert.deepEqual(calls.executeScript, [])
})
