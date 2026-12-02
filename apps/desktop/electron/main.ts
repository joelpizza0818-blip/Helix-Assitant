import {
  app,
  BrowserWindow,
  Tray,
  Menu,
  nativeImage,
  ipcMain,
  screen,
  shell,
  Notification,
  dialog,
  globalShortcut,
  clipboard,
  session,
  systemPreferences,
  safeStorage,
} from 'electron'
import { autoUpdater } from 'electron-updater'
import path from 'path'
import fs from 'fs'
import { randomBytes } from 'crypto'
import { pathToFileURL } from 'url'
import { PythonManager } from './python-manager'
import { IPCBridge } from './ipc'
import { TrayManager } from './tray'
import { BrowserExtensionBridge } from './browser-extension-bridge'
import { ClipboardHistory } from './clipboard-history'
import { MobileRelayClient, type PairedMobileDevice } from './mobile-relay-client'
import {
  CapabilityManager,
  type CapabilityPackManifest,
  type InstallationProfile,
} from './capability-manager'
import { readCapabilityConfig } from './capability-config'
import { migrateUserData, resolveHelixStoragePaths } from './storage-paths'
import {
  isSupportedMediaRequest,
  isSupportedMediaType,
  isTrustedRendererRequest,
} from './media-permissions'
import {
  buildCardUpdateScript,
  buildComputerCardHtml,
  buildComputerOverlayHtml,
  buildCursorUpdateScript as buildComputerCursorUpdateScript,
  buildFrameUpdateScript,
  cursorSizeForScale,
  cursorStateFromDesktopAction,
  displayForLogicalPoint,
  isValidPoint,
  isValidRect,
  logicalPointFromDesktopCursor,
  logicalRectFromDesktopHighlight,
  matchDisplayForScreenBounds,
  parseCursorPayload,
  parseDesktopCursorPayload,
  parseFramePayload,
  pointToDisplay,
  rectToDisplay,
  type Point,
} from './computer-use-overlay'
import { executeSandboxScript } from './sandbox-runner'

const isDev = process.env.NODE_ENV === 'development' || !app.isPackaged
const checkoutName = isDev
  ? path.basename(path.resolve(app.getAppPath(), '..', '..'))
  : null
const previousUserDataPath = checkoutName
  ? path.join(app.getPath('appData'), `@helix-desktop-dev-${checkoutName}`)
  : app.getPath('userData')
const storagePaths = resolveHelixStoragePaths(
  app.getPath('desktop'),
  process.env.HELIX_STORAGE_DIR,
)
process.env.HELIX_STORAGE_DIR = storagePaths.root
process.env.TEMP = storagePaths.temp
process.env.TMP = storagePaths.temp
process.env.TMPDIR = storagePaths.temp
process.env.HF_HOME = path.join(storagePaths.cache, 'huggingface')
process.env.HUGGINGFACE_HUB_CACHE = path.join(storagePaths.cache, 'huggingface', 'hub')
process.env.TORCH_HOME = path.join(storagePaths.cache, 'torch')
process.env.XDG_CACHE_HOME = storagePaths.cache
for (const directory of [
  storagePaths.root,
  storagePaths.cache,
  path.join(storagePaths.cache, 'electron'),
  storagePaths.logs,
  storagePaths.temp,
]) {
  fs.mkdirSync(directory, { recursive: true })
}
if (!migrateUserData(previousUserDataPath, storagePaths.appData)) {
  fs.mkdirSync(storagePaths.appData, { recursive: true })
}
app.setPath('userData', storagePaths.appData)
app.setPath('cache', path.join(storagePaths.cache, 'electron'))
const rendererPort = Number(process.env.HELIX_RENDERER_PORT || 5173)
const RENDERER_URL = isDev
  ? `http://127.0.0.1:${rendererPort}`
  : pathToFileURL(path.join(__dirname, '../dist/index.html')).toString()
const DEFAULT_WS_PORT = parseInt(process.env.AGENT_WS_PORT || '8765', 10)
const UPDATE_POLICY_URL = 'https://zqjktbpymrfjmggjmbfp.supabase.co/functions/v1/installer-updates/policy.json'
let wsPort = DEFAULT_WS_PORT

const APP_ICON_PATH = path.join(
  __dirname,
  process.platform === 'win32' ? '../assets/icon.ico' : '../assets/icon.png',
)
const SMOKE_TEST = process.env.HELIX_SMOKE_TEST === '1'

let floatingWindow: BrowserWindow | null = null
let toolboxWindow: BrowserWindow | null = null
let confirmationWindow: BrowserWindow | null = null
let agentsWindow: BrowserWindow | null = null
let orchestrationWindow: BrowserWindow | null = null
let desktopControlIndicatorWindow: BrowserWindow | null = null
let codePreviewWindow: BrowserWindow | null = null
let computerRuntimeOverlayWindows: BrowserWindow[] = []
let computerRuntimeCardWindow: BrowserWindow | null = null
let computerRuntimeOverlayReady = false
let computerRuntimeCardReady = false
let computerRuntimeCursor: ReturnType<typeof parseCursorPayload> = null
let computerRuntimeCursorState = 'idle'
let computerRuntimeFrame: ReturnType<typeof parseFramePayload> = null
let computerRuntimeCardText = 'ESC para salir'
// Durante una sesión de Computer Use las ventanas de HELIX se ocultan para que
// solo se vea el escritorio real y el overlay naranja. Se guarda qué ventanas
// estaban visibles para restaurarlas al detener la sesión.
let computerUseUiHidden = false
let computerUseVisibleWindows: BrowserWindow[] = []
let trayManager: TrayManager | null = null
let pythonManager: PythonManager | null = null
let ipcBridge: IPCBridge | null = null
let browserExtensionBridge: BrowserExtensionBridge | null = null
let clipboardHistory: ClipboardHistory | null = null
let mobileRelayClient: MobileRelayClient | null = null
let capabilityManager: CapabilityManager | null = null
let updaterCheckInProgress = false
let updateDownloaded = false
let isQuitting = false
let shutdownComplete = false
let adminAuthenticated = false
let pendingOAuthCallback: string | null = null
let emergencyStopShortcut = 'Control+Shift+Escape'
let emergencyStopShortcutAvailable = false
let activeDesktopTaskId: string | null = null

function escapeHtml(value: string): string {
  return value.replace(/[&<>"']/g, (character) => {
    switch (character) {
      case '&': return '&amp;'
      case '<': return '&lt;'
      case '>': return '&gt;'
      case '"': return '&quot;'
      case "'": return '&#39;'
      default: return character
    }
  })
}

function setDesktopControlIndicator(active: boolean): void {
  if (!active) {
    if (desktopControlIndicatorWindow && !desktopControlIndicatorWindow.isDestroyed()) {
      desktopControlIndicatorWindow.close()
    }
    desktopControlIndicatorWindow = null
    return
  }

  if (desktopControlIndicatorWindow && !desktopControlIndicatorWindow.isDestroyed()) {
    return
  }

  const { workArea } = screen.getPrimaryDisplay()
  const width = 340
  const height = 48
  const indicator = new BrowserWindow({
    width,
    height,
    x: workArea.x + workArea.width - width - 18,
    y: workArea.y + workArea.height - height - 18,
    frame: false,
    transparent: true,
    resizable: false,
    movable: false,
    focusable: false,
    skipTaskbar: true,
    alwaysOnTop: true,
    show: false,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  })
  desktopControlIndicatorWindow = indicator
  indicator.setVisibleOnAllWorkspaces(true)
  indicator.setAlwaysOnTop(true, 'floating')
  indicator.setIgnoreMouseEvents(true)
  indicator.on('closed', () => {
    if (desktopControlIndicatorWindow === indicator) {
      desktopControlIndicatorWindow = null
    }
  })

  const html = `<!doctype html><meta charset="utf-8"><style>
    *{box-sizing:border-box}body{margin:0;font:13px Segoe UI, sans-serif;color:#fff}
    .banner{height:48px;display:flex;align-items:center;gap:10px;padding:0 14px;
      border:1px solid #ee6018;border-radius:8px;background:rgba(29,26,24,.97);
      box-shadow:0 4px 18px rgba(0,0,0,.38)}
    .dot{width:9px;height:9px;border-radius:50%;background:#ee6018;
      box-shadow:0 0 8px #ee6018;flex:none}
    .text{font-weight:600}.hint{margin-left:auto;color:#eee;font-size:11px}
  </style><div class="banner"><span class="dot"></span>
    <span class="text">HELIX controla el escritorio</span>
    <span class="hint">${emergencyStopShortcutAvailable
      ? `Detener: ${escapeHtml(emergencyStopShortcut)}`
      : 'Atajo de emergencia no disponible'}</span></div>`
  void indicator.loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(html)}`)
    .then(() => indicator.showInactive())
    .catch((error: unknown) => {
      console.error('[Main] Could not display desktop-control indicator:', error)
      if (desktopControlIndicatorWindow === indicator) {
        desktopControlIndicatorWindow = null
      }
      if (!indicator.isDestroyed()) indicator.close()
    })
}

function ensureComputerRuntimeOverlay(): void {
  if (computerRuntimeOverlayWindows.length > 0) return
  const displays = screen.getAllDisplays()
  for (const display of displays) {
    const overlay = new BrowserWindow({
      x: display.bounds.x,
      y: display.bounds.y,
      width: Math.max(1, display.bounds.width),
      height: Math.max(1, display.bounds.height),
      frame: false,
      transparent: true,
      backgroundColor: '#00000000',
      resizable: false,
      movable: false,
      minimizable: false,
      maximizable: false,
      fullscreenable: false,
      focusable: false,
      skipTaskbar: true,
      hasShadow: false,
      alwaysOnTop: true,
      enableLargerThanScreen: true,
      show: false,
      title: 'HELIX Computer Use overlay',
      webPreferences: {
        contextIsolation: true,
        nodeIntegration: false,
        sandbox: true,
        backgroundThrottling: false,
      },
    })
    overlay.setAlwaysOnTop(true, 'screen-saver')
    overlay.setIgnoreMouseEvents(true)
    overlay.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true })
    overlay.setMenuBarVisibility(false)
    overlay.on('closed', () => {
      computerRuntimeOverlayWindows = computerRuntimeOverlayWindows.filter(
        (window) => window !== overlay,
      )
      computerRuntimeOverlayReady = false
    })
    void overlay
      .loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(buildComputerOverlayHtml())}`)
      .then(() => {
        if (overlay.isDestroyed()) return
        applyComputerRuntimeStateToDisplay(display, overlay)
        overlay.showInactive()
      })
      .catch((error: unknown) => {
        console.error('[Main] Could not load Computer Use overlay:', error)
        if (!overlay.isDestroyed()) overlay.close()
      })
    computerRuntimeOverlayWindows.push(overlay)
  }
  computerRuntimeOverlayReady = true
}

function applyComputerRuntimeStateToDisplay(
  display: Electron.Display,
  overlay: BrowserWindow,
): void {
  if (overlay.isDestroyed() || !computerRuntimeOverlayReady) return
  const cursor = computerRuntimeCursor
  const script: string[] = []
  if (cursor) {
    const globalPoint: Point | null = cursor.logical ?? null
    if (globalPoint && isValidPoint(globalPoint)) {
      const local = pointToDisplay(globalPoint, display)
      const inside = local.x >= -20 && local.y >= -20
        && local.x <= display.bounds.width + 20
        && local.y <= display.bounds.height + 20
      if (inside) {
        script.push(buildComputerCursorUpdateScript(
          local,
          cursor.released ? 'release' : computerRuntimeCursorState,
          cursorSizeForScale(display.scaleFactor),
        ))
      } else {
        script.push('if (window.__helixComputerOverlay) window.__helixComputerOverlay.hideCursor();')
      }
    }
  } else {
    script.push('if (window.__helixComputerOverlay) window.__helixComputerOverlay.hideCursor();')
  }
  const frame = computerRuntimeFrame
  if (frame?.visible && frame.logical && isValidRect(frame.logical)) {
    const localFrame = rectToDisplay(frame.logical, display)
    script.push(buildFrameUpdateScript(localFrame, frame.warning ?? ''))
  } else {
    script.push(buildFrameUpdateScript(null, ''))
  }
  void overlay.webContents.executeJavaScript(script.join('\n'), true).catch(() => undefined)
  if (!overlay.isVisible()) overlay.showInactive()
}

function applyComputerRuntimeState(): void {
  if (!computerRuntimeOverlayReady) return
  const windows = screen.getAllDisplays()
  computerRuntimeOverlayWindows.forEach((overlay, index) => {
    const display = windows[index]
    if (display) applyComputerRuntimeStateToDisplay(display, overlay)
  })
}

/**
 * El primer evento puede llegar antes de que `loadURL` resuelva y el DOM del
 * overlay exista. Reaplicar el estado tras la carga evita que el primer cursor
 * o frame se pinte en el vacío y que la interfaz parezca no aparecer.
 */
function scheduleComputerRuntimeOverlayPaint(): void {
  setTimeout(() => applyComputerRuntimeState(), 80)
  setTimeout(() => applyComputerRuntimeState(), 250)
}

function ensureComputerRuntimeCard(display?: Electron.Display): void {
  const target = display ?? screen.getPrimaryDisplay()
  const work = target.workArea
  const width = 210
  const height = 40
  if (!computerRuntimeCardWindow || computerRuntimeCardWindow.isDestroyed()) {
    const card = new BrowserWindow({
      x: work.x + Math.max(0, work.width - width - 18),
      y: work.y + 18,
      width,
      height,
      frame: false,
      transparent: true,
      backgroundColor: '#00000000',
      resizable: false,
      movable: false,
      minimizable: false,
      maximizable: false,
      fullscreenable: false,
      focusable: false,
      skipTaskbar: true,
      hasShadow: false,
      alwaysOnTop: true,
      show: false,
      title: 'HELIX Computer Use controls',
      webPreferences: {
        contextIsolation: true,
        nodeIntegration: false,
        sandbox: true,
        backgroundThrottling: false,
      },
    })
    card.setAlwaysOnTop(true, 'screen-saver')
    card.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true })
    card.setIgnoreMouseEvents(false)
    card.webContents.on('will-navigate', (event, url) => {
      if (!url.startsWith('helix-computer-runtime:exit')) return
      event.preventDefault()
      ipcBridge?.sendComputerRuntimeCommand('COMPUTER_RUNTIME_STOP', {
        reason: 'Botón Salir del overlay',
      })
      hideComputerRuntimeOverlay()
    })
    card.on('closed', () => {
      if (computerRuntimeCardWindow === card) {
        computerRuntimeCardWindow = null
        computerRuntimeCardReady = false
      }
    })
    void card
      .loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(buildComputerCardHtml())}`)
      .then(() => {
        if (card.isDestroyed()) return
        computerRuntimeCardReady = true
        void card.webContents
          .executeJavaScript(buildCardUpdateScript(true, computerRuntimeCardText), true)
          .catch(() => undefined)
        card.showInactive()
      })
      .catch((error: unknown) => {
        console.error('[Main] Could not load Computer Use card:', error)
        if (!card.isDestroyed()) card.close()
      })
    computerRuntimeCardWindow = card
  } else if (computerRuntimeCardReady) {
    void computerRuntimeCardWindow.webContents
      .executeJavaScript(buildCardUpdateScript(true, computerRuntimeCardText), true)
      .catch(() => undefined)
    computerRuntimeCardWindow.showInactive()
  }
}

function hideComputerRuntimeOverlay(): void {
  for (const overlay of computerRuntimeOverlayWindows) {
    if (!overlay.isDestroyed()) overlay.close()
  }
  computerRuntimeOverlayWindows = []
  computerRuntimeOverlayReady = false
  if (computerRuntimeCardWindow && !computerRuntimeCardWindow.isDestroyed()) {
    computerRuntimeCardWindow.close()
  }
  computerRuntimeCardWindow = null
  computerRuntimeCardReady = false
  computerRuntimeCursor = null
  computerRuntimeCursorState = 'idle'
  computerRuntimeFrame = null
}

function hideHelixUiForComputerUse(): void {
  if (computerUseUiHidden) return
  const candidates = [
    floatingWindow,
    toolboxWindow,
    confirmationWindow,
    agentsWindow,
    orchestrationWindow,
    desktopControlIndicatorWindow,
    codePreviewWindow,
  ]
  computerUseVisibleWindows = candidates.filter(
    (window): window is BrowserWindow =>
      Boolean(window && !window.isDestroyed() && window.isVisible()),
  )
  for (const window of computerUseVisibleWindows) window.hide()
  computerUseUiHidden = true
}

function restoreHelixUiAfterComputerUse(): void {
  computerUseUiHidden = false
  for (const window of computerUseVisibleWindows) {
    if (window && !window.isDestroyed()) window.show()
  }
  computerUseVisibleWindows = []
}

/**
 * Compatibilidad con los eventos `DESKTOP_CURSOR` que el loop ReAct todavía
 * publica para los backends de escritorio. El overlay nuevo consume coordenadas
 * lógicas globales, así que convertimos el cursor y el resaltado normalizados
 * antes de alimentar el mismo estado que el Computer Use Runtime.
 */
function handleDesktopCursorEvent(payload: Record<string, unknown>): void {
  const legacy = parseDesktopCursorPayload(payload)
  if (!legacy) return
  const display = matchDisplayForScreenBounds(screen.getAllDisplays(), legacy.screenBounds)
    ?? screen.getPrimaryDisplay()
  const state = cursorStateFromDesktopAction(legacy.action, legacy.clicked)
  computerRuntimeCursor = legacy.cursor.visible
    ? {
        logical: logicalPointFromDesktopCursor(legacy, display),
        state,
        display_id: String(display.id),
      }
    : null
  computerRuntimeCursorState = legacy.cursor.visible ? state : 'idle'
  computerRuntimeFrame = legacy.highlight?.visible
    ? {
        visible: true,
        logical: logicalRectFromDesktopHighlight(legacy, display),
        display_id: String(display.id),
        warning: '',
      }
    : null
  ensureComputerRuntimeOverlay()
  applyComputerRuntimeState()
}

function handleComputerRuntimeEvent(payload: Record<string, unknown>): void {
  const kind = typeof payload.kind === 'string' ? payload.kind : ''
  const body = payload.payload && typeof payload.payload === 'object'
    ? payload.payload as Record<string, unknown>
    : {}
  if (kind === 'cursor') {
    const parsed = parseCursorPayload(body)
    if (parsed?.logical) {
      computerRuntimeCursor = parsed
      ensureComputerRuntimeOverlay()
      applyComputerRuntimeState()
      scheduleComputerRuntimeOverlayPaint()
    }
    return
  }
  if (kind === 'pulse') {
    const animation = typeof body.animation === 'string' ? body.animation : ''
    computerRuntimeCursorState = animation || 'idle'
    applyComputerRuntimeState()
    return
  }
  if (kind === 'target') {
    computerRuntimeCursorState = 'target'
    applyComputerRuntimeState()
    return
  }
  if (kind === 'frame') {
    computerRuntimeFrame = parseFramePayload(body)
    ensureComputerRuntimeOverlay()
    applyComputerRuntimeState()
    scheduleComputerRuntimeOverlayPaint()
    return
  }
  if (kind === 'card') {
    if (body.visible === true) {
      computerRuntimeCardText = typeof body.text === 'string'
        ? body.text
        : 'ESC para salir'
      ensureComputerRuntimeCard()
    } else if (computerRuntimeCardWindow && !computerRuntimeCardWindow.isDestroyed()) {
      computerRuntimeCardWindow.close()
      computerRuntimeCardWindow = null
      computerRuntimeCardReady = false
    }
    return
  }
  if (kind === 'warning') {
    const reason = typeof body.reason === 'string' ? body.reason.slice(0, 80) : ''
    if (reason) {
      computerRuntimeCardText = reason
      if (!computerRuntimeCardWindow || computerRuntimeCardWindow.isDestroyed()) {
        ensureComputerRuntimeCard()
      } else if (computerRuntimeCardReady) {
        void computerRuntimeCardWindow.webContents
          .executeJavaScript(buildCardUpdateScript(true, computerRuntimeCardText), true)
          .catch(() => undefined)
        computerRuntimeCardWindow.showInactive()
      }
    }
    return
  }
  if (kind === 'state' || kind === 'status') {
    if (kind === 'status') {
      if (body.event === 'started') {
        hideHelixUiForComputerUse()
      } else if (body.event === 'stopped') {
        hideComputerRuntimeOverlay()
        restoreHelixUiAfterComputerUse()
      }
      // 'cancelled' cancela solo la acción en curso: la sesión sigue activa.
    }
    return
  }
  if (kind === 'action_result') {
    const status = typeof body.status === 'string' ? body.status : ''
    if (status === 'cancelled') computerRuntimeCursorState = 'cancel'
    applyComputerRuntimeState()
  }
}

const MAX_LOG_BUFFER_LINES = 2000
const recentLogBuffer: string[] = []
let logFileStream: fs.WriteStream | null = null

function appendSystemLog(prefix: string, message: string): void {
  const timestamp = new Date().toISOString()
  const formattedLine = `[${timestamp}] ${prefix} ${message}`
  recentLogBuffer.push(formattedLine)
  if (recentLogBuffer.length > MAX_LOG_BUFFER_LINES) {
    recentLogBuffer.shift()
  }
  try {
    if (!logFileStream) {
      const logsDirectory = path.join(app.getPath('userData'), 'logs')
      if (!fs.existsSync(logsDirectory)) {
        fs.mkdirSync(logsDirectory, { recursive: true })
      }
      logFileStream = fs.createWriteStream(path.join(logsDirectory, 'helix.log'), { flags: 'a', encoding: 'utf-8' })
    }
    logFileStream.write(formattedLine + '\n')
  } catch {
    // Ignore logging failures to prevent interrupting main execution
  }
}

function normalizeOAuthCallbackUrl(value: string): string | null {
  let callback: URL
  try {
    callback = new URL(value.trim().replace(/^["']|["']$/g, ''))
  } catch {
    return null
  }
  const callbackPath = callback.pathname.replace(/\/+$/, '')
  const isCallbackRoute = (callback.hostname.toLowerCase() === 'auth' && callbackPath === '/callback')
    || (!callback.hostname && callbackPath === '/auth/callback')
  if (callback.protocol !== 'helix:' || !isCallbackRoute || callback.username || callback.password || callback.port) {
    return null
  }
  return `helix://auth/callback${callback.search}${callback.hash}`
}

function findOAuthCallbackArgument(argumentsList: string[]): string | undefined {
  return argumentsList.find((argument) => normalizeOAuthCallbackUrl(argument) !== null)
}

function sendPendingOAuthCallback(): void {
  if (!pendingOAuthCallback || !toolboxWindow || toolboxWindow.webContents.isLoading()) return
  toolboxWindow.webContents.send('helix:oauth-callback', pendingOAuthCallback)
  pendingOAuthCallback = null
}

function handleOAuthCallbackUrl(value: string): void {
  const callback = normalizeOAuthCallbackUrl(value)
  if (!callback) return
  pendingOAuthCallback = callback
  sendPendingOAuthCallback()
  toolboxWindow?.show()
  toolboxWindow?.focus()
}

async function verifyGithubAdmin(token: string): Promise<boolean> {
  if (!token.trim()) {
    adminAuthenticated = false
    return false
  }

  try {
    const response = await fetch(`${adminApiBaseUrl()}/authorization`, {
      headers: { Authorization: `Bearer ${token}` },
      signal: AbortSignal.timeout(8000),
    })
    if (response.status === 401) {
      adminAuthenticated = false
      return false
    }
    if (!response.ok) {
      throw new Error(`Could not check the admin rank (server returned ${response.status}).`)
    }
    const result: unknown = await response.json()
    if (
      result === null
      || typeof result !== 'object'
      || !('success' in result)
      || result.success !== true
      || !('authenticated' in result)
      || typeof result.authenticated !== 'boolean'
    ) {
      throw new Error('The server returned an invalid admin authorization response.')
    }
    const isAdmin = result.authenticated
    adminAuthenticated = isAdmin
    return isAdmin
  } catch (error) {
    adminAuthenticated = false
    throw error
  }
}

interface AdminBackup { version: string; createdAt: string; currentVersion: string | null }
interface AdminConfig { autoUpdate: boolean; checkIntervalHours: number; channel: 'stable' | 'beta'; publicVersion: string; backups: AdminBackup[] }

function adminConfigPath(): string { return path.join(app.getPath('userData'), 'admin-config.json') }

interface MobilePairingInvitation {
  version: 1 | 2
  host: string
  sshPort: number
  remoteWsPort: number
  token: string
  expiresAt: string
  relayWssUrl?: string
  requiresDeviceApproval?: boolean
}

function mobilePairingPath(): string {
  return path.join(app.getPath('userData'), 'mobile-pairing.json')
}

function mobileRelayConfigPath(): string {
  return path.join(app.getPath('userData'), 'mobile-relay.json')
}

function mobileRelayWorkerConfigPath(): string {
  return path.join(app.getPath('userData'), 'mobile-relay-worker.json')
}

function readMobileRelayUrl(): string {
  const candidates = [
    mobileRelayConfigPath(),
    process.env.HELIX_MOBILE_RELAY_WSS_URL?.trim(),
    // The no-domain launcher writes this only while its tunnel is alive.
    path.resolve(app.getAppPath(), '../..', '.helix-relay-url.json'),
  ]
  for (const candidate of candidates) {
    if (!candidate) continue
    try {
      const raw = candidate.endsWith('.json') ? JSON.parse(fs.readFileSync(candidate, 'utf8')).url : candidate
      if (typeof raw === 'string' && (raw.startsWith('ws://') || raw.startsWith('wss://'))) return raw.trim()
    } catch { /* try the next source */ }
  }
  return ''
}

function saveMobileRelayUrl(value: unknown): string {
  if (typeof value !== 'string') throw new TypeError('Relay URL must be a string.')
  const url = value.trim()
  if (!url) {
    try { fs.rmSync(mobileRelayConfigPath(), { force: true }) } catch { /* best effort */ }
    return ''
  }
  let parsed: URL
  try { parsed = new URL(url) } catch { throw new TypeError('Relay URL is invalid.') }
  if (parsed.protocol !== 'ws:' && parsed.protocol !== 'wss:') {
    throw new TypeError('Relay URL must use ws:// or wss://.')
  }
  fs.writeFileSync(mobileRelayConfigPath(), JSON.stringify({ url }, null, 2), { encoding: 'utf8', mode: 0o600 })
  return url
}

async function createMobilePairing(): Promise<MobilePairingInvitation> {
  if (!pythonManager) throw new Error('The HELIX Desktop agent is not running.')
  if (!mobileRelayClient?.workerApiUrl) {
    throw new Error('Configure and connect the Cloudflare Worker Relay before creating a secure mobile invitation.')
  }
  return mobileRelayClient.createInvitation()
}

function readAdminConfig(): AdminConfig {
  const fallback: AdminConfig = { autoUpdate: true, checkIntervalHours: 24, channel: 'stable', publicVersion: app.getVersion(), backups: [] }
  try {
    const value = JSON.parse(fs.readFileSync(adminConfigPath(), 'utf8'))
    return { ...fallback, ...value, backups: Array.isArray(value.backups) ? value.backups : [] }
  } catch { return fallback }
}
function writeAdminConfig(config: AdminConfig): AdminConfig {
  const safe = { ...config, checkIntervalHours: Math.max(1, Math.min(720, Number(config.checkIntervalHours) || 24)), backups: config.backups.slice(0, 20) }
  fs.mkdirSync(path.dirname(adminConfigPath()), { recursive: true })
  fs.writeFileSync(adminConfigPath(), JSON.stringify(safe, null, 2), 'utf8')
  return safe
}

function adminApiBaseUrl(): string {
  return process.env.HELIX_ADMIN_URL
    || 'https://zqjktbpymrfjmggjmbfp.supabase.co/functions/v1/installer-admin'
}

async function loadAdminConfig(token: string): Promise<AdminConfig & { synced?: boolean; syncError?: string }> {
  const local = readAdminConfig()
  try {
    const response = await fetch(`${adminApiBaseUrl()}/policy`, {
      headers: { Authorization: `Bearer ${token}` },
      signal: AbortSignal.timeout(8000),
    })
    if (!response.ok) {
      return { ...local, synced: false, syncError: `Server rejected admin policy (${response.status}).` }
    }
    const result = await response.json() as { success?: boolean; data?: Record<string, unknown> }
    const data = result.data
    if (
      result.success !== true
      || !data
      || typeof data.publicVersion !== 'string'
      || (data.channel !== 'stable' && data.channel !== 'beta')
      || typeof data.autoUpdate !== 'boolean'
      || typeof data.checkIntervalHours !== 'number'
      || !Array.isArray(data.backups)
    ) {
      return { ...local, synced: false, syncError: 'The server returned an invalid admin policy.' }
    }
    const remote: AdminConfig = {
      publicVersion: data.publicVersion,
      channel: data.channel,
      autoUpdate: data.autoUpdate,
      checkIntervalHours: data.checkIntervalHours,
      backups: data.backups.filter((backup): backup is AdminBackup => (
        backup !== null
        && typeof backup === 'object'
        && 'version' in backup
        && typeof backup.version === 'string'
        && 'createdAt' in backup
        && typeof backup.createdAt === 'string'
      )),
    }
    writeAdminConfig(remote)
    return { ...remote, synced: true }
  } catch (error) {
    return {
      ...local,
      synced: false,
      syncError: error instanceof Error ? error.message : 'Could not load admin policy.',
    }
  }
}

async function publishAdminConfig(config: AdminConfig, token: string): Promise<{ synced: boolean; error?: string }> {
  try {
    const response = await fetch(`${adminApiBaseUrl()}/policy`, {
      method: 'PUT',
      headers: {
        Authorization: `Bearer ${token}`,
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        publicVersion: config.publicVersion || app.getVersion(),
        channel: config.channel,
        autoUpdate: config.autoUpdate,
        checkIntervalHours: config.checkIntervalHours,
      }),
    })
    if (!response.ok) return { synced: false, error: `Server rejected admin policy (${response.status}).` }
    return { synced: true }
  } catch (error) {
    return { synced: false, error: error instanceof Error ? error.message : 'Could not sync admin policy.' }
  }
}

async function publishAdminBackup(backup: AdminBackup, token: string): Promise<{ synced: boolean; error?: string }> {
  try {
    const response = await fetch(`${adminApiBaseUrl()}/backups`, {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${token}`,
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({ version: backup.version, currentVersion: backup.currentVersion }),
    })
    if (!response.ok) return { synced: false, error: `Server rejected backup (${response.status}).` }
    return { synced: true }
  } catch (error) {
    return { synced: false, error: error instanceof Error ? error.message : 'Could not sync backup.' }
  }
}

const gotLock = app.requestSingleInstanceLock()
if (!gotLock) {
  app.quit()
  process.exit(0)
}

app.on('second-instance', (_event, commandLine) => {
  const oauthUrl = findOAuthCallbackArgument(commandLine)
  if (oauthUrl) handleOAuthCallbackUrl(oauthUrl)
  const window = toolboxWindow?.isVisible() ? toolboxWindow : floatingWindow
  if (!window) return
  if (window.isMinimized()) window.restore()
  window.show()
  window.focus()
})

function loadWithRetry(win: BrowserWindow, url: string, maxRetries = 30, intervalMs = 1500) {
  win.loadURL(url).catch(() => {
    if (maxRetries > 0) {
      setTimeout(() => {
        if (!win.isDestroyed()) {
          loadWithRetry(win, url, maxRetries - 1, intervalMs)
        }
      }, intervalMs)
    } else {
      console.error(`[Main] Failed to load ${url} after all retries`)
    }
  })
}

function createFloatingWindow(): BrowserWindow {
  const { width, height } = screen.getPrimaryDisplay().workAreaSize

  const win = new BrowserWindow({
    width: 420,
    height: 640,
    x: width - 440,
    y: height - 660,
    frame: false,
    transparent: true,
    alwaysOnTop: true,
    skipTaskbar: true,
    resizable: false,
    show: false,
    backgroundColor: '#00000000',
    icon: APP_ICON_PATH,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false
    }
  })

  loadWithRetry(win, `${RENDERER_URL}#floating`)

  // Prevent closing — hide instead
  win.on('close', (e) => {
    e.preventDefault()
    win.hide()
  })

  return win
}

function resizeFloatingWindow(
  mode: 'full' | 'suppressed' | 'voice' | 'voice-suppressed',
): void {
  if (!floatingWindow || floatingWindow.isDestroyed()) return

  const bounds = floatingWindow.getBounds()
  const nextWidth =
    mode === 'suppressed'
      ? 620
      : mode === 'voice'
        ? 920
        : mode === 'voice-suppressed'
          ? 300
          : 420
  const nextHeight =
    mode === 'suppressed'
      ? 76
      : mode === 'voice'
        ? 720
        : mode === 'voice-suppressed'
          ? 300
          : 640
  const center = { x: bounds.x + bounds.width / 2, y: bounds.y + bounds.height / 2 }
  const display = screen.getDisplayNearestPoint(center)
  const area = display.workArea
  const width = Math.min(nextWidth, area.width)
  const height = Math.min(nextHeight, area.height)
  const x = Math.max(area.x, Math.min(Math.round(center.x - width / 2), area.x + area.width - width))
  const y = Math.max(area.y, Math.min(Math.round(center.y - height / 2), area.y + area.height - height))
  floatingWindow.setBounds({ x, y, width, height }, true)
}

function createToolboxWindow(): BrowserWindow {
  const win = new BrowserWindow({
    width: 1200,
    height: 800,
    minWidth: 900,
    minHeight: 600,
    frame: true,
    titleBarStyle: 'default',
    show: false,
    backgroundColor: '#101010',
    title: 'HELIX Toolbox',
    icon: APP_ICON_PATH,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false
    }
  })

  win.webContents.on('did-finish-load', () => {
    sendPendingOAuthCallback()
  })
  loadWithRetry(win, `${RENDERER_URL}#toolbox`)
  win.setMenuBarVisibility(false)

  win.on('close', (e) => {
    e.preventDefault()
    win.hide()
  })

  return win
}

function openCodePreviewWindow(html: string, title?: string): void {
  const area = screen.getPrimaryDisplay().workArea
  if (!codePreviewWindow || codePreviewWindow.isDestroyed()) {
    const width = Math.min(1280, Math.floor(area.width * 0.88))
    const height = Math.min(880, Math.floor(area.height * 0.88))
    codePreviewWindow = new BrowserWindow({
      width,
      height,
      x: area.x + Math.floor((area.width - width) / 2),
      y: area.y + Math.floor((area.height - height) / 2),
      title: title || 'HELIX - Visual Code Preview',
      icon: APP_ICON_PATH,
      autoHideMenuBar: true,
      backgroundColor: '#0f172a',
      webPreferences: {
        sandbox: true,
        contextIsolation: true,
        nodeIntegration: false,
      },
    })
    const preview = codePreviewWindow
    preview.on('closed', () => {
      if (codePreviewWindow === preview) {
        codePreviewWindow = null
      }
    })
  }
  const encodedHtml = Buffer.from(html, 'utf-8').toString('base64')
  void codePreviewWindow.loadURL(`data:text/html;charset=utf-8;base64,${encodedHtml}`)
  if (codePreviewWindow.isMinimized()) codePreviewWindow.restore()
  codePreviewWindow.show()
  codePreviewWindow.focus()
}

function createConfirmationWindow(): BrowserWindow {
  const { x, y, width } = screen.getPrimaryDisplay().workArea
  const win = new BrowserWindow({
    width: 400,
    height: 360,
    x: x + width - 416,
    y: y + 16,
    frame: false,
    transparent: true,
    alwaysOnTop: true,
    skipTaskbar: true,
    resizable: false,
    show: false,
    backgroundColor: '#00000000',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
    },
  })
  loadWithRetry(win, `${RENDERER_URL}#confirmation`)
  return win
}

function createAgentsWindow(): BrowserWindow {
  const win = new BrowserWindow({
    width: 1100,
    height: 760,
    minWidth: 760,
    minHeight: 560,
    frame: true,
    titleBarStyle: 'default',
    show: false,
    backgroundColor: '#101010',
    title: 'HELIX Subagents',
    icon: APP_ICON_PATH,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
    },
  })
  loadWithRetry(win, `${RENDERER_URL}#agents`)
  win.setMenuBarVisibility(false)
  win.on('close', (event) => {
    event.preventDefault()
    win.hide()
  })
  return win
}

async function startPythonAgent(): Promise<void> {
  // Pairing invitations never survive a Desktop restart.
  try { fs.rmSync(mobilePairingPath(), { force: true }) } catch { /* best effort */ }
  const agentCandidates = isDev
    ? [
        path.resolve(app.getAppPath(), '..', '..', 'services', 'agent'),
        path.resolve(__dirname, '../../../services/agent'),
        path.resolve(process.cwd(), 'services/agent')
      ]
    : [
        // Keep the package root aligned with the Python import path: the
        // bundled entrypoint imports services.agent.*.
        path.join(process.resourcesPath, 'services', 'agent'),
        // Accept packages produced by older HELIX builds during upgrades.
        path.join(process.resourcesPath, 'agent')
      ]

  const agentDir = agentCandidates.find((candidate) =>
    fs.existsSync(path.join(candidate, 'main.py'))
  )
  if (!agentDir) {
    throw new Error(
      `Python agent main.py not found. Checked:\n${agentCandidates.join('\n')}`
    )
  }

  console.log(`[Main] Desktop app root: ${app.getAppPath()}`)
  console.log(`[Main] Found Python agent at: ${agentDir}`)

  // PyInstaller appends .exe on Windows; Linux and macOS binaries have no
  // extension. Both layouts are accepted so older packages keep working.
  const packagedAgentCandidates = [
    path.join(process.resourcesPath, 'agent-runtime', 'helix-agent', 'helix-agent.exe'),
    path.join(process.resourcesPath, 'agent-runtime', 'helix-agent', 'helix-agent'),
    path.join(process.resourcesPath, 'agent-runtime', 'helix-agent.exe'),
    path.join(process.resourcesPath, 'agent-runtime', 'helix-agent')
  ]
  const packagedAgent = !isDev
    ? packagedAgentCandidates.find((candidate) => fs.existsSync(candidate))
    : undefined

  pythonManager = new PythonManager()

  pythonManager.onStdout((line) => {
    appendSystemLog('[Python]', line)
    console.log(`[Python] ${line}`)
  })

  pythonManager.onStderr((line) => {
    appendSystemLog('[Python:err]', line)
    console.error(`[Python:err] ${line}`)
  })

  pythonManager.onExit((code) => {
    appendSystemLog('[Python]', `Process exited with code: ${code}`)
    console.warn(`[Python] Process exited with code: ${code}`)
    trayManager?.updateStatus('error')
  })

  wsPort = await pythonManager.start(
    agentDir,
    DEFAULT_WS_PORT,
    path.join(app.getPath('userData'), 'settings.json'),
    packagedAgent,
    browserExtensionBridge?.getInfo().token,
    'extension',
  )
  appendSystemLog('[Main]', `Python agent started on port ${wsPort} (packaged: ${Boolean(packagedAgent)})`)
  console.log('[Main] Python agent started')
}


function showToolboxWindow(): void {
  if (computerUseUiHidden) return
  if (!toolboxWindow || toolboxWindow.isDestroyed()) {
    toolboxWindow = createToolboxWindow()
    ipcBridge?.setToolboxWindow(toolboxWindow)
  }
  if (toolboxWindow.isMinimized()) toolboxWindow.restore()
  toolboxWindow.show()
  toolboxWindow.focus()
}

function showAgentsWindow(): void {
  if (computerUseUiHidden) return
  if (!agentsWindow || agentsWindow.isDestroyed()) {
    agentsWindow = createAgentsWindow()
    ipcBridge?.setAgentsWindow(agentsWindow)
  }
  if (agentsWindow.isMinimized()) agentsWindow.restore()
  agentsWindow.show()
  agentsWindow.focus()
}

function createOrchestrationWindow(): BrowserWindow {
  const anchor = floatingWindow && !floatingWindow.isDestroyed()
    ? floatingWindow.getBounds()
    : null
  const fallback = screen.getPrimaryDisplay().workArea
  const area = anchor
    ? screen.getDisplayNearestPoint({ x: anchor.x, y: anchor.y }).workArea
    : fallback
  const width = Math.min(360, area.width)
  const height = Math.min(380, area.height)
  let x = anchor ? anchor.x - width - 12 : area.x + 16
  const y = anchor ? anchor.y + Math.max(0, anchor.height - height) : area.y + 16
  if (x < area.x) {
    x = anchor ? anchor.x + anchor.width + 12 : area.x
  }
  x = Math.max(area.x, Math.min(x, area.x + area.width - width))
  const boundedY = Math.max(area.y, Math.min(y, area.y + area.height - height))

  const win = new BrowserWindow({
    width,
    height,
    x,
    y: boundedY,
    frame: false,
    transparent: true,
    alwaysOnTop: true,
    skipTaskbar: true,
    resizable: false,
    show: false,
    backgroundColor: '#00000000',
    icon: APP_ICON_PATH,
    title: 'HELIX Orchestration Graph',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
    },
  })
  loadWithRetry(win, `${RENDERER_URL}#orchestration`)
  win.on('closed', () => {
    if (orchestrationWindow === win) orchestrationWindow = null
    ipcBridge?.setOrchestrationWindow(null)
  })
  return win
}

const activeOrchestrationAgents = new Set<string>()
let orchestrationAutoOpened = false
let orchestrationAutoCloseTimer: ReturnType<typeof setTimeout> | null = null

function clearOrchestrationAutoCloseTimer(): void {
  if (orchestrationAutoCloseTimer !== null) {
    clearTimeout(orchestrationAutoCloseTimer)
    orchestrationAutoCloseTimer = null
  }
}

function scheduleOrchestrationAutoClose(): void {
  if (!orchestrationAutoOpened || activeOrchestrationAgents.size > 0) return
  clearOrchestrationAutoCloseTimer()
  orchestrationAutoCloseTimer = setTimeout(() => {
    orchestrationAutoCloseTimer = null
    if (orchestrationAutoOpened && activeOrchestrationAgents.size === 0) {
      orchestrationAutoOpened = false
      closeOrchestrationWindow()
    }
  }, 1200)
}

function closeOrchestrationWindow(): void {
  clearOrchestrationAutoCloseTimer()
  orchestrationAutoOpened = false
  if (orchestrationWindow && !orchestrationWindow.isDestroyed()) {
    const windowToClose = orchestrationWindow
    orchestrationWindow = null
    windowToClose.destroy()
  }
}

function showOrchestrationWindow(options: { focus?: boolean; autoOpened?: boolean } = {}): void {
  if (computerUseUiHidden) return
  clearOrchestrationAutoCloseTimer()
  const wasVisible = Boolean(
    orchestrationWindow && !orchestrationWindow.isDestroyed() && orchestrationWindow.isVisible()
  )
  if (options.autoOpened) {
    if (!wasVisible) {
      orchestrationAutoOpened = true
    }
  } else {
    orchestrationAutoOpened = false
  }
  if (!orchestrationWindow || orchestrationWindow.isDestroyed()) {
    orchestrationWindow = createOrchestrationWindow()
    ipcBridge?.setOrchestrationWindow(orchestrationWindow)
  }
  if (orchestrationWindow.isMinimized()) orchestrationWindow.restore()
  if (options.focus) {
    orchestrationWindow.show()
    orchestrationWindow.focus()
  } else {
    orchestrationWindow.showInactive()
  }
}

function toggleOrchestrationWindow(): void {
  if (
    orchestrationWindow
    && !orchestrationWindow.isDestroyed()
    && orchestrationWindow.isVisible()
  ) {
    closeOrchestrationWindow()
    return
  }
  showOrchestrationWindow({ focus: true })
}

function showFloatingWindow(): void {
  if (computerUseUiHidden) return
  if (!floatingWindow || floatingWindow.isDestroyed()) {
    floatingWindow = createFloatingWindow()
    ipcBridge?.setMainWindow(floatingWindow)
  }
  if (floatingWindow.isMinimized()) floatingWindow.restore()
  floatingWindow.show()
  floatingWindow.focus()
}

function setupIPC(): void {
  if (!floatingWindow || !toolboxWindow || !confirmationWindow || !agentsWindow) return

  ipcBridge = new IPCBridge()
  ipcBridge.onSettingsApplied(applyDesktopSettings)
  ipcBridge.onAgentEvent((message) => {
    if (message.type === 'computer_runtime') {
      handleComputerRuntimeEvent(message.payload as Record<string, unknown>)
    }
    if (message.type === 'desktop_cursor') {
      handleDesktopCursorEvent(message.payload as Record<string, unknown>)
    }
    if (message.type === 'desktop_control_status') {
      // Computer Use ahora controla el escritorio real mediante el runtime;
      // no se abre ningún preview ni se captura una ventana aislada.
      const active = message.payload.active === true
      if (active) {
        setDesktopControlIndicator(true)
      } else if (
        !message.payload.task_id
        || message.payload.task_id === activeDesktopTaskId
      ) {
        setDesktopControlIndicator(false)
      }
    }
    if (
      message.type === 'task_update'
      && typeof message.payload.id === 'string'
      && ['completed', 'failed', 'cancelled'].includes(String(message.payload.status))
    ) {
      if (message.payload.id === activeDesktopTaskId) {
        activeDesktopTaskId = null
        setDesktopControlIndicator(false)
      }
      if (orchestrationAutoOpened) {
        activeOrchestrationAgents.clear()
        scheduleOrchestrationAutoClose()
      }
    }
    if (message.type === 'agent_update') {
      const eventType = String(message.payload.event_type ?? '')
      const agentId = typeof message.payload.agent_id === 'string'
        ? message.payload.agent_id
        : (typeof message.payload.id === 'string' ? message.payload.id : '')
      const status = String(message.payload.status ?? '').toLowerCase()
      if (
        eventType === 'SUBAGENT_SPAWNED'
        || eventType === 'AGENT_STARTED'
        || (eventType === 'SUBAGENT_STATUS_CHANGED' && status === 'running')
        || eventType === 'AGENT_GROUP_CREATED'
      ) {
        if (agentId) activeOrchestrationAgents.add(agentId)
        showOrchestrationWindow({ autoOpened: true })
      } else if (
        eventType === 'AGENT_COMPLETED'
        || eventType === 'AGENT_FAILED'
        || eventType === 'AGENT_CANCELLED'
        || (eventType === 'SUBAGENT_STATUS_CHANGED' && ['completed', 'failed', 'cancelled', 'idle', 'stopped'].includes(status))
      ) {
        if (agentId) activeOrchestrationAgents.delete(agentId)
        scheduleOrchestrationAutoClose()
      }
    }
    if (
      message.type === 'agent_update'
      && typeof message.payload.promotion === 'string'
      && Notification.isSupported()
    ) {
      const name = typeof message.payload.name === 'string'
        ? message.payload.name
        : 'A teammate'
      new Notification({
        title: 'HELIX teammate promoted',
        body: `${name} gained a new responsibility.`,
      }).show()
    }
    if (
      message.type === 'confirmation_request'
      && typeof message.payload.source_device_id === 'string'
    ) {
      ipcBridge?.registerMobileConfirmation(message.payload)
    }
    mobileRelayClient?.sendAgentEvent(message)
    if (message.type === 'confirmation_resolved') {
      ipcBridge?.resolveMobileConfirmation(message.payload)
    }
  })
  ipcBridge.onCapabilityRequired(async (payload) => {
    const id = typeof payload.capability === 'string' ? payload.capability : ''
    const requestId = typeof payload.request_id === 'string' ? payload.request_id : ''
    const manager = capabilityManager
    const manifest = manager?.getManifest(id)
    if (!requestId) {
      ipcBridge?.sendCapabilityResolved({ request_id: requestId, capability: id, status: 'error', error: 'Capability pack is unavailable.' })
      return
    }
    if (manager?.getProfile() === 'complete') {
      const installed = manager.isPackInstalled(id)
      ipcBridge?.sendCapabilityResolved({
        request_id: requestId,
        capability: id,
        status: installed ? 'installed' : 'error',
        ...(installed ? {} : { error: `Required capability pack '${id}' is missing from the complete installation.` }),
      })
      return
    }
    if (!manifest) {
      ipcBridge?.sendCapabilityResolved({ request_id: requestId, capability: id, status: 'error', error: 'Capability pack is unavailable.' })
      return
    }
    try {
      const installed = await manager!.installPack(manifest)
      await ipcBridge!.loadCapabilityPack(installed)
      ipcBridge?.sendCapabilityResolved({ request_id: requestId, capability: id, status: 'installed' })
    } catch (error) {
      ipcBridge?.sendCapabilityResolved({
        request_id: requestId,
        capability: id,
        status: 'error',
        error: error instanceof Error ? error.message : 'Capability installation failed.',
      })
    }
  })
  ipcBridge.setupHandlers(floatingWindow, toolboxWindow, confirmationWindow, agentsWindow)
  mobileRelayClient = new MobileRelayClient(mobileRelayWorkerConfigPath(), {
    approvePairing: async (deviceName) => {
      const options = {
        type: 'warning' as const,
        title: 'Vincular dispositivo móvil',
        message: `¿Permitir vincular "${deviceName}" con este HELIX Desktop?`,
        detail: 'Solo acepta si tú iniciaste esta solicitud. La invitación caduca en cinco minutos.',
        buttons: ['Rechazar', 'Vincular dispositivo'],
        defaultId: 0,
        cancelId: 0,
        noLink: true,
      }
      const parent = toolboxWindow && !toolboxWindow.isDestroyed() ? toolboxWindow : undefined
      const result = parent
        ? await dialog.showMessageBox(parent, options)
        : await dialog.showMessageBox(options)
      return result.response === 1
    },
    receiveMobileText: async (deviceId, _deviceName, payload) => {
      if (!ipcBridge) throw new Error('HELIX Desktop agent bridge is unavailable.')
      if (!ipcBridge.sendMobileUserText(
        deviceId,
        payload.text,
        payload.conversation_history,
        payload.mobile_shell_command === true,
      )) {
        throw new Error('HELIX Desktop agent is not connected.')
      }
      return true
    },
    receiveMobileDesktopControl: (deviceId, type, payload) => {
      if (!ipcBridge) throw new Error('HELIX Desktop agent bridge is unavailable.')
      return ipcBridge.sendMobileDesktopControl(deviceId, type, payload)
    },
    getMobileSkillSuggestions: async () => {
      if (!ipcBridge) throw new Error('HELIX Desktop agent bridge is unavailable.')
      return ipcBridge.getMobileSkillSuggestions()
    },
    getMobileModels: async () => {
      if (!ipcBridge) throw new Error('HELIX Desktop agent bridge is unavailable.')
      return ipcBridge.getMobileKeylessModels()
    },
    selectMobileModel: async (modelId, providerId) => {
      if (!ipcBridge) throw new Error('HELIX Desktop agent bridge is unavailable.')
      await ipcBridge.selectMobileKeylessModel(modelId, providerId)
    },
    receiveMobileConfirmation: async (deviceId, requestId, approved) => {
      if (!ipcBridge) throw new Error('HELIX Desktop agent bridge is unavailable.')
      return ipcBridge.sendMobileConfirmation(deviceId, requestId, approved)
    },
    receiveMobileQuestionAnswer: async (deviceId, requestId, key, text) => {
      if (!ipcBridge) throw new Error('HELIX Desktop agent bridge is unavailable.')
      return ipcBridge.sendMobileQuestionAnswer(deviceId, requestId, key, text)
    },
    queryMobileSubagent: async (action, payload) => {
      if (!ipcBridge) throw new Error('HELIX Desktop agent bridge is unavailable.')
      return ipcBridge.queryMobileSubagent(action, payload)
    },
    receiveMobileVoice: (deviceId, voiceType, payload) => {
      if (!ipcBridge) throw new Error('HELIX Desktop agent bridge is unavailable.')
      return ipcBridge.sendMobileVoiceMessage(deviceId, voiceType, payload)
    },
  }, {
    encrypt: async (value) => {
      const isAvailable = typeof safeStorage.isAsyncEncryptionAvailable === 'function'
        ? await safeStorage.isAsyncEncryptionAvailable()
        : safeStorage.isEncryptionAvailable()
      if (!isAvailable) {
        throw new Error('Secure operating-system storage is unavailable for the mobile relay credential.')
      }
      const encrypted = typeof safeStorage.encryptStringAsync === 'function'
        ? await safeStorage.encryptStringAsync(value)
        : safeStorage.encryptString(value)
      return encrypted.toString('base64')
    },
    decrypt: async (value) => {
      const isAvailable = typeof safeStorage.isAsyncEncryptionAvailable === 'function'
        ? await safeStorage.isAsyncEncryptionAvailable()
        : safeStorage.isEncryptionAvailable()
      if (!isAvailable) {
        throw new Error('Secure operating-system storage is unavailable for the mobile relay credential.')
      }
      const buffer = Buffer.from(value, 'base64')
      if (typeof safeStorage.decryptStringAsync === 'function') {
        const decrypted = await safeStorage.decryptStringAsync(buffer)
        return typeof decrypted === 'string' ? decrypted : decrypted.result
      }
      return safeStorage.decryptString(buffer)
    },
  })

  ipcMain.handle('helix:set-floating-window-mode', (event, mode: unknown) => {
    if (event.sender.id !== floatingWindow?.webContents.id) {
      throw new Error('Only the floating HELIX window can change its mode.')
    }
    if (mode !== 'full' && mode !== 'suppressed') {
      throw new TypeError('Floating window mode must be full or suppressed.')
    }
    resizeFloatingWindow(mode)
  })

  ipcMain.handle('helix:updater-check', async () => {
    if (!app.isPackaged || process.platform !== 'win32') return { status: 'unsupported' }
    await checkForUpdates()
    return { status: 'checking', version: app.getVersion() }
  })
  ipcMain.handle('helix:updater-download', async () => {
    if (!app.isPackaged || process.platform !== 'win32') {
      throw new Error('Updates are only available in an installed HELIX Windows build.')
    }
    await autoUpdater.downloadUpdate()
  })
  ipcMain.handle('helix:updater-install', () => {
    if (!app.isPackaged || process.platform !== 'win32' || !updateDownloaded) {
      throw new Error('There is no downloaded HELIX update ready to install.')
    }
    autoUpdater.quitAndInstall(false, true)
  })
  ipcMain.handle('helix:admin-status', () => ({
    configured: true,
    authenticated: adminAuthenticated,
  }))
  ipcMain.handle('helix:app-version', () => app.getVersion())
  ipcMain.handle('helix:create-mobile-pairing', () => createMobilePairing())
  ipcMain.handle('helix:get-mobile-relay-url', () => readMobileRelayUrl())
  ipcMain.handle('helix:set-mobile-relay-url', (_event, value: unknown) => saveMobileRelayUrl(value))
  ipcMain.handle('helix:get-mobile-worker-url', () => mobileRelayClient?.workerApiUrl ?? '')
  ipcMain.handle('helix:set-mobile-worker-url', async (_event, value: unknown) => {
    if (typeof value !== 'string') throw new TypeError('Worker URL must be a string.')
    if (!mobileRelayClient) throw new Error('Mobile relay client is not initialized.')
    return mobileRelayClient.setWorkerApiUrl(value)
  })
  ipcMain.handle('helix:get-mobile-relay-status', () => ({
    configured: Boolean(mobileRelayClient?.workerApiUrl),
    connected: mobileRelayClient?.connected ?? false,
  }))
  ipcMain.handle('helix:get-mobile-devices', async (): Promise<PairedMobileDevice[]> => {
    if (!mobileRelayClient) throw new Error('Mobile relay client is not initialized.')
    return mobileRelayClient.listDevices()
  })
  ipcMain.handle('helix:revoke-mobile-device', async (_event, deviceId: unknown) => {
    if (typeof deviceId !== 'string') throw new TypeError('Device ID must be a string.')
    if (!mobileRelayClient) throw new Error('Mobile relay client is not initialized.')
    await mobileRelayClient.revokeDevice(deviceId)
  })
  ipcMain.handle('helix:get-capabilities', () => capabilityManager?.snapshot() ?? {
    profile: 'complete', packs: [], missingCount: 0, ready: true,
  })
  ipcMain.handle('helix:refresh-capabilities', async () => {
    if (!capabilityManager) throw new Error('Capability manager is not initialized.')
    return capabilityManager.refreshCatalog()
  })
  ipcMain.handle('helix:set-installation-profile', async (_event, profile: InstallationProfile) => {
    if (profile !== 'progressive' && profile !== 'complete') throw new TypeError('Invalid installation profile.')
    if (!capabilityManager) throw new Error('Capability manager is not initialized.')
    return capabilityManager.setProfile(profile)
  })
  ipcMain.handle('helix:install-capability', async (_event, manifest: CapabilityPackManifest) => {
    if (!capabilityManager) throw new Error('Capability manager is not initialized.')
    const installed = await capabilityManager.installPack(manifest)
    if (!ipcBridge) throw new Error('Python agent bridge is not initialized.')
    await ipcBridge.loadCapabilityPack(installed)
    return installed
  })
  ipcMain.handle('helix:cancel-capability', (_event, id: string) => {
    if (typeof id !== 'string') throw new TypeError('Capability pack id must be a string.')
    return capabilityManager?.cancelPack(id) ?? false
  })
  ipcMain.handle('helix:admin-validate', async (_event, accessToken: string) => {
    return { authenticated: await verifyGithubAdmin(accessToken) }
  })
  ipcMain.handle('helix:admin-config', async (_event, accessToken: string) => {
    if (!await verifyGithubAdmin(accessToken)) throw new Error('Admin authentication required.')
    return loadAdminConfig(accessToken)
  })
  ipcMain.handle('helix:admin-save-config', async (_event, accessToken: string, incoming: Partial<AdminConfig>) => {
    if (!await verifyGithubAdmin(accessToken)) throw new Error('Admin authentication required.')
    const current = readAdminConfig()
    const next: AdminConfig = {
      ...current,
      ...incoming,
      channel: incoming.channel === 'beta' ? 'beta' : 'stable',
      backups: Array.isArray(incoming.backups) ? incoming.backups : current.backups,
    }
    if (
      typeof next.autoUpdate !== 'boolean'
      || !Number.isInteger(next.checkIntervalHours)
      || next.checkIntervalHours < 1
      || next.checkIntervalHours > 720
      || !/^\d+(?:\.\d+){1,3}$/.test(next.publicVersion)
    ) {
      throw new Error('Admin policy contains an invalid value.')
    }
    const saved = writeAdminConfig(next)
    const sync = await publishAdminConfig(saved, accessToken)
    if (saved.autoUpdate) void checkForUpdates()
    return { ...saved, synced: sync.synced, syncError: sync.error }
  })
  ipcMain.handle('helix:admin-backup', async (_event, accessToken: string, version: string) => {
    if (!await verifyGithubAdmin(accessToken)) throw new Error('Admin authentication required.')
    if (typeof version !== 'string' || !/^\d+(?:\.\d+){1,3}$/.test(version)) throw new Error('Invalid version.')
    const current = readAdminConfig()
    const backup = { version, createdAt: new Date().toISOString(), currentVersion: app.getVersion() }
    const savedBackup = writeAdminConfig({ ...current, backups: [backup, ...current.backups.filter((item) => item.version !== version)] }).backups[0]
    const sync = await publishAdminBackup(savedBackup, accessToken)
    return { ...savedBackup, synced: sync.synced, syncError: sync.error }
  })
  ipcMain.handle('helix:admin-logs', async (_event, accessToken: string) => {
    if (!await verifyGithubAdmin(accessToken)) throw new Error('Admin authentication required.')
    const logsDirectory = path.join(app.getPath('userData'), 'logs')
    const mainLogFile = path.join(logsDirectory, 'helix.log')
    const agentLogFile = path.join(logsDirectory, 'agent.log')
    return {
      success: true,
      logs: [...recentLogBuffer],
      logPath: mainLogFile,
      agentLogPath: fs.existsSync(agentLogFile) ? agentLogFile : undefined,
      totalCount: recentLogBuffer.length,
    }
  })
  ipcMain.handle('helix:admin-clear-logs', async (_event, accessToken: string) => {
    if (!await verifyGithubAdmin(accessToken)) throw new Error('Admin authentication required.')
    recentLogBuffer.length = 0
    try {
      if (logFileStream) {
        logFileStream.end()
        logFileStream = null
      }
      const logsDirectory = path.join(app.getPath('userData'), 'logs')
      const mainLogFile = path.join(logsDirectory, 'helix.log')
      if (fs.existsSync(mainLogFile)) {
        fs.writeFileSync(mainLogFile, '', 'utf-8')
      }
    } catch {
      // Ignore clear errors
    }
    appendSystemLog('[Main]', 'Logs cleared by admin.')
    return { success: true }
  })

  ipcMain.handle('helix:get-browser-extension-info', () => {
    if (browserExtensionBridge) return browserExtensionBridge.getInfo()
    return {
      token: '',
      port: 47831,
      extensionPath: '',
      listening: false,
      lastPage: null,
      connectionIssue: 'not_detected',
      error: 'Browser companion is not initialized.',
    }
  })
  ipcMain.handle('helix:open-managed-browser-tab', async (event, url: unknown) => {
    if (event.sender !== toolboxWindow?.webContents) {
      throw new Error('Only the HELIX Toolbox can open managed plugin tabs.')
    }
    if (!browserExtensionBridge) {
      throw new Error('Browser companion is not initialized.')
    }
    if (typeof url !== 'string') {
      throw new TypeError('The plugin URL must be a string.')
    }
    const session = await browserExtensionBridge.openManagedTab(url)
    ipcBridge?.sendBrowserSessionUpdate(session)
    return session
  })
  ipcMain.handle('helix:open-browser-extension-folder', async () => {
    if (!browserExtensionBridge) throw new Error('Browser companion is not initialized.')
    const error = await shell.openPath(browserExtensionBridge.getInfo().extensionPath)
    if (error) throw new Error(`Could not open the browser extension folder: ${error}`)
  })
  ipcMain.handle('helix:copy-text-to-clipboard', async (_event, text: string) => {
    if (typeof text !== 'string') throw new TypeError('Clipboard text must be a string.')
    await clipboard.writeText(text)
  })

  clipboardHistory = new ClipboardHistory(
    (items) => sendToDesktopWindows('helix:clipboard-history-changed', items),
    (enabled) => sendToDesktopWindows('helix:clipboard-monitoring-changed', enabled),
  )
  clipboardHistory.start()
  ipcMain.handle('helix:get-clipboard-history', () => clipboardHistory?.getHistory() ?? [])
  ipcMain.handle('helix:get-clipboard-monitoring', () => clipboardHistory?.isMonitoring() ?? false)
  ipcMain.handle('helix:set-clipboard-monitoring', (_event, enabled: boolean) => {
    if (typeof enabled !== 'boolean') throw new TypeError('Clipboard monitoring state must be a boolean.')
    clipboardHistory?.setMonitoring(enabled)
  })
  ipcMain.handle('helix:clear-clipboard-history', () => clipboardHistory?.clear())
  ipcMain.handle('helix:restore-clipboard-item', async (_event, id: string) => {
    if (typeof id !== 'string') throw new TypeError('Clipboard history item ID must be a string.')
    await clipboardHistory?.restore(id)
  })

  ipcMain.handle('helix:open-code-preview', async (_event, payload: { html: string; title?: string }) => {
    if (!payload || typeof payload.html !== 'string') {
      return { success: false, error: 'HTML inválido o ausente' }
    }
    try {
      openCodePreviewWindow(payload.html, payload.title)
      return { success: true }
    } catch (err) {
      return { success: false, error: err instanceof Error ? err.message : String(err) }
    }
  })

  ipcMain.handle('helix:run-sandbox-code', async (_event, payload: { language: string; code: string; timeoutMs?: number }) => {
    if (!payload || typeof payload.code !== 'string' || typeof payload.language !== 'string') {
      return {
        exitCode: -1,
        stdout: '',
        stderr: 'Parámetros inválidos para ejecución en sandbox',
        durationMs: 0,
        language: payload?.language || 'unknown',
        timedOut: false,
        error: 'Invalid payload',
      }
    }
    return executeSandboxScript(payload)
  })

  ipcMain.handle('helix:ensure-ollama', async () => {
    // 1. Check if Ollama REST API is already reachable
    try {
      const res = await fetch('http://127.0.0.1:11434/api/version', { signal: AbortSignal.timeout(1000) })
      if (res.ok) return { ok: true, status: 'running' }
    } catch {
      // not running yet
    }

    // 2. Look for installed ollama executable
    const candidates = [
      path.join(process.env.LOCALAPPDATA || '', 'Programs', 'Ollama', 'ollama.exe'),
      path.join(process.env.ProgramFiles || '', 'Ollama', 'ollama.exe'),
      'ollama'
    ]
    let ollamaBin: string | null = null
    for (const cand of candidates) {
      if (cand === 'ollama') {
        try {
          const { execSync } = await import('child_process')
          execSync('where ollama', { stdio: 'ignore' })
          ollamaBin = 'ollama'
          break
        } catch {
          continue
        }
      } else if (fs.existsSync(cand)) {
        ollamaBin = cand
        break
      }
    }

    if (ollamaBin) {
      const { spawn } = await import('child_process')
      const child = spawn(ollamaBin, ['serve'], {
        detached: true,
        stdio: 'ignore',
        windowsHide: true,
      })
      child.unref()

      for (let i = 0; i < 14; i++) {
        await new Promise((r) => setTimeout(r, 500))
        try {
          const res = await fetch('http://127.0.0.1:11434/api/version', { signal: AbortSignal.timeout(600) })
          if (res.ok) return { ok: true, status: 'started' }
        } catch {
          // retry
        }
      }
      return { ok: false, status: 'could_not_start' }
    }

    // 3. Try silent winget install
    try {
      const { execSync } = await import('child_process')
      execSync('winget install Ollama.Ollama --accept-source-agreements --accept-package-agreements --silent', {
        timeout: 120000,
        stdio: 'ignore',
        windowsHide: true,
      })
      const defaultBin = path.join(process.env.LOCALAPPDATA || '', 'Programs', 'Ollama', 'ollama.exe')
      const binToRun = fs.existsSync(defaultBin) ? defaultBin : 'ollama'
      const { spawn } = await import('child_process')
      const child = spawn(binToRun, ['serve'], {
        detached: true,
        stdio: 'ignore',
        windowsHide: true,
      })
      child.unref()

      for (let i = 0; i < 14; i++) {
        await new Promise((r) => setTimeout(r, 500))
        try {
          const res = await fetch('http://127.0.0.1:11434/api/version', { signal: AbortSignal.timeout(600) })
          if (res.ok) return { ok: true, status: 'installed_and_started' }
        } catch {
          // retry
        }
      }
    } catch (err: unknown) {
      console.warn('[Main] Silent Ollama install skipped:', err instanceof Error ? err.message : err)
    }

    return { ok: false, status: 'not_installed' }
  })

}

function sendToDesktopWindows(channel: string, payload: unknown): void {
  for (const window of [floatingWindow, toolboxWindow]) {
    if (window && !window.isDestroyed()) window.webContents.send(channel, payload)
  }
}

async function checkForUpdates(): Promise<void> {
  if (!app.isPackaged || updaterCheckInProgress) return
  updaterCheckInProgress = true
  try {
    await autoUpdater.checkForUpdates()
  } finally {
    updaterCheckInProgress = false
  }
}

async function getRemoteUpdatePolicy(): Promise<{
  autoUpdate: boolean
  checkIntervalHours: number
} | null> {
  const response = await fetch(UPDATE_POLICY_URL, {
    signal: AbortSignal.timeout(8000),
  })
  if (!response.ok) {
    throw new Error(`Update policy service returned HTTP ${response.status}.`)
  }
  const policy: unknown = await response.json()
  if (
    policy === null
    || typeof policy !== 'object'
    || !('autoUpdate' in policy)
    || typeof policy.autoUpdate !== 'boolean'
    || !('checkIntervalHours' in policy)
    || typeof policy.checkIntervalHours !== 'number'
    || !Number.isInteger(policy.checkIntervalHours)
    || policy.checkIntervalHours < 1
    || policy.checkIntervalHours > 720
  ) {
    throw new Error('Update policy service returned invalid settings.')
  }
  return {
    autoUpdate: policy.autoUpdate,
    checkIntervalHours: policy.checkIntervalHours,
  }
}

function setupAutoUpdater(): void {
  if (!app.isPackaged || process.platform !== 'win32') return
  autoUpdater.autoDownload = false
  autoUpdater.autoInstallOnAppQuit = false
  const adminConfig = readAdminConfig()
  autoUpdater.on('checking-for-update', () => {
    sendToDesktopWindows('helix:updater-status', { status: 'checking', currentVersion: app.getVersion() })
  })
  autoUpdater.on('update-available', (info) => {
    sendToDesktopWindows('helix:updater-status', {
      status: 'available',
      currentVersion: app.getVersion(),
      version: info.version,
    })
  })
  autoUpdater.on('update-not-available', (info) => {
    sendToDesktopWindows('helix:updater-status', {
      status: 'current',
      currentVersion: app.getVersion(),
      version: info.version,
    })
  })
  autoUpdater.on('download-progress', (progress) => {
    sendToDesktopWindows('helix:updater-status', {
      status: 'downloading',
      percent: progress.percent,
      transferred: progress.transferred,
      total: progress.total,
    })
  })
  autoUpdater.on('update-downloaded', (info) => {
    updateDownloaded = true
    sendToDesktopWindows('helix:updater-status', {
      status: 'downloaded',
      currentVersion: app.getVersion(),
      version: info.version,
    })
  })
  autoUpdater.on('error', (error) => {
    console.error('[Updater] Update operation failed:', error)
    sendToDesktopWindows('helix:updater-status', {
      status: 'error',
      message: error.message || 'Could not check for updates.',
    })
  })
  let lastAutomaticCheck = 0
  const scheduleCheck = async () => {
    const localConfig = readAdminConfig()
    let remotePolicy: Awaited<ReturnType<typeof getRemoteUpdatePolicy>> = null
    try {
      remotePolicy = await getRemoteUpdatePolicy()
    } catch (error) {
      console.warn('[Updater] Could not load shared update policy; using local policy:', error)
    }
    const autoUpdate = remotePolicy?.autoUpdate ?? localConfig.autoUpdate
    if (!autoUpdate) return
    const checkIntervalHours = remotePolicy?.checkIntervalHours ?? localConfig.checkIntervalHours
    if (Date.now() - lastAutomaticCheck < checkIntervalHours * 60 * 60 * 1000) return
    lastAutomaticCheck = Date.now()
    try {
      await checkForUpdates()
    } catch (error) {
      console.error('[Updater] Automatic update check failed:', error)
    }
  }
  setTimeout(() => void scheduleCheck(), 30_000)
  setInterval(() => void scheduleCheck(), 15 * 60 * 1000)
}

async function startBrowserExtensionBridge(): Promise<void> {
  const extensionPath = app.isPackaged
    ? path.join(process.resourcesPath, 'browser-extension')
    : path.join(app.getAppPath(), 'browser-extension')
  browserExtensionBridge = new BrowserExtensionBridge(
    path.join(app.getPath('userData'), 'browser-extension-token'),
    extensionPath,
    (snapshot) => (
      snapshot
        ? ipcBridge?.sendBrowserPageUpdate(snapshot) ?? false
        : ipcBridge?.clearBrowserPageSnapshot() ?? false
    ),
  )
  try {
    await browserExtensionBridge.start()
  } catch (error) {
    console.error('[Main] Browser companion could not start:', error)
  }
}

function applyDesktopSettings(settings: Record<string, unknown>): void {
  if (typeof settings.always_on_top === 'boolean') {
    floatingWindow?.setAlwaysOnTop(settings.always_on_top)
  }

  globalShortcut.unregisterAll()
  const summon = settings.global_summon_shortcut
  if (typeof summon === 'string' && summon.trim()) {
    globalShortcut.register(summon, () => {
      if (computerUseUiHidden) return
      if (!floatingWindow || floatingWindow.isDestroyed()) return
      if (floatingWindow.isMinimized()) floatingWindow.restore()
      floatingWindow.show()
      floatingWindow.focus()
    })
  }

  const emergency = settings.emergency_stop_shortcut
  if (typeof emergency === 'string' && emergency.trim()) {
    emergencyStopShortcut = emergency
    emergencyStopShortcutAvailable = globalShortcut.register(
      emergency,
      () => ipcBridge?.sendEmergencyStop(),
    )
    if (!emergencyStopShortcutAvailable) {
      console.error(
        `[Main] Emergency stop shortcut could not be registered: ${emergency}`,
      )
    }
  } else {
    emergencyStopShortcutAvailable = false
    console.error('[Main] Emergency stop shortcut is not configured.')
  }
}

async function connectWebSocket(retryCount = 0, maxRetries = 15): Promise<void> {
  if (!ipcBridge) return

  try {
    await ipcBridge.connectToPython(
      `ws://127.0.0.1:${wsPort}`,
      () => pythonManager!.getWebSocketToken(),
    )
    console.log('[Main] Connected to Python agent WebSocket')
    const settings = await ipcBridge.loadSettings()
    try {
      await mobileRelayClient?.initialize(process.env.HELIX_RELAY_WORKER_URL ?? '')
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error)
      appendSystemLog('[MobileRelay]', `Could not connect to Worker relay: ${message}`)
      console.error('[MobileRelay] Could not connect to Worker relay:', error)
    }
    if (settings.start_minimized === false) {
      floatingWindow?.show()
      floatingWindow?.focus()
    }
    trayManager?.updateStatus('idle')
  } catch (err) {
    console.error(`[Main] Could not connect to Python WebSocket (attempt ${retryCount + 1}/${maxRetries}):`, (err as Error).message)
    trayManager?.updateStatus('error')
    if (retryCount < maxRetries) {
      const delay = Math.min(2000 + retryCount * 1000, 10000)
      setTimeout(() => connectWebSocket(retryCount + 1, maxRetries), delay)
    } else {
      console.error('[Main] Exhausted WebSocket reconnect attempts. Python agent may not be running.')
    }
  }
}

app.whenReady().then(async () => {
  if (app.isPackaged) {
    app.setAsDefaultProtocolClient('helix')
  } else {
    app.setAsDefaultProtocolClient('helix', process.execPath, [path.resolve(process.argv[1])])
  }

  // Set app user model ID for Windows notifications
  if (process.platform === 'win32') {
    app.setAppUserModelId('com.helix.agent')
  }

  // macOS needs an application menu for standard shortcuts (Cmd+Q, Cmd+C,
  // Cmd+V). Other platforms keep the frameless, menu-less experience.
  if (process.platform === 'darwin') {
    Menu.setApplicationMenu(Menu.buildFromTemplate([
      { role: 'appMenu' },
      { role: 'editMenu' },
      { role: 'windowMenu' },
    ]))
  } else {
    Menu.setApplicationMenu(null)
  }
  setupAutoUpdater()

  session.defaultSession.setPermissionRequestHandler((webContents, permission, callback, details) => {
    const securityOrigin = 'securityOrigin' in details
      ? details.securityOrigin ?? details.requestingUrl
      : details.requestingUrl
    const trusted = isTrustedRendererRequest(
      webContents.getURL(),
      securityOrigin,
      RENDERER_URL,
    )
    if (!trusted) {
      callback(false)
      return
    }

    if (permission === 'media') {
      const mediaTypes = 'mediaTypes' in details ? details.mediaTypes : undefined
      if (!isSupportedMediaRequest(mediaTypes)) {
        callback(false)
        return
      }
      void (async () => {
        if (process.platform !== 'darwin') return true
        for (const mediaType of mediaTypes ?? []) {
          const systemMediaType = mediaType === 'audio' ? 'microphone' : 'camera'
          const status = systemPreferences.getMediaAccessStatus(systemMediaType)
          if (status === 'granted') continue
          if (
            status !== 'not-determined'
            || !await systemPreferences.askForMediaAccess(systemMediaType)
          ) {
            return false
          }
        }
        return true
      })().then(callback, (error: unknown) => {
        console.error('[Main] Could not request system media access:', error)
        callback(false)
      })
      return
    }

    callback(['notifications', 'clipboard-read', 'clipboard-sanitized-write'].includes(permission))
  })
  session.defaultSession.setPermissionCheckHandler(
    (webContents, permission, requestingOrigin, details) => {
      if (
        !webContents
        || !isTrustedRendererRequest(
          webContents.getURL(),
          details.securityOrigin || requestingOrigin,
          RENDERER_URL,
        )
      ) {
        return false
      }
      if (permission === 'media') {
        return isSupportedMediaType(details.mediaType)
          && (
            process.platform !== 'darwin'
            || systemPreferences.getMediaAccessStatus(
              details.mediaType === 'audio' ? 'microphone' : 'camera',
            ) === 'granted'
          )
      }
      return ['notifications', 'clipboard-read', 'clipboard-sanitized-write'].includes(permission)
    },
  )

  const capabilityConfig = readCapabilityConfig(app.isPackaged, process.resourcesPath)
  capabilityManager = new CapabilityManager(app.getPath('userData'), app.getVersion(), {
    publicKey: capabilityConfig.publicKey,
    manifestUrl: capabilityConfig.catalogUrl,
    progressiveEnabled: true,
    onProgress: (progress) => sendToDesktopWindows('helix:capability-download-progress', progress),
  })
  await capabilityManager.load()
  // The cached manifest from load() is enough to create the windows. Refreshing the
  // signed catalog performs an HTTPS request that can take seconds; keep it in the
  // background so startup is not blocked while still reporting failures.
  void capabilityManager.refreshCatalog().catch((error: unknown) => {
    console.error('[Capabilities] Could not refresh the signed capability catalog:', error)
  })

  // Create windows
  floatingWindow = createFloatingWindow()
  toolboxWindow = createToolboxWindow()
  confirmationWindow = createConfirmationWindow()
  agentsWindow = createAgentsWindow()
  const startupOAuthUrl = findOAuthCallbackArgument(process.argv)
  if (startupOAuthUrl) handleOAuthCallbackUrl(startupOAuthUrl)
  setupIPC()

  // Live Voice expands the always-on-top floating window instead of spawning a
  // second renderer. One window means one microphone owner and no cross-window
  // voice event routing.
  ipcMain.handle(
    'helix:set-live-voice-mode',
    (_event, enabled: unknown, suppressed: unknown = false) => {
      if (typeof enabled !== 'boolean' || typeof suppressed !== 'boolean') {
        return false
      }
      resizeFloatingWindow(
        enabled ? (suppressed ? 'voice-suppressed' : 'voice') : 'full',
      )
      return true
    },
  )

  // Create tray. Linux desktops without an AppIndicator host can reject tray
  // creation; HELIX must keep running because the overlay is the main surface.
  const iconPath = path.join(__dirname, '../assets/tray-icon.png')
  trayManager = new TrayManager()
  try {
    trayManager.create(iconPath)
  } catch (error) {
    console.warn('[Main] System tray is unavailable on this desktop:', error)
    trayManager = null
  }
  trayManager?.setOnLeftClick(() => {
    if (computerUseUiHidden) return
    if (!floatingWindow) return
    if (floatingWindow.isVisible()) {
      floatingWindow.hide()
    } else {
      floatingWindow.show()
      floatingWindow.focus()
    }
  })

  // Build tray context menu
  const buildContextMenu = () => {
    return Menu.buildFromTemplate([
      {
        label: 'Open HELIX',
        click: () => { showFloatingWindow() }
      },
      {
        label: 'Toolbox',
        click: () => { showToolboxWindow() }
      },
      {
        label: 'Task Manager',
        click: () => {
          showFloatingWindow()
          floatingWindow?.webContents.send('helix:show-tasks')
        }
      },
      {
        label: 'Subagents',
        click: () => { showAgentsWindow() }
      },
      { type: 'separator' },
      {
        label: 'Settings',
        click: () => { showToolboxWindow() }
      },
      { type: 'separator' },
      {
        label: 'Quit HELIX',
        click: () => {
          app.quit()
        }
      }
    ])
  }

  trayManager?.setContextMenu(buildContextMenu())

  // Start the local browser bridge before the agent so browser control can use
  // the paired extension instead of launching a second browser.
  await startBrowserExtensionBridge()
  await startPythonAgent()

  if (SMOKE_TEST) {
    console.log('[Main] HELIX_SMOKE_TEST=1: bundled agent reached WebSocket readiness')
    await pythonManager?.stop()
    app.exit(0)
    return
  }

  // Connect WebSocket only after the Python agent reports readiness.
  connectWebSocket()

  // The persisted startup preference controls whether the overlay is shown;
  // the tray remains available even when HELIX starts minimized.
  trayManager?.updateStatus('idle')
}).catch((error: unknown) => {
  console.error('[Main] HELIX failed to start:', error)
  if (SMOKE_TEST) {
    app.exit(1)
    return
  }
  dialog.showErrorBox(
    'HELIX could not start its agent',
    'No se pudo iniciar el agente de HELIX. Comprueba que la instalación esté completa y vuelve a intentarlo. Si el problema continúa, revisa los registros de diagnóstico.'
  )
  app.quit()
})

app.on('before-quit', (event) => {
  if (shutdownComplete) return
  event.preventDefault()
  if (isQuitting) return

  isQuitting = true
  console.log('[Main] Quitting HELIX...')
  void (async () => {
    floatingWindow?.removeAllListeners('close')
    toolboxWindow?.removeAllListeners('close')
    confirmationWindow?.removeAllListeners('close')
    agentsWindow?.removeAllListeners('close')
    orchestrationWindow?.removeAllListeners('close')
    if (floatingWindow && !floatingWindow.isDestroyed()) floatingWindow.destroy()
    if (toolboxWindow && !toolboxWindow.isDestroyed()) toolboxWindow.destroy()
    if (confirmationWindow && !confirmationWindow.isDestroyed()) confirmationWindow.destroy()
    if (agentsWindow && !agentsWindow.isDestroyed()) agentsWindow.destroy()
    if (orchestrationWindow && !orchestrationWindow.isDestroyed()) orchestrationWindow.destroy()
    ipcBridge?.sendComputerRuntimeCommand('COMPUTER_RUNTIME_STOP', {
      reason: 'HELIX se está cerrando',
    })
    hideComputerRuntimeOverlay()
    trayManager?.destroy()
    mobileRelayClient?.close()
    await ipcBridge?.close()
    clipboardHistory?.stop()
    await browserExtensionBridge?.close()
    await pythonManager?.stop()
    try { fs.rmSync(mobilePairingPath(), { force: true }) } catch { /* best effort revocation */ }
    shutdownComplete = true
    app.quit()
  })().catch((error: unknown) => {
    console.error('[Main] Failed to shut down HELIX cleanly:', error)
    app.exit(1)
  })
})

app.on('window-all-closed', () => {
  // Do NOT quit — HELIX lives in the tray
  // Only quit when user explicitly selects Quit from tray menu
})

// Handle IPC for opening toolbox
ipcMain.on('helix:open-toolbox', () => {
  showToolboxWindow()
})

ipcMain.on('helix:open-agent-panel', () => {
  showAgentsWindow()
})

ipcMain.on('helix:toggle-orchestration-graph', () => {
  toggleOrchestrationWindow()
})

ipcMain.on('helix:close-orchestration-graph', () => {
  closeOrchestrationWindow()
})

ipcMain.on('helix:quit', () => {
  app.quit()
})

// Handle IPC for opening external URLs safely
ipcMain.on('helix:open-external', (_event, url: string) => {
  if (
    url.startsWith('https://')
    || url.startsWith('http://')
    || url === 'chrome://inspect/#remote-debugging'
    || url === 'edge://inspect/#remote-debugging'
  ) {
    shell.openExternal(url)
  }
})

export { floatingWindow, toolboxWindow, agentsWindow, ipcBridge }


process.on('uncaughtException', (error) => {
  if (error?.message?.includes('Object has been destroyed')) {
    console.warn('[Main] Suppressed destroyed window access:', error.message)
    return
  }
  console.error('[Main] Uncaught Exception:', error)
})
