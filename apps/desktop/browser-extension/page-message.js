/*
 * Extension -> content-script messaging contract.
 *
 * A newly created tab can become "complete" before its content script is
 * attached. Chrome reports that with opaque errors (observed in production as
 * "No matching signature"), which previously made the Companion mark a tab as
 * managed while no page snapshot existed. Retry once after an explicit
 * injection and surface a diagnostic when the page script is still missing.
 */
const HELIX_PAGE_MESSAGE_RETRY_ERRORS = [
  'receiving end does not exist',
  'could not establish connection',
  'message port closed before a response',
  'no matching signature',
  'invalid message signature',
]

// Keep the implementation private to the helper file. The MV3 service worker
// loads this file with importScripts(), so top-level lexical names share the
// worker scope and can collide with background.js declarations.
async function sendPageMessageImpl(
  chromeApi,
  tabId,
  message,
  { injectContentScript = true, contentScriptFile = 'content.js' } = {},
) {
  try {
    return await chromeApi.tabs.sendMessage(tabId, message)
  } catch (error) {
    const detail = error instanceof Error ? error.message : String(error)
    const shouldInject = injectContentScript
      && HELIX_PAGE_MESSAGE_RETRY_ERRORS.some((fragment) => detail.toLowerCase().includes(fragment))
    if (!shouldInject || typeof chromeApi.scripting?.executeScript !== 'function') throw error
    try {
      await chromeApi.scripting.executeScript({
        target: { tabId },
        files: [contentScriptFile],
      })
    } catch (injectError) {
      const injectionDetail = injectError instanceof Error
        ? injectError.message
        : String(injectError)
      throw new Error(
        `The HELIX page script is unavailable in this tab (${detail}); injection failed: ${injectionDetail}`,
      )
    }
    return await chromeApi.tabs.sendMessage(tabId, message)
  }
}

const api = { sendPageMessage: sendPageMessageImpl, HELIX_PAGE_MESSAGE_RETRY_ERRORS }
globalThis.helixPageMessage = api
if (typeof module !== 'undefined' && module.exports) module.exports = api
