const assert = require('node:assert/strict')
const { test } = require('node:test')
const {
  findActiveHttpTab,
  shouldRefreshAfterSameDocumentNavigation,
  shouldRefreshAfterUrlChange,
} = require('./site-matching')

test('active-tab adoption only accepts an active HTTP(S) tab with a valid ID', () => {
  const httpTab = { id: 8, active: true, url: 'http://localhost:3000/' }
  const tabs = [
    { id: 7, active: false, url: 'https://example.com/' },
    { id: 9, active: true, url: 'chrome://settings/' },
    httpTab,
  ]

  assert.equal(findActiveHttpTab(tabs), httpTab)
  assert.equal(findActiveHttpTab([{ id: 1, active: true, url: 'file:///secret' }]), null)
  assert.equal(findActiveHttpTab([{ id: -1, active: true, url: 'https://example.com/' }]), null)
})

test('completed URL-only tab updates refresh the managed page snapshot', () => {
  const tab = { id: 8, active: true, status: 'complete' }

  assert.equal(shouldRefreshAfterUrlChange({ url: 'https://example.com/next' }, tab), true)
  assert.equal(shouldRefreshAfterUrlChange({ url: 'https://example.com/next' }, {
    ...tab,
    status: 'loading',
  }), false)
  assert.equal(shouldRefreshAfterUrlChange({ url: 'https://example.com/next' }, {
    ...tab,
    active: false,
  }), false)
  assert.equal(shouldRefreshAfterUrlChange({ status: 'complete' }, tab), false)
})

test('same-document navigation refreshes only the top-level HTTP(S) page', () => {
  assert.equal(shouldRefreshAfterSameDocumentNavigation({
    tabId: 8,
    frameId: 0,
    url: 'https://example.com/route',
  }), true)
  assert.equal(shouldRefreshAfterSameDocumentNavigation({
    tabId: 8,
    frameId: 3,
    url: 'https://example.com/embedded-route',
  }), false)
  assert.equal(shouldRefreshAfterSameDocumentNavigation({
    tabId: 8,
    frameId: 0,
    url: 'chrome://settings/',
  }), false)
})
