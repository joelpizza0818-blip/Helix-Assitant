importScripts('site-matching.js')
importScripts('browser-debugger.js')
importScripts('page-context-queue.js')
importScripts('page-message.js')

const HELIX_PORT = 47831
const HELIX_URL = `http://127.0.0.1:${HELIX_PORT}/page`
const COMMAND_POLL_ALARM = 'helix-browser-command-poll'
const PAGE_CONTEXT_REQUEST_TIMEOUT_MS = 10000
let pollingCommands = false
let pollAgain = false
let commandsHandled = 0
let clearingPublishedSnapshot = null
let pageClearPending = false
const pageContextQueue = helixPageContextQueue.createPageContextQueue()
const MANAGED_TABS_KEY = 'helixManagedBrowserTabs'
const MANAGED_TAB_URL_KEY = 'helixManagedBrowserTabUrl'
const PENDING_PAGE_CLEAR_KEY = 'helixPendingPageClear'

async function readPairingToken() {
  const { pairingToken } = await chrome.storage.local.get('pairingToken')
  return typeof pairingToken === 'string' ? pairingToken.trim() : ''
}

async function fetchPageContext(url, options) {
  const controller = new AbortController()
  const timeout = setTimeout(() => controller.abort(), PAGE_CONTEXT_REQUEST_TIMEOUT_MS)
  try {
    return await fetch(url, { ...options, signal: controller.signal })
  } finally {
    clearTimeout(timeout)
  }
}

async function performPageClear() {
  try {
    await chrome.storage.local.set({ [PENDING_PAGE_CLEAR_KEY]: true })
    const token = await readPairingToken()
    if (!token) return false
    const response = await fetchPageContext(`http://127.0.0.1:${HELIX_PORT}/page/clear`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${token}` },
    })
    if (!response.ok) {
      console.warn(`[HELIX] Could not clear the previous browser page snapshot (${response.status}).`)
      return false
    }
    await chrome.storage.local.remove(PENDING_PAGE_CLEAR_KEY)
    pageClearPending = false
    return true
  } catch (error) {
    console.warn(
      `[HELIX] Could not clear the previous browser page snapshot: ${error instanceof Error ? error.message : String(error)}`,
    )
    return false
  }
}

function clearPublishedSnapshot() {
  pageClearPending = true
  const operation = pageContextQueue.enqueue(performPageClear)
  clearingPublishedSnapshot = operation
  void operation.finally(() => {
    if (clearingPublishedSnapshot === operation) clearingPublishedSnapshot = null
  })
  return operation
}

async function clearPendingSnapshot() {
  const { [PENDING_PAGE_CLEAR_KEY]: pending } = await chrome.storage.local.get(PENDING_PAGE_CLEAR_KEY)
  if (!pageClearPending && !pending) return true
  if (clearingPublishedSnapshot) return clearingPublishedSnapshot
  return clearPublishedSnapshot()
}

/*
 * Page updates and clears must be serialized: otherwise a delayed snapshot
 * request can arrive after a later clear and restore content from an old tab.
 */
async function enqueuePageSnapshot(snapshot, tabId) {
  return pageContextQueue.enqueue(async () => {
    try {
      const { [PENDING_PAGE_CLEAR_KEY]: pending } = await chrome.storage.local.get(PENDING_PAGE_CLEAR_KEY)
      if (pageClearPending || pending) {
        if (!await performPageClear()) return false
      }
      if (!await isSelectedManagedTab(tabId)) return false
      const tab = await chrome.tabs.get(tabId)
      if (typeof snapshot?.url !== 'string' || snapshot.url !== tab.url) return false
      const token = await readPairingToken()
      if (!token) return false
      const response = await fetchPageContext(HELIX_URL, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify(snapshot),
      })
      if (!response.ok) {
        console.warn(`[HELIX] Page snapshot was rejected (${response.status}).`)
        return false
      }
      return true
    } catch (error) {
      console.warn(
        `[HELIX] Could not publish the active page snapshot: ${error instanceof Error ? error.message : String(error)}`,
      )
      return false
    }
  })
}

async function getManagedTabs() {
  const { [MANAGED_TABS_KEY]: tabIds } = await chrome.storage.local.get(MANAGED_TABS_KEY)
  if (!Array.isArray(tabIds)) return []
  const validIds = tabIds.filter((tabId) => Number.isSafeInteger(tabId) && tabId >= 0)
  if (validIds.length > 1) {
    const [activeTab] = await chrome.tabs.query({
      active: true,
      lastFocusedWindow: true,
    })
    const retainedId = validIds.includes(activeTab?.id) ? activeTab.id : validIds[0]
    await chrome.storage.local.set({ [MANAGED_TABS_KEY]: [retainedId] })
    await clearPublishedSnapshot()
    return [retainedId]
  }
  return validIds
}

async function isManagedTab(tabId) {
  return (await getManagedTabs()).includes(tabId)
}

async function isSelectedManagedTab(tabId) {
  if (!await isManagedTab(tabId)) return false
  // The managed tab must be the active tab of its own window. Requiring the
  // browser window to be the OS-focused one broke every read while the user
  // was working in HELIX, which is the normal case.
  try {
    const tab = await chrome.tabs.get(tabId)
    return tab.active === true
  } catch {
    return false
  }
}

async function registerManagedTab(tabId, url) {
  const tabIds = await getManagedTabs()
  let managedUrl = url
  if (typeof managedUrl !== 'string') {
    const tab = await chrome.tabs.get(tabId)
    managedUrl = tab.url
  }
  if (typeof managedUrl !== 'string' || !/^https?:\/\//i.test(managedUrl)) {
    throw new Error('HELIX can only persist control for an HTTP(S) tab.')
  }
  await chrome.storage.local.set({
    [MANAGED_TABS_KEY]: [tabId],
    [MANAGED_TAB_URL_KEY]: managedUrl,
  })
  const previousTabId = tabIds[0]
  if (previousTabId !== undefined && previousTabId !== tabId) {
    await clearPublishedSnapshot()
    try {
      await chrome.tabs.sendMessage(previousTabId, {
        type: 'HELIX_BROWSER_CONTROL',
        action: 'set_controlled',
        active: false,
      })
    } catch {
      // The previous page may have closed or navigated to a restricted URL.
    }
  }
}

async function unregisterManagedTab(tabId) {
  const tabIds = await getManagedTabs()
  if (!tabIds.includes(tabId)) return
  const remainingIds = tabIds.filter((value) => value !== tabId)
  if (remainingIds.length === 0) {
    await chrome.storage.local.remove([MANAGED_TABS_KEY, MANAGED_TAB_URL_KEY])
  } else {
    await chrome.storage.local.set({ [MANAGED_TABS_KEY]: remainingIds })
  }
  await clearPublishedSnapshot()
}

async function findMatchingSiteTab(targetUrl, siteKey) {
  const tabs = await chrome.tabs.query({})
  return helixSiteMatching.findMatchingTab(tabs, targetUrl, siteKey || targetUrl)
}

async function activateManagedTab(tab, targetUrl) {
  if (!helixSiteMatching.hasSameOrigin(tab.url, targetUrl)) {
    return runAndWaitForTabComplete(
      tab.id,
      () => chrome.tabs.update(tab.id, { url: targetUrl, active: true }),
    )
  }

  await chrome.tabs.update(tab.id, { active: true })
  return tab.status === 'complete'
    ? chrome.tabs.get(tab.id)
    : waitForTabComplete(tab.id, true)
}

function waitForTabComplete(tabId, checkCurrent = false) {
  let cancel = () => {}
  const promise = new Promise((resolve, reject) => {
    let timeout = null
    let pollTimer = null
    let settled = false
    const finish = (error, tab) => {
      if (settled) return
      settled = true
      if (timeout) clearTimeout(timeout)
      if (pollTimer) clearInterval(pollTimer)
      chrome.tabs.onUpdated.removeListener(onUpdated)
      if (error) reject(error)
      else resolve(tab)
    }
    cancel = () => finish(null, null)
    const onUpdated = (updatedTabId, changeInfo, tab) => {
      if (
        updatedTabId === tabId
        && (changeInfo.status === 'complete' || tab?.status === 'complete')
      ) finish(null, tab)
    }
    chrome.tabs.onUpdated.addListener(onUpdated)
    // The completion event can fire before this listener is installed (or
    // while the extension service worker is waking up). Poll the authoritative
    // tab state as a fallback so a visibly loaded tab is not reported as a
    // timeout merely because an event was missed.
    const checkTab = () => {
      chrome.tabs.get(tabId)
        .then((tab) => {
          if (tab.status === 'complete') finish(null, tab)
        })
        .catch((error) => finish(error))
    }
    pollTimer = setInterval(checkTab, 250)
    checkTab()
    timeout = setTimeout(() => finish(new Error('Timed out waiting for the HELIX tab to finish loading.')), 30000)
  })
  promise.cancel = () => cancel()
  return promise
}

async function runAndWaitForTabComplete(tabId, action) {
  const loading = waitForTabComplete(tabId)
  try {
    await action()
  } catch (error) {
    loading.cancel?.()
    throw error
  }
  return loading
}

const sendPageMessage = (tabId, message, options) => (
  globalThis.helixPageMessage.sendPageMessage(chrome, tabId, message, options)
)

async function prepareControlTarget(tabId, selector, purpose, text) {
  const result = await sendPageMessage(tabId, {
    type: 'HELIX_BROWSER_CONTROL',
    action: 'prepare_control',
    selector,
    purpose,
    text,
  })
  if (!result || result.ok !== true) {
    throw new Error(result?.error || 'The requested page control could not be located.')
  }
  return result
}

/**
 * Tracks chrome.tabs.onCreated for a tab whose openerTabId matches the given
 * managed tab while an action is executing.
 *
 * @param {number} openerTabId - The managed tab performing the action.
 * @returns {{ getCurrent: () => chrome.tabs.Tab|null, wait: (timeoutMs?: number) => Promise<chrome.tabs.Tab|null>, stop: () => void }}
 */
function trackNewTabFromOpener(openerTabId) {
  let matchedTab = null
  const waiters = []
  const onCreated = (tab) => {
    if (tab.openerTabId !== openerTabId || matchedTab !== null) return
    matchedTab = tab
    for (const resolve of waiters.splice(0)) resolve(tab)
  }
  chrome.tabs.onCreated.addListener(onCreated)
  return {
    getCurrent() {
      return matchedTab
    },
    wait(timeoutMs = 2000) {
      if (matchedTab !== null) return Promise.resolve(matchedTab)
      return new Promise((resolve) => {
        const onMatch = (tab) => {
          clearTimeout(timer)
          resolve(tab)
        }
        const timer = setTimeout(() => {
          const index = waiters.indexOf(onMatch)
          if (index >= 0) waiters.splice(index, 1)
          resolve(null)
        }, timeoutMs)
        waiters.push(onMatch)
      })
    },
    stop() {
      chrome.tabs.onCreated.removeListener(onCreated)
      waiters.length = 0
    },
  }
}

/**
 * Waits for a newly created tab to navigate away from about:blank and reach
 * status === 'complete' on an HTTP(S) URL.
 *
 * @param {chrome.tabs.Tab} initialTab - The tab reported by chrome.tabs.onCreated.
 * @param {number} [timeoutMs=15000] - Maximum time to wait for loading.
 * @returns {Promise<chrome.tabs.Tab|null>}
 */
function waitForHttpTabReady(initialTab, timeoutMs = 15000) {
  if (
    initialTab?.status === 'complete'
    && typeof initialTab.url === 'string'
    && /^https?:\/\//i.test(initialTab.url)
  ) {
    return Promise.resolve(initialTab)
  }
  return new Promise((resolve) => {
    let settled = false
    let timer = null
    let pollTimer = null
    const finish = (tab) => {
      if (settled) return
      settled = true
      if (timer) clearTimeout(timer)
      if (pollTimer) clearInterval(pollTimer)
      chrome.tabs.onUpdated.removeListener(onUpdated)
      resolve(tab)
    }
    const isReadyHttpTab = (tab) => (
      tab?.status === 'complete'
      && typeof tab.url === 'string'
      && /^https?:\/\//i.test(tab.url)
    )
    const onUpdated = (updatedTabId, changeInfo, tab) => {
      if (updatedTabId !== initialTab.id) return
      if (isReadyHttpTab(tab)) finish(tab)
    }
    chrome.tabs.onUpdated.addListener(onUpdated)
    const checkTab = () => {
      chrome.tabs.get(initialTab.id)
        .then((tab) => {
          if (isReadyHttpTab(tab)) finish(tab)
        })
        .catch(() => finish(null))
    }
    pollTimer = setInterval(checkTab, 200)
    checkTab()
    timer = setTimeout(() => finish(null), timeoutMs)
  })
}

/**
 * Adopts a newly opened tab as the active HELIX-managed tab, replacing the
 * opener tab registration and publishing its initial snapshot.
 *
 * @param {number} openerTabId - Previous managed tab ID.
 * @param {chrome.tabs.Tab} newTab - Newly created tab opened from openerTabId.
 * @returns {Promise<{ verified: boolean, new_session_id: string, new_session_url: string }|null>}
 */
async function adoptOpenedTab(openerTabId, newTab) {
  const loadedTab = await waitForHttpTabReady(newTab)
  if (!loadedTab || typeof loadedTab.url !== 'string' || !/^https?:\/\//i.test(loadedTab.url)) {
    return null
  }
  await unregisterManagedTab(openerTabId)
  await registerManagedTab(loadedTab.id, loadedTab.url)
  await chrome.tabs.update(loadedTab.id, { active: true })
  await requestManagedTabSnapshot(loadedTab.id)
  return {
    verified: true,
    new_session_id: String(loadedTab.id),
    new_session_url: loadedTab.url,
  }
}

async function waitForStablePage(tabId, tabTracker = null) {
  const openedDuringAction = tabTracker?.getCurrent()
  if (openedDuringAction) {
    try {
      const adopted = await adoptOpenedTab(tabId, openedDuringAction)
      if (adopted) return adopted
    } catch (adoptError) {
      console.warn(
        `[HELIX] No se pudo adoptar la nueva pestaña abierta por el clic: ${adoptError instanceof Error ? adoptError.message : String(adoptError)}`,
      )
    }
  }

  try {
    const snapshot = await sendPageMessage(tabId, {
      type: 'HELIX_WAIT_FOR_STABLE_PAGE',
    })
    const openedWhileWaiting = tabTracker?.getCurrent()
    if (openedWhileWaiting) {
      try {
        const adopted = await adoptOpenedTab(tabId, openedWhileWaiting)
        if (adopted) return adopted
      } catch (adoptError) {
        console.warn(
          `[HELIX] No se pudo adoptar la nueva pestaña abierta por el clic: ${adoptError instanceof Error ? adoptError.message : String(adoptError)}`,
        )
      }
    }
    if (snapshot) await publishSnapshot(snapshot, tabId)
    return { verified: true }
  } catch (error) {
    // If the action triggered a navigation, the previous content script
    // unloaded mid-flight. Wait for the new page to complete before retrying
    // stability verification once.
    try {
      const tab = await chrome.tabs.get(tabId)
      if (tab?.status === 'loading') {
        await waitForTabComplete(tabId)
        const snapshot = await sendPageMessage(tabId, {
          type: 'HELIX_WAIT_FOR_STABLE_PAGE',
        })
        if (snapshot) await publishSnapshot(snapshot, tabId)
        return { verified: true }
      }
    } catch {
      // Fall through to check for a newly opened tab or unverifiable warning.
    }

    // The click may have caused Chrome to open a NEW tab (target="_blank" or
    // window.open) slightly asynchronously after the action returned.
    try {
      const newTab = tabTracker ? await tabTracker.wait(2000) : null
      if (newTab !== null) {
        const adopted = await adoptOpenedTab(tabId, newTab)
        if (adopted) return adopted
      }
    } catch (adoptError) {
      console.warn(
        `[HELIX] No se pudo adoptar la nueva pestaña abierta por el clic: ${adoptError instanceof Error ? adoptError.message : String(adoptError)}`,
      )
    }

    // The action already ran: a missing content script (navigation, PDF,
    // restricted page) is a warning, not a command failure.
    return {
      verified: false,
      warning: `The page action completed, but its result could not be verified: ${
        error instanceof Error ? error.message : String(error)
      }`,
    }
  }
}

async function showControlCursor(tabId, x, y, clicked = false) {
  await sendPageMessage(tabId, {
    type: 'HELIX_BROWSER_CONTROL',
    action: 'show_cursor_at',
    x,
    y,
    clicked,
  })
}

async function publishSnapshot(snapshot, tabId) {
  return enqueuePageSnapshot(snapshot, tabId)
}

async function requestManagedTabSnapshot(tabId) {
  try {
    if (!await isSelectedManagedTab(tabId) || !await clearPendingSnapshot()) return false
    const tab = await chrome.tabs.get(tabId)
    if (typeof tab.url === 'string' && /^https?:\/\//i.test(tab.url)) {
      await chrome.storage.local.set({ [MANAGED_TAB_URL_KEY]: tab.url })
    }
    // Always (re-)assert the control overlay after navigation or recovery.
    // If the content script was replaced after navigation, this call may fail —
    // catch it silently and continue: the snapshot can still be collected.
    try {
      await sendPageMessage(tabId, {
        type: 'HELIX_BROWSER_CONTROL',
        action: 'set_controlled',
        active: true,
      })
    } catch (overlayErr) {
      console.warn(
        `[HELIX] Could not set the control overlay (will retry): ${overlayErr instanceof Error ? overlayErr.message : String(overlayErr)}`,
      )
    }
    const snapshot = await sendPageMessage(tabId, { type: 'HELIX_REFRESH_PAGE' })
    if (!snapshot || typeof snapshot !== 'object') return false
    // Reading the DOM is not enough: the bridge must also accept the snapshot.
    // Otherwise create_own_tab would report success with no page context.
    const published = await publishSnapshot(snapshot, tabId)
    if (published !== true) {
      // The bridge rejected the snapshot (e.g. the agent is restarting).
      // Do NOT deregister the tab — control overlay is still visible and the
      // tab is still managed. Report failure so the caller can retry.
      return false
    }
    return true
  } catch (error) {
    console.warn(
      `[HELIX] Could not inspect the selected browser page: ${error instanceof Error ? error.message : String(error)}`,
    )
    return false
  }
}

async function restoreManagedTabOnStartup() {
  const [storedTabId] = await getManagedTabs()
  await clearPublishedSnapshot()
  if (storedTabId === undefined) return

  const { [MANAGED_TAB_URL_KEY]: storedUrl } = await chrome.storage.local.get(MANAGED_TAB_URL_KEY)
  let restoredTab = null
  if (typeof storedUrl === 'string' && /^https?:\/\//i.test(storedUrl)) {
    try {
      const currentTab = await chrome.tabs.get(storedTabId)
      if (currentTab.url === storedUrl || currentTab.pendingUrl === storedUrl) {
        restoredTab = currentTab
      }
    } catch {
      // The old tab ID is not available in this browser session.
    }
    if (!restoredTab) {
      const tabs = await chrome.tabs.query({})
      const matches = tabs.filter((tab) => tab.url === storedUrl || tab.pendingUrl === storedUrl)
      if (matches.length === 1) restoredTab = matches[0]
    }
  } else {
    const [activeTab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true })
    if (activeTab?.id === storedTabId && /^https?:\/\//i.test(activeTab.url || '')) {
      restoredTab = activeTab
    }
  }

  if (!Number.isSafeInteger(restoredTab?.id)) {
    await chrome.storage.local.remove([MANAGED_TABS_KEY, MANAGED_TAB_URL_KEY])
    return
  }
  await registerManagedTab(restoredTab.id, restoredTab.url || restoredTab.pendingUrl)
  if (await isSelectedManagedTab(restoredTab.id)) {
    await requestManagedTabSnapshot(restoredTab.id)
  }
}

async function pollCommands() {
  if (pollingCommands) {
    pollAgain = true
    return
  }
  pollingCommands = true
  try {
    const token = await readPairingToken()
    if (!token) return
    const response = await fetch(`http://127.0.0.1:${HELIX_PORT}/commands`, {
      headers: { Authorization: `Bearer ${token}` },
    })
    if (!response.ok) return
    const body = await response.json()
    for (const command of body.commands || []) {
      let result = { ok: false, error: 'Unsupported browser command.' }
      const trackedTabId = Number(command.request?.session_id)
      const shouldTrackNewTab = (
        Number.isSafeInteger(trackedTabId)
        && !['open_session', 'navigate', 'go_back', 'refresh', 'close', 'screenshot', 'adopt_active_tab', 'create_own_tab', 'snapshot'].includes(command.request?.action)
      )
      const tabTracker = shouldTrackNewTab ? trackNewTabFromOpener(trackedTabId) : null
      try {
        if (command.request.action === 'adopt_active_tab') {
          const tabs = await chrome.tabs.query({
            active: true,
            lastFocusedWindow: true,
          })
          let managedTab = helixSiteMatching.findActiveHttpTab(tabs)
          if (!managedTab) {
            throw new Error('The active browser tab must be an HTTP(S) page before HELIX can adopt it.')
          }
          if (managedTab.status !== 'complete') {
            managedTab = await waitForTabComplete(managedTab.id, true)
          }
          managedTab = await chrome.tabs.get(managedTab.id)
          if (!helixSiteMatching.findActiveHttpTab([managedTab])) {
            throw new Error('The active browser tab changed before HELIX could adopt it. Retry on the intended page.')
          }
          await registerManagedTab(managedTab.id, managedTab.url)
          const adoptedSnapshot = await requestManagedTabSnapshot(managedTab.id)
          result = {
            ok: true,
            result: {
              session_id: String(managedTab.id),
              url: managedTab.url,
              snapshot_published: adoptedSnapshot,
            },
          }
        } else if (command.request.action === 'create_own_tab') {
          const targetUrl = command.request.url || 'about:blank'
          let ownTabId = null
          let createdTabId = null
          try {
            let existingTab = null
            for (const tabId of await getManagedTabs()) {
              try {
                existingTab = await chrome.tabs.get(tabId)
                break
              } catch {
                await unregisterManagedTab(tabId)
              }
            }
            if (existingTab) {
              // One managed tab per task: replace its URL instead of adding
              // another dead tab when a snapshot cannot be published.
              existingTab = await runAndWaitForTabComplete(
                existingTab.id,
                () => chrome.tabs.update(existingTab.id, { url: targetUrl, active: true }),
              )
              ownTabId = existingTab.id
              await registerManagedTab(ownTabId, existingTab.url)
            } else {
              const ownTab = await chrome.tabs.create({ url: targetUrl, active: true })
              if (typeof ownTab.id !== 'number') throw new Error('Could not create the HELIX browser tab.')
              createdTabId = ownTab.id
              ownTabId = ownTab.id
              await registerManagedTab(createdTabId, targetUrl)
              await waitForTabComplete(createdTabId, true)
            }
            const loadedTab = await chrome.tabs.get(ownTabId)
            if (!await requestManagedTabSnapshot(ownTabId)) {
              throw new Error(
                'The HELIX tab opened but did not publish a page snapshot. '
                + 'The tab was closed; reload the extension and verify the Companion bridge before retrying.',
              )
            }
            result = {
              ok: true,
              result: {
                session_id: String(ownTabId),
                url: loadedTab.url,
                snapshot_published: true,
                reused_managed_tab: createdTabId === null,
              },
            }
          } catch (error) {
            if (ownTabId !== null) {
              try {
                await chrome.tabs.remove(ownTabId)
              } catch {
                // The tab may have been closed already.
              }
              await unregisterManagedTab(ownTabId)
            }
            result = {
              ok: false,
              error: error instanceof Error ? error.message : String(error),
            }
          }
        } else if (command.request.action === 'open_session') {
          const targetUrl = command.request.url || 'about:blank'
          let createdTabId = null
          let managedTab = await findMatchingSiteTab(targetUrl, command.request.site_key)
          if (managedTab) {
            managedTab = await activateManagedTab(managedTab, targetUrl)
            await registerManagedTab(managedTab.id, managedTab.url)
          } else {
            const existingIds = await getManagedTabs()
            for (const tabId of existingIds) {
              try {
                managedTab = await chrome.tabs.get(tabId)
                break
              } catch {
                await unregisterManagedTab(tabId)
              }
            }
            if (managedTab) {
              managedTab = await runAndWaitForTabComplete(
                managedTab.id,
                () => chrome.tabs.update(managedTab.id, {
                  url: targetUrl,
                  active: true,
                }),
              )
            } else {
              managedTab = await chrome.tabs.create({
                url: targetUrl,
                active: true,
              })
              if (typeof managedTab.id !== 'number') throw new Error('Could not create the HELIX browser tab.')
              createdTabId = managedTab.id
              await registerManagedTab(managedTab.id, targetUrl)
              managedTab = await waitForTabComplete(managedTab.id, true)
            }
          }
          const sessionSnapshot = await requestManagedTabSnapshot(managedTab.id)
          if (!sessionSnapshot && createdTabId !== null) {
            try {
              await chrome.tabs.remove(createdTabId)
            } catch {
              // The tab may have been closed already.
            }
            await unregisterManagedTab(createdTabId)
            result = {
              ok: false,
              error: 'The HELIX tab opened but did not publish a page snapshot. The tab was closed; verify the Companion bridge before retrying.',
            }
          } else {
            result = {
              ok: true,
              result: {
                session_id: String(managedTab.id),
                url: managedTab.url,
                snapshot_published: sessionSnapshot,
              },
            }
          }
        } else if (command.request.action === 'navigate') {
          const tabId = Number(command.request.session_id)
          if (!Number.isSafeInteger(tabId) || !await isManagedTab(tabId)) {
            throw new Error('This tab is not managed by HELIX.')
          }
          // Ensure the managed tab stays in the same window and does NOT
          // open a new tab. We set active:true so the browser directs the
          // navigation to the existing tab rather than delegating it to a
          // new one (some sites / redirects call window.open which the
          // debugger ordinarily intercepts, but a plain tabs.update does not).
          // We block popups by injecting a one-shot beforeunload guard via the
          // page message so the tab stays managed throughout the navigation.
          await sendPageMessage(tabId, {
            type: 'HELIX_BROWSER_CONTROL',
            action: 'set_controlled',
            active: true,
          }).catch(() => {}) // best-effort: page may already be unloaded
          await runAndWaitForTabComplete(
            tabId,
            () => chrome.tabs.update(tabId, { url: command.request.url, active: true }),
          )
          // After navigation the managed-tab registration still points to the
          // same tabId, but the URL has changed — update the stored URL so
          // snapshot recovery and site-matching work correctly.
          const currentTab = await chrome.tabs.get(tabId)
          if (typeof currentTab.url === 'string' && /^https?:\/\//i.test(currentTab.url)) {
            await chrome.storage.local.set({ [MANAGED_TAB_URL_KEY]: currentTab.url })
          }
          const navSnapshot = await requestManagedTabSnapshot(tabId)
          result = {
            ok: true,
            result: {
              session_id: String(currentTab.id),
              url: currentTab.url,
              snapshot_published: navSnapshot,
            },
          }
        } else if (command.request.action === 'close') {
          const tabId = Number(command.request.session_id)
          if (!Number.isSafeInteger(tabId) || !await isManagedTab(tabId)) {
            throw new Error('This tab is not managed by HELIX.')
          }
          await chrome.tabs.remove(tabId)
          await unregisterManagedTab(tabId)
          result = { ok: true, result: { closed: true } }
        } else if (command.request.action === 'snapshot') {
          const tabId = Number(command.request.session_id)
          if (!Number.isSafeInteger(tabId) || !await isManagedTab(tabId)) {
            throw new Error('This tab is not managed by HELIX.')
          }
          if (!await isSelectedManagedTab(tabId)) {
            throw new Error('The selected HELIX tab is inactive; its page content was not read. Activate it and verify any previous action before retrying.')
          }
          const tab = await chrome.tabs.get(tabId)
          if (!tab.active) {
            throw new Error('The selected HELIX tab is inactive; its page content was not read. Activate it and verify any previous action before retrying.')
          }
          const snapshot = await sendPageMessage(tabId, {
            type: 'HELIX_REFRESH_PAGE',
          })
          if (!snapshot || typeof snapshot !== 'object') {
            throw new Error('The managed page did not return a browser snapshot.')
          }
          result = { ok: true, result: snapshot }
        } else if (command.request.action === 'click') {
          const tabId = Number(command.request.session_id)
          if (!Number.isSafeInteger(tabId) || !await isManagedTab(tabId)) {
            throw new Error('This tab is not managed by HELIX.')
          }
          await chrome.tabs.update(tabId, { active: true })
          const target = await prepareControlTarget(
            tabId,
            command.request.selector,
            'click',
          )
          await showControlCursor(tabId, target.position.x, target.position.y)
          await helixBrowserDebugger.runAction(
            chrome.debugger,
            tabId,
            'click',
            target.position,
          )
          result = { ok: true, result: { clicked: true } }
        } else if (command.request.action === 'type') {
          const tabId = Number(command.request.session_id)
          if (!Number.isSafeInteger(tabId) || !await isManagedTab(tabId)) {
            throw new Error('This tab is not managed by HELIX.')
          }
          await chrome.tabs.update(tabId, { active: true })
          const target = await prepareControlTarget(
            tabId,
            command.request.selector,
            'type',
            command.request.text,
          )
          if (target.kind === 'select') {
            await showControlCursor(tabId, target.position.x, target.position.y)
            await helixBrowserDebugger.runAction(
              chrome.debugger,
              tabId,
              'select',
              { ...target.position, optionIndex: target.optionIndex },
            )
            const verification = await sendPageMessage(tabId, {
              type: 'HELIX_BROWSER_CONTROL',
              action: 'verify_select_value',
              selector: command.request.selector,
            })
            if (!verification?.ok || verification.value !== target.value) {
              throw new Error('The dropdown did not confirm the requested option. Verify its current value before retrying.')
            }
          } else {
            await showControlCursor(tabId, target.position.x, target.position.y)
            await helixBrowserDebugger.runAction(
              chrome.debugger,
              tabId,
              'click',
              target.position,
            )
            const { os } = await chrome.runtime.getPlatformInfo()
            await helixBrowserDebugger.runAction(
              chrome.debugger,
              tabId,
              'type',
              {
                text: command.request.text,
                selectAllKey: os === 'mac' ? 'Meta' : 'Control',
              },
            )
            const verification = await sendPageMessage(tabId, {
              type: 'HELIX_BROWSER_CONTROL',
              action: 'verify_type',
              selector: command.request.selector,
              text: command.request.text,
            })
            if (!verification?.ok) {
              throw new Error(verification?.error || 'The selected field did not confirm the requested text.')
            }
          }
          if (command.request.submit === true) {
            await helixBrowserDebugger.runAction(
              chrome.debugger,
              tabId,
              'press_key',
              { key: 'Enter' },
            )
          }
          result = { ok: true, result: { typed: true } }
        } else if ([
          'move_mouse', 'click_at', 'double_click_at', 'drag', 'scroll',
          'scroll_at', 'press_key',
        ].includes(command.request.action)) {
          const tabId = Number(command.request.session_id)
          if (!Number.isSafeInteger(tabId) || !await isManagedTab(tabId)) {
            throw new Error('This tab is not managed by HELIX.')
          }
          let action = command.request.action
          let input = { ...command.request }
          if (action === 'double_click_at') action = 'double_click'
          let viewport
          try {
            viewport = await sendPageMessage(tabId, {
              type: 'HELIX_GET_VIEWPORT',
            })
          } catch (error) {
            // A page can finish navigation between the snapshot and the
            // action. The debugger action is still valid; do not turn a
            // missing content script into a stuck browser task.
            const tab = await chrome.tabs.get(tabId)
            viewport = {
              width: Number(tab.width) || 1280,
              height: Number(tab.height) || 720,
            }
            console.warn('[HELIX] viewport unavailable; using tab bounds', error)
          }
          if (action === 'scroll' || action === 'scroll_at') {
            const x = action === 'scroll_at'
              ? command.request.x
              : Math.floor(viewport.width / 2)
            const y = action === 'scroll_at'
              ? command.request.y
              : Math.floor(viewport.height / 2)
            const amount = Math.abs(command.request.amount || 600)
            input = {
              x,
              y,
              deltaX: command.request.direction === 'right'
                ? amount
                : command.request.direction === 'left' ? -amount : 0,
              deltaY: command.request.direction === 'down'
                ? amount
                : command.request.direction === 'up' ? -amount : 0,
            }
            action = 'scroll'
          }
          const points = action === 'drag'
            ? [[input.x, input.y], [input.end_x, input.end_y]]
            : action === 'move_mouse' || action === 'click_at' || action === 'double_click'
              ? [[input.x, input.y]]
              : action === 'scroll'
                ? [[input.x, input.y]]
                : []
          if (points.some(([x, y]) =>
            !Number.isInteger(x) || !Number.isInteger(y)
            || x < 0 || y < 0
            || x >= viewport.width || y >= viewport.height
          )) {
            throw new Error('The requested point is outside the browser page viewport.')
          }
          if (action === 'move_mouse' || action === 'click_at') {
            input.button = command.request.button || 'left'
          }
          if (action === 'double_click') input.button = command.request.button || 'left'
          if (action === 'drag') input.button = command.request.button || 'left'
          await chrome.tabs.update(tabId, { active: true })
          if (action !== 'press_key') {
            try {
              await showControlCursor(tabId, input.x, input.y)
            } catch (error) {
              console.warn('[HELIX] control cursor unavailable; continuing action', error)
            }
          }
          await helixBrowserDebugger.runAction(
            chrome.debugger,
            tabId,
            action,
            input,
          )
          result = { ok: true, result: { completed: true } }
        } else if (command.request.action === 'screenshot') {
          const tabId = Number(command.request.session_id)
          if (!Number.isSafeInteger(tabId) || !await isSelectedManagedTab(tabId)) {
            throw new Error('The selected HELIX tab is inactive; its page content was not read.')
          }
          const screenshot = await helixBrowserDebugger.runAction(
            chrome.debugger,
            tabId,
            'screenshot',
          )
          result = { ok: true, result: screenshot }
        } else if (command.request.action === 'go_back' || command.request.action === 'refresh') {
          const tabId = Number(command.request.session_id)
          if (!Number.isSafeInteger(tabId) || !await isManagedTab(tabId)) {
            throw new Error('This tab is not managed by HELIX.')
          }
          await runAndWaitForTabComplete(tabId, () => (
            command.request.action === 'go_back'
              ? chrome.tabs.goBack(tabId)
              : chrome.tabs.reload(tabId)
          ))
          await requestManagedTabSnapshot(tabId)
          result = { ok: true, result: { session_id: String(tabId) } }
        } else {
          throw new Error(`Unsupported browser command: ${command.request.action}`)
        }
        if (
          result.ok === true
          && !['open_session', 'navigate', 'go_back', 'refresh', 'close', 'screenshot'].includes(command.request.action)
        ) {
          const verification = await waitForStablePage(Number(command.request.session_id), tabTracker)
          result.result = {
            ...(result.result && typeof result.result === 'object' ? result.result : {}),
            ...verification,
          }
        }
      } catch (error) {
        result = { ok: false, error: error instanceof Error ? error.message : String(error) }
      } finally {
        tabTracker?.stop()
      }
      await fetch(`http://127.0.0.1:${HELIX_PORT}/commands/${command.id}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify(result),
      })
      commandsHandled += 1
    }
    if (body.commands?.length > 0) pollAgain = true
  } catch {
    // The desktop agent may be stopped; retry on the next alarm.
  } finally {
    pollingCommands = false
    if (pollAgain) {
      pollAgain = false
      void pollCommands()
    } else if (commandsHandled > 0) {
      // The agent normally enqueues the follow-up command (snapshot,
      // screenshot) right after receiving this result. Poll briefly instead of
      // waiting for the 30 s alarm.
      void pollForFollowUpCommand()
    }
  }
}

async function pollForFollowUpCommand(attempt = 0) {
  if (attempt >= 8) return
  await new Promise((resolve) => setTimeout(resolve, 350))
  if (pollingCommands) return
  const handledBefore = commandsHandled
  await pollCommands()
  if (commandsHandled === handledBefore) {
    void pollForFollowUpCommand(attempt + 1)
  }
}

async function refreshForegroundPageContext() {
  const [selectedTab] = await chrome.tabs.query({
    active: true,
    lastFocusedWindow: true,
  })
  if (typeof selectedTab?.id === 'number' && await isSelectedManagedTab(selectedTab.id)) {
    await requestManagedTabSnapshot(selectedTab.id)
  } else {
    await clearPublishedSnapshot()
  }
}

chrome.runtime.onMessage.addListener((message, sender) => {
  if (message?.type !== 'HELIX_PAGE_SNAPSHOT' || typeof sender.tab?.id !== 'number') return
  void (async () => {
    try {
      if (!await isSelectedManagedTab(sender.tab.id) || !await clearPendingSnapshot()) return
      await publishSnapshot(message.snapshot, sender.tab.id)
      await pollCommands()
    } catch (error) {
      console.warn(
        `[HELIX] Could not process a selected-page update: ${error instanceof Error ? error.message : String(error)}`,
      )
    }
  })()
})

chrome.tabs.onActivated.addListener(() => {
  void refreshForegroundPageContext().catch((error) => {
    console.warn(
      `[HELIX] Could not refresh the active browser page: ${error instanceof Error ? error.message : String(error)}`,
    )
  })
})

chrome.windows.onFocusChanged.addListener((windowId) => {
  const refresh = windowId === chrome.windows.WINDOW_ID_NONE
    ? clearPublishedSnapshot()
    : refreshForegroundPageContext()
  void refresh.catch((error) => {
    console.warn(
      `[HELIX] Could not refresh the focused browser window: ${error instanceof Error ? error.message : String(error)}`,
    )
  })
})

chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  const shouldClear = tab.active
    && (changeInfo.status === 'loading' || typeof changeInfo.url === 'string')
  const shouldRefresh = tab.active
    && (
      changeInfo.status === 'complete'
      || helixSiteMatching.shouldRefreshAfterUrlChange(changeInfo, tab)
    )
  if (!shouldClear && !shouldRefresh) return

  void (async () => {
    if (!await isManagedTab(tabId)) {
      if (shouldRefresh) await clearPublishedSnapshot()
      return
    }
    if (shouldClear) await clearPublishedSnapshot()
    if (shouldRefresh) await requestManagedTabSnapshot(tabId)
  })().catch((error) => {
    console.warn(
      `[HELIX] Could not refresh the active browser page after a URL change: ${error instanceof Error ? error.message : String(error)}`,
    )
  })

  if (changeInfo.status === 'complete' && tab.active) void pollCommands()
})

async function refreshManagedTabAfterSameDocumentNavigation(tabId) {
  if (!await isManagedTab(tabId)) return
  if (!await isSelectedManagedTab(tabId)) return
  await clearPublishedSnapshot()
  await requestManagedTabSnapshot(tabId)
}

chrome.webNavigation.onHistoryStateUpdated.addListener((details) => {
  if (!helixSiteMatching.shouldRefreshAfterSameDocumentNavigation(details)) return
  void refreshManagedTabAfterSameDocumentNavigation(details.tabId).catch((error) => {
    console.warn(
      `[HELIX] Could not refresh the active browser page after a same-document navigation: ${error instanceof Error ? error.message : String(error)}`,
    )
  })
})

chrome.webNavigation.onReferenceFragmentUpdated.addListener((details) => {
  if (!helixSiteMatching.shouldRefreshAfterSameDocumentNavigation(details)) return
  void refreshManagedTabAfterSameDocumentNavigation(details.tabId).catch((error) => {
    console.warn(
      `[HELIX] Could not refresh the active browser page after a fragment navigation: ${error instanceof Error ? error.message : String(error)}`,
    )
  })
})

chrome.tabs.onRemoved.addListener((tabId) => {
  void unregisterManagedTab(tabId).catch((error) => {
    console.warn(
      `[HELIX] Could not clear the closed browser tab: ${error instanceof Error ? error.message : String(error)}`,
    )
  })
})

chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name !== COMMAND_POLL_ALARM) return
  void refreshForegroundPageContext().catch((error) => {
    console.warn(
      `[HELIX] Could not refresh the active browser snapshot: ${error instanceof Error ? error.message : String(error)}`,
    )
  })
  void pollCommands()
})

chrome.runtime.onInstalled.addListener(() => {
  chrome.alarms.create(COMMAND_POLL_ALARM, { periodInMinutes: 0.5 })
  void restoreManagedTabOnStartup().catch((error) => {
    console.warn(
      `[HELIX] Could not restore the managed browser tab after the extension was installed or reloaded: ${error instanceof Error ? error.message : String(error)}`,
    )
  })
})

chrome.runtime.onStartup.addListener(async () => {
  chrome.alarms.create(COMMAND_POLL_ALARM, { periodInMinutes: 0.5 })
  void restoreManagedTabOnStartup().catch((error) => {
    console.warn(
      `[HELIX] Could not restore the managed browser tab after startup: ${error instanceof Error ? error.message : String(error)}`,
    )
  })
  void pollCommands()
})

chrome.runtime.onMessage.addListener((message) => {
  if (message?.type === 'HELIX_POLL_BROWSER_COMMANDS') void pollCommands()
})
