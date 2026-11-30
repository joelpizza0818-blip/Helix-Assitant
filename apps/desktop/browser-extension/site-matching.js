;(() => {
  function isWithinSite(input, siteKey) {
    let url
    let site
    try {
      url = new URL(input)
      site = new URL(siteKey)
    } catch {
      return false
    }

    return url.protocol === site.protocol
      && (
        url.hostname === site.hostname
        || url.hostname.endsWith(`.${site.hostname}`)
      )
  }

  function hasSameOrigin(left, right) {
    try {
      return new URL(left).origin === new URL(right).origin
    } catch {
      return false
    }
  }

  function findActiveHttpTab(tabs) {
    return tabs.find((tab) => {
      if (tab?.active !== true || !Number.isSafeInteger(tab.id) || tab.id < 0) return false
      try {
        return ['http:', 'https:'].includes(new URL(tab.url).protocol)
      } catch {
        return false
      }
    }) ?? null
  }

  function shouldRefreshAfterUrlChange(changeInfo, tab) {
    return typeof changeInfo?.url === 'string'
      && changeInfo.url.length > 0
      && changeInfo.status !== 'loading'
      && tab?.active === true
      && tab.status === 'complete'
  }

  function shouldRefreshAfterSameDocumentNavigation(details) {
    if (
      details?.frameId !== 0
      || !Number.isSafeInteger(details.tabId)
      || details.tabId < 0
      || typeof details.url !== 'string'
    ) return false
    try {
      return ['http:', 'https:'].includes(new URL(details.url).protocol)
    } catch {
      return false
    }
  }

  function findMatchingTab(tabs, targetUrl, siteKey) {
    if (!isWithinSite(targetUrl, siteKey)) return null
    const targetHostname = new URL(targetUrl).hostname

    return tabs
      .filter((tab) => typeof tab.url === 'string' && typeof tab.id === 'number')
      .filter((tab) => isWithinSite(tab.url, siteKey))
      .sort((left, right) => {
        const leftExactHost = new URL(left.url).hostname === targetHostname
        const rightExactHost = new URL(right.url).hostname === targetHostname
        return Number(rightExactHost) - Number(leftExactHost)
          || Number(right.active) - Number(left.active)
          || (right.lastAccessed || 0) - (left.lastAccessed || 0)
      })[0] ?? null
  }

  const siteMatching = Object.freeze({
    findActiveHttpTab,
    findMatchingTab,
    hasSameOrigin,
    shouldRefreshAfterSameDocumentNavigation,
    shouldRefreshAfterUrlChange,
  })
  globalThis.helixSiteMatching = siteMatching
  if (typeof module !== 'undefined') module.exports = siteMatching
})()
