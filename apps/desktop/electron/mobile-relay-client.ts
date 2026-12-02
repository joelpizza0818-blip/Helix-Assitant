import { createHash, randomBytes } from 'crypto'
import fs from 'fs'
import path from 'path'
import WebSocket from 'ws'
import { hasAgentEventType } from './agent-message-guards'

const ROOM_ID_PATTERN = /^[A-Za-z0-9_-]{20,64}$/
const DEVICE_ID_PATTERN = /^[A-Za-z0-9_-]{20,64}$/
const TOKEN_PATTERN = /^[A-Za-z0-9_-]{40,128}$/
const PAIRING_TTL_MS = 5 * 60 * 1000
const SOCKET_CONNECT_TIMEOUT_MS = 12_000
const RECONNECT_DELAY_MS = 3_000
const VOICE_SESSION_ID_PATTERN = /^[A-Za-z0-9_-]{8,64}$/
type MobileDesktopControlType =
  | 'DESKTOP_STREAM_START'
  | 'DESKTOP_STREAM_STOP'
  | 'REMOTE_CONTROL_MOUSE'
  | 'REMOTE_CONTROL_KEYBOARD'

const MOBILE_DESKTOP_CONTROL_TYPES: ReadonlySet<string> = new Set([
  'DESKTOP_STREAM_START',
  'DESKTOP_STREAM_STOP',
  'REMOTE_CONTROL_MOUSE',
  'REMOTE_CONTROL_KEYBOARD',
])

const MOBILE_VOICE_TYPES = new Set([
  'VOICE_SESSION_START',
  'VOICE_SESSION_STOP',
  'VOICE_AUDIO_CHUNK',
  'VOICE_RECORDING_START',
  'VOICE_RECORDING_STOP',
  'VOICE_INTERRUPT',
  'VOICE_CONFIRMATION',
  'VOICE_CONFIRMATION_TEXT',
  'VOICE_MUTE',
  'VOICE_UNMUTE',
  'VOICE_PLAYBACK_PROGRESS',
  'VOICE_PLAYBACK_DONE',
  'VOICE_PING',
])
const SERVER_VOICE_TYPES = new Set([
  'VOICE_SESSION_READY',
  'VOICE_STATE',
  'VOICE_TRANSCRIPT',
  'VOICE_ASSISTANT_TEXT',
  'VOICE_SPEECH_TEXT',
  'VOICE_AUDIO_SEGMENT',
  'VOICE_AUDIO_STOP',
  'VOICE_SPEAKING_END',
  'VOICE_INTERRUPTED',
  'VOICE_CONFIRMATION_REQUEST',
  'VOICE_CONFIRMATION_RESOLVED',
  'VOICE_LEVEL',
  'VOICE_ERROR',
  'VOICE_PONG',
  'VOICE_SESSION_CLOSED',
])

interface RelayCredentials {
  workerApiUrl: string
  roomId: string
  desktopCredential: string
}

interface CredentialProtector {
  encrypt: (value: string) => string | Promise<string>
  decrypt: (value: string) => string | Promise<string>
}

interface PairingInvitation {
  version: 2
  host: string
  sshPort: number
  remoteWsPort: number
  token: string
  expiresAt: string
  relayWssUrl: string
  requiresDeviceApproval: true
}

export interface PairedMobileDevice {
  device_id: string
  device_name: string
  created_at: number
}

interface RelayClientHandlers {
  approvePairing: (deviceName: string) => Promise<boolean>
  receiveMobileText: (
    deviceId: string,
    deviceName: string,
    payload: {
      text: string
      conversation_history: Array<{ role: 'user' | 'assistant'; content: string }>
      mobile_shell_command?: boolean
    },
  ) => Promise<boolean>
  receiveMobileDesktopControl: (
    deviceId: string,
    type: MobileDesktopControlType,
    payload: Record<string, unknown>,
  ) => boolean
  getMobileSkillSuggestions: () => Promise<Array<{ name: string; description: string }>>
  getMobileModels: () => Promise<Array<{
    id: string
    provider: string
    display_name: string
    capabilities?: { cost_tier?: string }
  }>>
  selectMobileModel: (modelId: string, providerId: string) => Promise<void>
  receiveMobileConfirmation: (
    deviceId: string,
    requestId: string,
    approved: boolean,
  ) => Promise<boolean>
  receiveMobileQuestionAnswer: (
    deviceId: string,
    requestId: string,
    key: string,
    text: string,
  ) => Promise<boolean>
  queryMobileSubagent: (
    action: 'list_profiles' | 'get_status' | 'chat',
    payload: { profile_id?: string; message?: string },
  ) => Promise<Record<string, unknown>>
  receiveMobileVoice: (
    deviceId: string,
    voiceType: string,
    payload: Record<string, unknown>,
  ) => boolean
}

interface MobileVoiceSession {
  deviceId: string
  mobileSessionId: string
  relaySessionId: string
  startedAt: number
}

interface RelayMessage {
  type?: unknown
  payload?: unknown
  source_device_id?: unknown
  source_device_name?: unknown
}

function randomCredential(): string {
  return randomBytes(32).toString('base64url')
}

function normalizeWorkerUrl(value: string): string {
  let url: URL
  try {
    url = new URL(value.trim())
  } catch {
    throw new TypeError('Worker URL is invalid.')
  }
  const localHost = url.hostname === 'localhost' || url.hostname === '127.0.0.1'
  if (
    (url.protocol !== 'https:' && !(localHost && url.protocol === 'http:'))
    || url.username
    || url.password
    || url.search
    || url.hash
    || (url.pathname !== '/' && url.pathname !== '')
  ) {
    throw new TypeError('Worker URL must be an HTTPS origin.')
  }
  return url.origin
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

function isMobileDesktopControlType(value: unknown): value is MobileDesktopControlType {
  return typeof value === 'string' && MOBILE_DESKTOP_CONTROL_TYPES.has(value)
}

export class MobileRelayClient {
  private credentials: RelayCredentials | null = null
  private socket: WebSocket | null = null
  private reconnectTimer: NodeJS.Timeout | null = null
  private closing = false
  private readonly pausedBrowserDevices = new Set<string>()
  private readonly unavailableDesktopControlDevices = new Set<string>()
  private readonly voiceSessions = new Map<string, MobileVoiceSession>()
  private readonly voiceSessionByDevice = new Map<string, string>()

  constructor(
    private readonly configPath: string,
    private readonly handlers: RelayClientHandlers,
    private readonly credentialProtector: CredentialProtector,
  ) {}

  get workerApiUrl(): string {
    return this.credentials?.workerApiUrl ?? ''
  }

  get connected(): boolean {
    return this.socket?.readyState === WebSocket.OPEN
  }

  async initialize(defaultWorkerApiUrl = ''): Promise<void> {
    const stored = await this.readCredentials()
    if (stored) {
      this.credentials = stored
    } else if (defaultWorkerApiUrl.trim()) {
      const credentials = this.createCredentials(defaultWorkerApiUrl)
      await this.writeCredentials(credentials)
      this.credentials = credentials
    } else {
      return
    }

    await this.registerRoom()
    await this.openSocket()
  }

  async setWorkerApiUrl(value: string): Promise<string> {
    if (!value.trim()) {
      this.close()
      this.credentials = null
      fs.rmSync(this.configPath, { force: true })
      return ''
    }
    const workerApiUrl = normalizeWorkerUrl(value)
    if (workerApiUrl === this.credentials?.workerApiUrl) {
      if (!this.connected) {
        await this.registerRoom()
        await this.openSocket()
      }
      return workerApiUrl
    }

    this.disconnectSocket()
    this.closing = false
    const credentials = this.createCredentials(workerApiUrl)
    await this.writeCredentials(credentials)
    this.credentials = credentials
    await this.registerRoom()
    await this.openSocket()
    return workerApiUrl
  }

  async createInvitation(): Promise<PairingInvitation> {
    const credentials = this.requireCredentials()
    if (!this.connected) throw new Error('The mobile relay is not connected.')

    const token = randomCredential()
    const response = await this.request('POST', '/invitations', { token })
    if (!isRecord(response) || typeof response.expires_at !== 'number') {
      throw new Error('The relay returned an invalid invitation expiry.')
    }
    const relayWssUrl = this.socketUrl(credentials)
    return {
      version: 2,
      host: relayWssUrl,
      sshPort: 22,
      remoteWsPort: 0,
      token,
      expiresAt: new Date(response.expires_at * 1000).toISOString(),
      relayWssUrl,
      requiresDeviceApproval: true,
    }
  }

  async listDevices(): Promise<PairedMobileDevice[]> {
    const response = await this.request('GET', '/devices')
    if (!isRecord(response) || !Array.isArray(response.devices)) {
      throw new Error('The relay returned an invalid device list.')
    }
    return response.devices.map((value) => {
      if (
        !isRecord(value)
        || typeof value.device_id !== 'string'
        || !DEVICE_ID_PATTERN.test(value.device_id)
        || typeof value.device_name !== 'string'
        || typeof value.created_at !== 'number'
      ) {
        throw new Error('The relay returned an invalid device entry.')
      }
      return {
        device_id: value.device_id,
        device_name: value.device_name,
        created_at: value.created_at,
      }
    })
  }

  async revokeDevice(deviceId: string): Promise<void> {
    if (!DEVICE_ID_PATTERN.test(deviceId)) throw new TypeError('Device ID is invalid.')
    await this.request('DELETE', `/devices/${deviceId}`)
  }

  sendAgentEvent(message: { type: string; payload: Record<string, unknown> }): void {
    if (!hasAgentEventType(message)) return
    if (!this.connected || !this.socket) return
    if (message.type.startsWith('VOICE_')) {
      this.sendVoiceEvent(message)
      return
    }
    if (![
      'agent_message',
      'status_update',
      'task_update',
      'confirmation_request',
      'confirmation_resolved',
      'user_question',
      'user_question_resolved',
      'error',
      'browser_frame',
      'desktop_frame',
    ].includes(message.type)) return
    if (message.type === 'desktop_frame') {
      const deviceId = message.payload.source_device_id
      if (typeof deviceId !== 'string' || !DEVICE_ID_PATTERN.test(deviceId)) return
      this.sendDeviceEvent(deviceId, 'desktop_frame', message.payload)
      return
    }
    const conversationId = message.payload.conversation_id
    if (typeof conversationId !== 'string') return
    const match = conversationId.match(/^mobile_([A-Za-z0-9_-]{20,64})$/)
    if (!match) return
    if (message.type === 'browser_frame' && this.pausedBrowserDevices.has(match[1])) {
      return
    }
    this.sendDeviceEvent(match[1], message.type, message.payload)
  }

  close(): void {
    this.closing = true
    for (const session of this.voiceSessions.values()) {
      this.handlers.receiveMobileVoice(
        session.deviceId,
        'VOICE_SESSION_STOP',
        { session_id: session.relaySessionId },
      )
    }
    this.voiceSessions.clear()
    this.voiceSessionByDevice.clear()
    this.disconnectSocket()
  }

  private createCredentials(workerApiUrl: string): RelayCredentials {
    return {
      workerApiUrl: normalizeWorkerUrl(workerApiUrl),
      roomId: randomCredential(),
      desktopCredential: randomCredential(),
    }
  }

  private async readCredentials(): Promise<RelayCredentials | null> {
    let raw: string
    try {
      raw = fs.readFileSync(this.configPath, 'utf8')
    } catch (error) {
      if (isRecord(error) && error.code === 'ENOENT') return null
      throw error
    }
    let parsed: unknown
    try {
      parsed = JSON.parse(raw)
    } catch {
      throw new Error('The saved mobile relay configuration is invalid JSON.')
    }
    if (
      !isRecord(parsed)
      || typeof parsed.workerApiUrl !== 'string'
      || typeof parsed.roomId !== 'string'
      || !ROOM_ID_PATTERN.test(parsed.roomId)
      || typeof parsed.desktopCredentialCiphertext !== 'string'
    ) {
      throw new Error('The saved mobile relay credentials are invalid.')
    }
    const desktopCredential = await this.credentialProtector.decrypt(parsed.desktopCredentialCiphertext)
    if (!TOKEN_PATTERN.test(desktopCredential)) {
      throw new Error('The saved mobile relay credential could not be decrypted.')
    }
    return {
      workerApiUrl: normalizeWorkerUrl(parsed.workerApiUrl),
      roomId: parsed.roomId,
      desktopCredential,
    }
  }

  private async writeCredentials(credentials: RelayCredentials): Promise<void> {
    fs.mkdirSync(path.dirname(this.configPath), { recursive: true })
    const ciphertext = await this.credentialProtector.encrypt(credentials.desktopCredential)
    fs.writeFileSync(this.configPath, JSON.stringify({
      workerApiUrl: credentials.workerApiUrl,
      roomId: credentials.roomId,
      desktopCredentialCiphertext: ciphertext,
    }, null, 2), {
      encoding: 'utf8',
      mode: 0o600,
    })
  }

  private requireCredentials(): RelayCredentials {
    if (!this.credentials) throw new Error('The mobile relay Worker URL is not configured.')
    return this.credentials
  }

  private roomPath(pathname: string): string {
    const credentials = this.requireCredentials()
    return `/v1/rooms/${credentials.roomId}${pathname}`
  }

  private socketUrl(credentials: RelayCredentials): string {
    const url = new URL(this.roomPath('/socket'), credentials.workerApiUrl)
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
    return url.toString()
  }

  private async request(method: string, pathname: string, body?: unknown): Promise<unknown> {
    const credentials = this.requireCredentials()
    const response = await fetch(new URL(this.roomPath(pathname), credentials.workerApiUrl), {
      method,
      headers: {
        Authorization: `Bearer ${credentials.desktopCredential}`,
        ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
      },
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
      signal: AbortSignal.timeout(10_000),
    })
    if (response.status === 204) return undefined
    const responseText = await response.text()
    let result: unknown
    try {
      result = JSON.parse(responseText)
    } catch {
      result = null
    }
    if (!response.ok) {
      const errorMessage = isRecord(result) && typeof result.error === 'string'
        ? result.error
        : `Relay request failed with status ${response.status}.`
      throw new Error(errorMessage)
    }
    return result
  }

  private async registerRoom(): Promise<void> {
    await this.request('POST', '/register')
  }

  private openSocket(): Promise<void> {
    const credentials = this.requireCredentials()
    if (this.socket) return Promise.resolve()
    this.closing = false
    return new Promise((resolve, reject) => {
      const socket = new WebSocket(this.socketUrl(credentials), {
        headers: { Authorization: `Bearer ${credentials.desktopCredential}` },
      })
      this.socket = socket
      let settled = false
      const timeout = setTimeout(() => {
        socket.terminate()
        if (!settled) {
          settled = true
          reject(new Error('Timed out connecting to the mobile relay.'))
        }
      }, SOCKET_CONNECT_TIMEOUT_MS)

      socket.once('open', () => {
        clearTimeout(timeout)
        settled = true
        resolve()
      })
      socket.on('message', (data) => {
        void this.handleSocketMessage(data.toString()).catch((error: unknown) => {
          console.error('[MobileRelay] Could not process relay message:', error)
        })
      })
      socket.on('error', (error) => {
        console.error('[MobileRelay] WebSocket error:', error.message)
        if (!settled) {
          clearTimeout(timeout)
          settled = true
          reject(error)
        }
      })
      socket.on('close', () => {
        clearTimeout(timeout)
        const wasCurrent = this.socket === socket
        if (wasCurrent) this.socket = null
        if (!settled) {
          settled = true
          reject(new Error('Mobile relay closed before connecting.'))
        }
        if (!this.closing && wasCurrent) this.scheduleReconnect()
      })
    })
  }

  private scheduleReconnect(): void {
    if (this.closing || this.reconnectTimer) return
    // A short pause beats treating a flaky relay like an elevator button: pressing faster won't make it arrive.
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null
      void this.openSocket().catch((error: unknown) => {
        console.error('[MobileRelay] Reconnection failed:', error)
        this.scheduleReconnect()
      })
    }, RECONNECT_DELAY_MS)
  }

  private disconnectSocket(): void {
    if (this.reconnectTimer) clearTimeout(this.reconnectTimer)
    this.reconnectTimer = null
    const socket = this.socket
    this.socket = null
    socket?.close(1000, 'Desktop relay configuration changed')
  }

  private async handleSocketMessage(raw: string): Promise<void> {
    let parsed: unknown
    try {
      parsed = JSON.parse(raw)
    } catch {
      throw new Error('Relay sent invalid JSON.')
    }
    if (!isRecord(parsed) || typeof parsed.type !== 'string') {
      throw new Error('Relay sent an invalid message.')
    }
    const message = parsed as RelayMessage
    if (message.type === 'HELIX_PAIRING_REQUEST') {
      if (!isRecord(message.payload)) throw new Error('Relay pairing request is invalid.')
      const requestId = message.payload.request_id
      const deviceName = message.payload.device_name
      if (
        typeof requestId !== 'string'
        || !ROOM_ID_PATTERN.test(requestId)
        || typeof deviceName !== 'string'
      ) {
        throw new Error('Relay pairing request is invalid.')
      }
      const approved = await this.handlers.approvePairing(deviceName)
      await this.request('POST', `/pairings/${requestId}/${approved ? 'approve' : 'reject'}`)
      return
    }
    if (message.type === 'USER_TEXT') {
      if (
        !DEVICE_ID_PATTERN.test(String(message.source_device_id ?? ''))
        || typeof message.source_device_name !== 'string'
        || !isRecord(message.payload)
        || typeof message.payload.text !== 'string'
        || !Array.isArray(message.payload.conversation_history)
      ) {
        throw new Error('Relay mobile message is invalid.')
      }
      const history = message.payload.conversation_history
      const historyCharacters = history.reduce((total, entry) => (
        isRecord(entry) && typeof entry.content === 'string'
          ? total + entry.content.length
          : total
      ), 0)
      if (history.length > 40 || historyCharacters > 40_000 || history.some((entry) => (
        !isRecord(entry)
        || (entry.role !== 'user' && entry.role !== 'assistant')
        || typeof entry.content !== 'string'
        || entry.content.length > 4000
      ))) {
        throw new Error('Relay mobile conversation history is invalid.')
      }
      if (
        message.payload.mobile_shell_command !== undefined
        && typeof message.payload.mobile_shell_command !== 'boolean'
      ) {
        throw new Error('Relay mobile shell command metadata is invalid.')
      }
      const accepted = await this.handlers.receiveMobileText(
        message.source_device_id as string,
        message.source_device_name,
        {
          text: message.payload.text,
          conversation_history: history as Array<{
            role: 'user' | 'assistant'
            content: string
          }>,
          ...(message.payload.mobile_shell_command === true
            ? { mobile_shell_command: true }
            : {}),
        },
      )
      if (!accepted) {
        this.sendDeviceEvent(
          message.source_device_id as string,
          'error',
          {
            conversation_id: `mobile_${message.source_device_id}`,
            message: 'The request was denied on the Desktop.',
          },
        )
      }
      return
    }
    if (message.type === 'USER_QUESTION_ANSWER') {
      const deviceId = message.source_device_id
      const payload = message.payload
      if (
        typeof deviceId !== 'string'
        || !DEVICE_ID_PATTERN.test(deviceId)
        || !isRecord(payload)
        || typeof payload.request_id !== 'string'
        || !/^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(payload.request_id)
        || typeof payload.key !== 'string'
        || !/^[a-z]$/.test(payload.key)
        || typeof payload.text !== 'string'
        || payload.text.length > 4000
      ) {
        throw new Error('Relay mobile question answer is invalid.')
      }
      const accepted = await this.handlers.receiveMobileQuestionAnswer(
        deviceId,
        payload.request_id,
        payload.key,
        payload.text,
      )
      if (!accepted) {
        this.sendDeviceEvent(deviceId, 'error', {
          conversation_id: `mobile_${deviceId}`,
          message: 'Esta pregunta ya no está pendiente para este dispositivo.',
        })
      }
      return
    }
    if (isMobileDesktopControlType(message.type)) {
      const deviceId = message.source_device_id
      if (
        typeof deviceId !== 'string'
        || !DEVICE_ID_PATTERN.test(deviceId)
        || !isRecord(message.payload)
      ) {
        throw new Error('Relay mobile desktop-control message is invalid.')
      }
      const accepted = this.handlers.receiveMobileDesktopControl(
        deviceId,
        message.type,
        message.payload,
      )
      if (!accepted && !this.unavailableDesktopControlDevices.has(deviceId)) {
        this.unavailableDesktopControlDevices.add(deviceId)
        this.sendDeviceEvent(deviceId, 'error', {
          conversation_id: `mobile_${deviceId}`,
          message: 'El agente de HELIX Desktop no está conectado; el control remoto no está disponible.',
        })
      } else if (accepted) {
        this.unavailableDesktopControlDevices.delete(deviceId)
      }
      return
    }
    if (message.type === 'SKILLS_REQUEST') {
      if (
        !DEVICE_ID_PATTERN.test(String(message.source_device_id ?? ''))
        || !isRecord(message.payload)
      ) {
        throw new Error('Relay mobile skills request is invalid.')
      }
      const skills = await this.handlers.getMobileSkillSuggestions()
      this.sendDeviceEvent(
        message.source_device_id as string,
        'skills_response',
        { skills },
      )
      return
    }
    if (message.type === 'MODELS_REQUEST') {
      const deviceId = message.source_device_id
      const correlationId = isRecord(message.payload)
        ? message.payload.correlation_id
        : undefined
      if (
        typeof deviceId !== 'string'
        || !DEVICE_ID_PATTERN.test(deviceId)
        || !isRecord(message.payload)
        || typeof correlationId !== 'string'
        || !/^[A-Za-z0-9-]{10,64}$/.test(correlationId)
      ) {
        throw new Error('Relay mobile models request is invalid.')
      }
      try {
        const models = await this.handlers.getMobileModels()
        this.sendDeviceEvent(deviceId, 'models_response', {
          correlation_id: correlationId,
          models,
        })
      } catch (error) {
        console.error('[MobileRelay] Model catalog request failed:', error)
        this.sendDeviceEvent(deviceId, 'models_response', {
          correlation_id: correlationId,
          error: 'No se pudieron cargar los modelos del Desktop. Inténtalo de nuevo.',
        })
      }
      return
    }
    if (message.type === 'MODEL_SELECTION_REQUEST') {
      const deviceId = message.source_device_id
      const payload = message.payload
      const correlationId = isRecord(payload) ? payload.correlation_id : undefined
      const modelId = isRecord(payload) ? payload.model_id : undefined
      const providerId = isRecord(payload) ? payload.provider_id : undefined
      if (
        typeof deviceId !== 'string'
        || !DEVICE_ID_PATTERN.test(deviceId)
        || !isRecord(payload)
        || typeof correlationId !== 'string'
        || !/^[A-Za-z0-9-]{10,64}$/.test(correlationId)
        || typeof modelId !== 'string'
        || modelId.length === 0
        || modelId.length > 120
        || typeof providerId !== 'string'
        || !['copilot', 'opencode', 'claude_code', 'openai_codex', 'antigravity'].includes(providerId)
      ) {
        throw new Error('Relay mobile model selection is invalid.')
      }
      try {
        await this.handlers.selectMobileModel(modelId, providerId)
        this.sendDeviceEvent(deviceId, 'model_selection_response', {
          correlation_id: correlationId,
          success: true,
        })
      } catch (error) {
        console.error('[MobileRelay] Model selection failed:', error)
        this.sendDeviceEvent(deviceId, 'model_selection_response', {
          correlation_id: correlationId,
          error: 'No se pudo aplicar el modelo en Desktop. Inténtalo de nuevo.',
        })
      }
      return
    }
    if (message.type === 'BROWSER_LIVE_CONTROL') {
      const deviceId = message.source_device_id
      if (
        typeof deviceId !== 'string'
        || !DEVICE_ID_PATTERN.test(deviceId)
        || !isRecord(message.payload)
        || typeof message.payload.paused !== 'boolean'
      ) {
        throw new Error('Relay browser live-view control is invalid.')
      }
      if (message.payload.paused) this.pausedBrowserDevices.add(deviceId)
      else this.pausedBrowserDevices.delete(deviceId)
      return
    }
    if (message.type === 'SUBAGENT_QUERY') {
      const deviceId = message.source_device_id
      const payload = message.payload
      if (
        typeof deviceId !== 'string'
        || !DEVICE_ID_PATTERN.test(deviceId)
        || !isRecord(payload)
        || typeof payload.action !== 'string'
        || !['list_profiles', 'get_status', 'chat'].includes(payload.action)
        || typeof payload.correlation_id !== 'string'
        || !/^[A-Za-z0-9-]{10,64}$/.test(payload.correlation_id)
        || (payload.profile_id !== undefined
          && (typeof payload.profile_id !== 'string'
            || !/^[a-z0-9][a-z0-9_-]{1,39}$/.test(payload.profile_id)))
        || (payload.action === 'chat'
          && (typeof payload.profile_id !== 'string'
            || typeof payload.message !== 'string'
            || payload.message.trim().length === 0
            || payload.message.length > 4000))
      ) {
        throw new Error('Relay mobile subagent request is invalid.')
      }
      const action = payload.action as 'list_profiles' | 'get_status' | 'chat'
      const query = {
        ...(typeof payload.profile_id === 'string'
          ? { profile_id: payload.profile_id }
          : {}),
        ...(typeof payload.message === 'string'
          ? { message: payload.message }
          : {}),
      }
      try {
        const result = await this.handlers.queryMobileSubagent(action, query)
        this.sendDeviceEvent(deviceId, 'subagent_response', {
          correlation_id: payload.correlation_id,
          result,
        })
      } catch (error) {
        console.error('[MobileRelay] Subagent request failed:', error)
        this.sendDeviceEvent(deviceId, 'subagent_response', {
          correlation_id: payload.correlation_id,
          error: 'No se pudo completar la solicitud al subagente. Inténtalo de nuevo.',
        })
      }
      return
    }
    if (message.type === 'VOICE_MESSAGE') {
      await this.handleMobileVoiceMessage(message)
      return
    }
    if (message.type === 'CONFIRMATION_RESPONSE') {
      if (
        !DEVICE_ID_PATTERN.test(String(message.source_device_id ?? ''))
        || !isRecord(message.payload)
        || typeof message.payload.request_id !== 'string'
        || !/^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(message.payload.request_id)
        || typeof message.payload.approved !== 'boolean'
      ) {
        throw new Error('Relay mobile confirmation response is invalid.')
      }
      const accepted = await this.handlers.receiveMobileConfirmation(
        message.source_device_id as string,
        message.payload.request_id,
        message.payload.approved,
      )
      if (!accepted) {
        this.sendDeviceEvent(message.source_device_id as string, 'error', {
          message: 'This confirmation is no longer pending for this device.',
        })
      }
    }
  }

  private async handleMobileVoiceMessage(message: RelayMessage): Promise<void> {
    const deviceId = message.source_device_id
    const envelope = message.payload
    if (
      typeof deviceId !== 'string'
      || !DEVICE_ID_PATTERN.test(deviceId)
      || !isRecord(envelope)
      || typeof envelope.voice_type !== 'string'
      || !MOBILE_VOICE_TYPES.has(envelope.voice_type)
      || !isRecord(envelope.voice_payload)
    ) {
      throw new Error('Relay mobile voice message is invalid.')
    }
    const voiceType = envelope.voice_type
    const payload = envelope.voice_payload
    const mobileSessionId = payload.session_id
    if (typeof mobileSessionId !== 'string' || !VOICE_SESSION_ID_PATTERN.test(mobileSessionId)) {
      throw new Error('Relay mobile voice session is invalid.')
    }

    if (voiceType === 'VOICE_SESSION_START') {
      this.closeDeviceVoiceSession(deviceId)
      const relaySessionId = this.relayVoiceSessionId(deviceId, mobileSessionId)
      const forwardedPayload = {
        ...payload,
        session_id: relaySessionId,
        // The phone owns microphone capture. A relayed client is never allowed
        // to open the Desktop microphone by asking for server audio.
        server_audio: false,
      }
      if (!this.handlers.receiveMobileVoice(deviceId, voiceType, forwardedPayload)) {
        this.sendVoiceError(
          deviceId,
          mobileSessionId,
          'VOICE_DESKTOP_OFFLINE',
          'HELIX Desktop is not connected to the agent.',
        )
        return
      }
      this.voiceSessions.set(relaySessionId, {
        deviceId,
        mobileSessionId,
        relaySessionId,
        startedAt: Date.now(),
      })
      this.voiceSessionByDevice.set(deviceId, relaySessionId)
      return
    }

    const relaySessionId = this.voiceSessionByDevice.get(deviceId)
    const session = relaySessionId ? this.voiceSessions.get(relaySessionId) : undefined
    if (!session || session.mobileSessionId !== mobileSessionId) {
      this.sendVoiceError(
        deviceId,
        mobileSessionId,
        'VOICE_SESSION_NOT_FOUND',
        'The mobile voice session is no longer active. Start a new session.',
      )
      return
    }
    if (!this.handlers.receiveMobileVoice(deviceId, voiceType, {
      ...payload,
      session_id: session.relaySessionId,
      ...(voiceType === 'VOICE_AUDIO_CHUNK' ? { channels: 1 } : {}),
    })) {
      this.sendVoiceError(
        deviceId,
        mobileSessionId,
        'VOICE_DESKTOP_OFFLINE',
        'HELIX Desktop is not connected to the agent.',
      )
    }
  }

  private closeDeviceVoiceSession(deviceId: string): void {
    const relaySessionId = this.voiceSessionByDevice.get(deviceId)
    if (!relaySessionId) return
    const session = this.voiceSessions.get(relaySessionId)
    this.voiceSessions.delete(relaySessionId)
    this.voiceSessionByDevice.delete(deviceId)
    if (!session) return
    try {
      this.handlers.receiveMobileVoice(deviceId, 'VOICE_SESSION_STOP', {
        session_id: session.relaySessionId,
      })
    } catch (error) {
      console.error('[MobileRelay] Could not close the previous voice session:', error)
    }
  }

  private relayVoiceSessionId(deviceId: string, mobileSessionId: string): string {
    const suffix = createHash('sha256')
      .update(`${deviceId}\u0000${mobileSessionId}`)
      .digest('hex')
      .slice(0, 40)
    return `m_${deviceId.slice(0, 8)}_${suffix}`
  }

  private sendVoiceEvent(message: {
    type: string
    payload: Record<string, unknown>
  }): void {
    if (!SERVER_VOICE_TYPES.has(message.type) || !isRecord(message.payload)) return
    const relaySessionId = message.payload.session_id
    if (typeof relaySessionId !== 'string') return
    const session = this.voiceSessions.get(relaySessionId)
    if (!session) return
    const voicePayload = {
      ...message.payload,
      session_id: session.mobileSessionId,
    }
    this.sendDeviceEvent(session.deviceId, 'VOICE_MESSAGE', {
      voice_type: message.type,
      voice_payload: voicePayload,
    })
    if (message.type === 'VOICE_SESSION_CLOSED') {
      this.voiceSessions.delete(session.relaySessionId)
      if (this.voiceSessionByDevice.get(session.deviceId) === session.relaySessionId) {
        this.voiceSessionByDevice.delete(session.deviceId)
      }
    }
  }

  private sendVoiceError(
    deviceId: string,
    mobileSessionId: string,
    code: string,
    message: string,
  ): void {
    this.sendDeviceEvent(deviceId, 'VOICE_MESSAGE', {
      voice_type: 'VOICE_ERROR',
      voice_payload: {
        session_id: mobileSessionId,
        code,
        message,
        recoverable: true,
      },
    })
  }

  private sendDeviceEvent(
    deviceId: string,
    type: string,
    payload: Record<string, unknown>,
  ): void {
    if (!this.connected || !this.socket) return
    this.socket.send(JSON.stringify({
      type,
      target_device_id: deviceId,
      payload,
    }))
  }
}
