import { DurableObject } from 'cloudflare:workers'

const ROOM_ID_PATTERN = /^[A-Za-z0-9_-]{20,64}$/
const DEVICE_ID_PATTERN = /^[A-Za-z0-9_-]{20,64}$/
const MAX_MESSAGE_BYTES = 1024 * 1024
const MAX_MOBILE_TEXT_LENGTH = 50_000
const MAX_MOBILE_HISTORY_MESSAGES = 40
const MAX_MOBILE_HISTORY_CHARACTERS = 40_000
type MobileDesktopControlType =
  | 'DESKTOP_STREAM_START'
  | 'DESKTOP_STREAM_STOP'
  | 'REMOTE_CONTROL_MOUSE'
  | 'REMOTE_CONTROL_KEYBOARD'

const MOBILE_DESKTOP_CONTROL_TYPES = new Set<MobileDesktopControlType>([
  'DESKTOP_STREAM_START',
  'DESKTOP_STREAM_STOP',
  'REMOTE_CONTROL_MOUSE',
  'REMOTE_CONTROL_KEYBOARD',
])
const REMOTE_MOUSE_ACTIONS = new Set([
  'move',
  'click',
  'double_click',
  'right_click',
  'drag',
  'scroll',
])
const REMOTE_MOUSE_BUTTONS = new Set(['left', 'middle', 'right'])
const REMOTE_KEYBOARD_KEYS = new Set([
  'enter',
  'tab',
  'esc',
  'backspace',
  'space',
  'up',
  'down',
  'left',
  'right',
  'home',
  'end',
  'delete',
  'return',
])
const CONFIRMATION_ID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i
const PAIRING_TTL_SECONDS = 5 * 60
const PENDING_TTL_SECONDS = 5 * 60
const DESKTOP_TO_MOBILE_TYPES = new Set([
  'agent_message',
  'status_update',
  'task_update',
  'confirmation_request',
  'confirmation_resolved',
  'user_question',
  'user_question_resolved',
  'error',
  'skills_response',
  'models_response',
  'model_selection_response',
  'subagent_response',
  'browser_frame',
  'desktop_frame',
  'VOICE_MESSAGE',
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

const VOICE_SERVER_FIELDS = new Set([
  'session_id',
  'state',
  'reason',
  'mode',
  'conversation_id',
  'muted',
  'awaiting_agent',
  'previous',
  'server_audio',
  'sample_rate',
  'stt',
  'tts',
  'local_only',
  'confirmation_ttl_seconds',
  'policy',
  'text',
  'speech_text',
  'had_code',
  'kinds',
  'task_id',
  'level',
  'index',
  'segment_index',
  'audio_base64',
  'mime_type',
  'duration_ms',
  'segment_count',
  'total_duration_ms',
  'expects_playback',
  'preserve_state',
  'request_id',
  'action',
  'what_will_change',
  'why',
  'expires_in_seconds',
  'code',
  'message',
  'recoverable',
  'committed_text',
  'during',
  'final',
  'empty',
  'error',
])
const VOICE_SESSION_ID_PATTERN = /^[A-Za-z0-9_-]{8,64}$/
const VOICE_SAMPLE_RATES = new Set([8000, 16000, 22050, 24000, 32000, 44100, 48000])
const MAX_VOICE_CHUNK_BASE64 = 300_000
const MAX_VOICE_TEXT = 20_000
const MAX_VOICE_OUTPUT_AUDIO = 900_000

interface Env {
  ROOMS: DurableObjectNamespace<RelayRoom>
}

interface PendingPairing {
  [key: string]: string | number
  request_id: string
  device_name: string
  created_at: number
  expires_at: number
}

interface Device {
  [key: string]: string | number
  device_id: string
  device_name: string
  created_at: number
}

interface SocketAttachment {
  role: 'desktop' | 'pending' | 'mobile'
  requestId?: string
  deviceId?: string
  deviceName?: string
}

function jsonResponse(body: unknown, status = 200): Response {
  return Response.json(body, { status, headers: { 'Cache-Control': 'no-store' } })
}

function bearerToken(request: Request): string {
  const authorization = request.headers.get('Authorization') ?? ''
  return authorization.startsWith('Bearer ') ? authorization.slice(7).trim() : ''
}

function bytesToBase64Url(bytes: Uint8Array): string {
  let binary = ''
  for (const byte of bytes) binary += String.fromCharCode(byte)
  return btoa(binary).replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/, '')
}

function randomToken(): string {
  return bytesToBase64Url(crypto.getRandomValues(new Uint8Array(32)))
}

async function digest(value: string): Promise<string> {
  const bytes = new TextEncoder().encode(value)
  const hash = await crypto.subtle.digest('SHA-256', bytes)
  return bytesToBase64Url(new Uint8Array(hash))
}

function isUpgrade(request: Request): boolean {
  return request.headers.get('Upgrade')?.toLowerCase() === 'websocket'
}

function validMessage(data: unknown): data is string | ArrayBuffer {
  return typeof data === 'string' || data instanceof ArrayBuffer
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

function isMobileDesktopControlType(value: unknown): value is MobileDesktopControlType {
  return typeof value === 'string'
    && MOBILE_DESKTOP_CONTROL_TYPES.has(value as MobileDesktopControlType)
}

function messageText(data: string | ArrayBuffer): string {
  return typeof data === 'string' ? data : new TextDecoder().decode(data)
}

function optionalIndex(value: unknown): number | undefined | null {
  if (value === undefined) return undefined
  if (!Number.isInteger(value) || (value as number) < 0 || (value as number) > 100_000) {
    return null
  }
  return value as number
}

function sanitizeVoicePayload(
  voiceType: string,
  payload: Record<string, unknown>,
): Record<string, unknown> | null {
  const sessionId = payload.session_id
  if (typeof sessionId !== 'string' || !VOICE_SESSION_ID_PATTERN.test(sessionId)) {
    return null
  }
  if (voiceType === 'VOICE_SESSION_START') {
    const mode = payload.mode
    const language = payload.language
    const voiceId = payload.voice_id
    const silenceMs = payload.silence_ms
    const maxUtteranceMs = payload.max_utterance_ms
    const sampleRate = payload.sample_rate
    const vadThreshold = payload.vad_threshold
    if (
      (mode !== undefined && mode !== 'live' && mode !== 'normal')
      || (language !== undefined
        && (typeof language !== 'string'
          || !/^[A-Za-z]{2,8}(?:[-_][A-Za-z0-9]{2,8})?$/.test(language)))
      || (voiceId !== undefined && (typeof voiceId !== 'string' || voiceId.length > 256))
      || (silenceMs !== undefined
        && (!Number.isInteger(silenceMs) || (silenceMs as number) < 200 || (silenceMs as number) > 4000))
      || (maxUtteranceMs !== undefined
        && (!Number.isInteger(maxUtteranceMs)
          || (maxUtteranceMs as number) < 1000
          || (maxUtteranceMs as number) > 120_000))
      || (sampleRate !== undefined
        && (!Number.isInteger(sampleRate) || !VOICE_SAMPLE_RATES.has(sampleRate as number)))
      || (vadThreshold !== undefined
        && (typeof vadThreshold !== 'number' || !Number.isFinite(vadThreshold)
          || vadThreshold < 0 || vadThreshold > 1))
      || (payload.tts_enabled !== undefined && typeof payload.tts_enabled !== 'boolean')
    ) {
      return null
    }
    return {
      session_id: sessionId,
      mode: typeof mode === 'string' ? mode : 'live',
      // Audio capture always happens on the phone; the relay never grants
      // remote access to the Desktop microphone.
      server_audio: false,
      ...(typeof language === 'string' ? { language } : {}),
      ...(typeof voiceId === 'string' ? { voice_id: voiceId } : {}),
      ...(typeof silenceMs === 'number' ? { silence_ms: silenceMs } : {}),
      ...(typeof maxUtteranceMs === 'number' ? { max_utterance_ms: maxUtteranceMs } : {}),
      ...(typeof sampleRate === 'number' ? { sample_rate: sampleRate } : {}),
      ...(typeof vadThreshold === 'number' ? { vad_threshold: vadThreshold } : {}),
      ...(typeof payload.tts_enabled === 'boolean' ? { tts_enabled: payload.tts_enabled } : {}),
    }
  }

  if (voiceType === 'VOICE_AUDIO_CHUNK') {
    const audio = payload.audio_base64
    const sampleRate = payload.sample_rate
    const channels = payload.channels
    if (
      typeof audio !== 'string'
      || audio.length === 0
      || audio.length > MAX_VOICE_CHUNK_BASE64
      || !/^[A-Za-z0-9+/]+={0,2}$/.test(audio)
      || !Number.isInteger(sampleRate)
      || !VOICE_SAMPLE_RATES.has(sampleRate as number)
      || channels !== 1
    ) {
      return null
    }
    return {
      session_id: sessionId,
      audio_base64: audio,
      sample_rate: sampleRate,
      channels: 1,
    }
  }

  if (voiceType === 'VOICE_CONFIRMATION_TEXT') {
    const text = payload.text
    const requestId = payload.request_id
    if (
      typeof text !== 'string'
      || text.trim().length === 0
      || text.length > MAX_VOICE_TEXT
      || (requestId !== undefined
        && (typeof requestId !== 'string' || !CONFIRMATION_ID_PATTERN.test(requestId)))
    ) {
      return null
    }
    return {
      session_id: sessionId,
      text,
      ...(typeof requestId === 'string' ? { request_id: requestId } : {}),
    }
  }

  if (voiceType === 'VOICE_CONFIRMATION') {
    const decision = payload.decision
    const instructions = payload.instructions
    const requestId = payload.request_id
    if (
      typeof decision !== 'string'
      || !['approve', 'reject', 'modify'].includes(decision)
      || (instructions !== undefined
        && (typeof instructions !== 'string' || instructions.length > 2000))
      || (requestId !== undefined
        && (typeof requestId !== 'string' || !CONFIRMATION_ID_PATTERN.test(requestId)))
      || (decision === 'modify'
        && (typeof instructions !== 'string' || instructions.trim().length === 0))
    ) {
      return null
    }
    return {
      session_id: sessionId,
      decision,
      ...(typeof instructions === 'string' ? { instructions } : {}),
      ...(typeof requestId === 'string' ? { request_id: requestId } : {}),
    }
  }

  if (voiceType === 'VOICE_PLAYBACK_PROGRESS' || voiceType === 'VOICE_PLAYBACK_DONE') {
    const index = optionalIndex(payload.last_index ?? payload.index)
    if (index === null) return null
    if (
      voiceType === 'VOICE_PLAYBACK_DONE'
      && payload.interrupted !== undefined
      && typeof payload.interrupted !== 'boolean'
    ) {
      return null
    }
    return {
      session_id: sessionId,
      ...(typeof index === 'number' ? { last_index: index } : {}),
      ...(typeof payload.interrupted === 'boolean' ? { interrupted: payload.interrupted } : {}),
    }
  }

  return { session_id: sessionId }
}

function sanitizeServerVoicePayload(
  voiceType: unknown,
  value: unknown,
): Record<string, unknown> | null {
  if (typeof voiceType !== 'string' || !SERVER_VOICE_TYPES.has(voiceType) || !isRecord(value)) {
    return null
  }
  const sessionId = value.session_id
  if (typeof sessionId !== 'string' || !VOICE_SESSION_ID_PATTERN.test(sessionId)) {
    return null
  }
  if (voiceType === 'VOICE_AUDIO_SEGMENT') {
    const audio = value.audio_base64
    if (
      audio !== undefined
      && (typeof audio !== 'string'
        || audio.length > MAX_VOICE_OUTPUT_AUDIO
        || !/^[A-Za-z0-9+/]+={0,2}$/.test(audio))
    ) {
      return null
    }
  }
  const safePayload: Record<string, unknown> = { session_id: sessionId }
  for (const [key, field] of Object.entries(value)) {
    if (key !== 'session_id' && VOICE_SERVER_FIELDS.has(key)) safePayload[key] = field
  }
  return safePayload
}

export function sanitizeMobileVoiceMessage(
  voiceType: unknown,
  payload: unknown,
  deviceId: string,
  deviceName = 'HELIX Mobile',
): {
  type: 'VOICE_MESSAGE'
  payload: { voice_type: string; voice_payload: Record<string, unknown> }
  source_device_id: string
  source_device_name: string
} | null {
  if (
    typeof voiceType !== 'string'
    || !MOBILE_VOICE_TYPES.has(voiceType)
    || !DEVICE_ID_PATTERN.test(deviceId)
    || !isRecord(payload)
  ) {
    return null
  }
  const voicePayload = sanitizeVoicePayload(voiceType, payload)
  if (!voicePayload) return null
  return {
    type: 'VOICE_MESSAGE',
    payload: { voice_type: voiceType, voice_payload: voicePayload },
    source_device_id: deviceId,
    source_device_name: deviceName,
  }
}

export function sanitizeMobileMessage(
  message: {
    type?: unknown
    payload?: unknown
    request_id?: unknown
  },
  deviceId: string,
  deviceName = 'HELIX Mobile',
): {
  type:
    | 'USER_TEXT'
    | 'PING'
    | 'CONFIRMATION_RESPONSE'
    | 'USER_QUESTION_ANSWER'
    | 'SKILLS_REQUEST'
    | 'MODELS_REQUEST'
    | 'MODEL_SELECTION_REQUEST'
    | 'SUBAGENT_QUERY'
    | 'BROWSER_LIVE_CONTROL'
    | 'DESKTOP_STREAM_START'
    | 'DESKTOP_STREAM_STOP'
    | 'REMOTE_CONTROL_MOUSE'
    | 'REMOTE_CONTROL_KEYBOARD'
    | 'VOICE_MESSAGE'
  payload: Record<string, unknown>
  source_device_id: string
  source_device_name: string
} | null {
  const payload = message.payload
  if (
    (message.type !== 'USER_TEXT'
      && message.type !== 'PING'
      && message.type !== 'CONFIRMATION_RESPONSE'
      && message.type !== 'USER_QUESTION_ANSWER'
      && message.type !== 'SKILLS_REQUEST'
      && message.type !== 'MODELS_REQUEST'
      && message.type !== 'MODEL_SELECTION_REQUEST'
      && message.type !== 'SUBAGENT_QUERY'
      && message.type !== 'BROWSER_LIVE_CONTROL'
      && !isMobileDesktopControlType(message.type)
      && message.type !== 'VOICE_MESSAGE')
    || message.request_id !== undefined
    || !DEVICE_ID_PATTERN.test(deviceId)
    || !payload
    || typeof payload !== 'object'
    || Array.isArray(payload)
  ) {
    return null
  }
  if (message.type === 'PING') {
    if (Object.keys(payload).length > 0) return null
    return {
      type: 'PING',
      payload: {},
      source_device_id: deviceId,
      source_device_name: deviceName,
    }
  }
  if (message.type === 'SKILLS_REQUEST') {
    return {
      type: 'SKILLS_REQUEST',
      payload: {},
      source_device_id: deviceId,
      source_device_name: deviceName,
    }
  }
  if (message.type === 'MODELS_REQUEST') {
    const correlationId = (payload as Record<string, unknown>).correlation_id
    if (
      typeof correlationId !== 'string'
      || !/^[A-Za-z0-9-]{10,64}$/.test(correlationId)
    ) {
      return null
    }
    return {
      type: 'MODELS_REQUEST',
      payload: { correlation_id: correlationId },
      source_device_id: deviceId,
      source_device_name: deviceName,
    }
  }
  if (message.type === 'MODEL_SELECTION_REQUEST') {
    const selection = payload as Record<string, unknown>
    const correlationId = selection.correlation_id
    const modelId = selection.model_id
    const providerId = selection.provider_id
    if (
      typeof correlationId !== 'string'
      || !/^[A-Za-z0-9-]{10,64}$/.test(correlationId)
      || typeof modelId !== 'string'
      || modelId.length === 0
      || modelId.length > 120
      || /[\u0000-\u001f\u007f]/.test(modelId)
      || typeof providerId !== 'string'
      || !['copilot', 'opencode', 'claude_code', 'openai_codex', 'antigravity'].includes(providerId)
    ) {
      return null
    }
    return {
      type: 'MODEL_SELECTION_REQUEST',
      payload: {
        correlation_id: correlationId,
        model_id: modelId,
        provider_id: providerId,
      },
      source_device_id: deviceId,
      source_device_name: deviceName,
    }
  }
  if (message.type === 'VOICE_MESSAGE') {
    const voiceType = (payload as Record<string, unknown>).voice_type
    const voicePayload = (payload as Record<string, unknown>).voice_payload
    return sanitizeMobileVoiceMessage(voiceType, voicePayload, deviceId, deviceName)
  }
  if (message.type === 'BROWSER_LIVE_CONTROL') {
    const paused = (payload as Record<string, unknown>).paused
    if (typeof paused !== 'boolean') return null
    return {
      type: 'BROWSER_LIVE_CONTROL',
      payload: { paused },
      source_device_id: deviceId,
      source_device_name: deviceName,
    }
  }
  if (isMobileDesktopControlType(message.type)) {
    const controlPayload = payload as Record<string, unknown>
    const sourceDeviceId = controlPayload.source_device_id
    if (sourceDeviceId !== undefined && sourceDeviceId !== deviceId) return null

    if (message.type === 'DESKTOP_STREAM_START') {
      const fps = controlPayload.fps
      if (!Number.isInteger(fps) || (fps as number) < 1 || (fps as number) > 30) {
        return null
      }
      return {
        type: message.type,
        payload: { fps },
        source_device_id: deviceId,
        source_device_name: deviceName,
      }
    }

    if (message.type === 'DESKTOP_STREAM_STOP') {
      return {
        type: message.type,
        payload: {},
        source_device_id: deviceId,
        source_device_name: deviceName,
      }
    }

    if (message.type === 'REMOTE_CONTROL_MOUSE') {
      const action = controlPayload.action
      const xRatio = controlPayload.x_ratio
      const yRatio = controlPayload.y_ratio
      const button = controlPayload.button
      const amount = controlPayload.amount
      if (
        typeof action !== 'string'
        || !REMOTE_MOUSE_ACTIONS.has(action)
        || typeof xRatio !== 'number'
        || !Number.isFinite(xRatio)
        || xRatio < 0
        || xRatio > 1
        || typeof yRatio !== 'number'
        || !Number.isFinite(yRatio)
        || yRatio < 0
        || yRatio > 1
        || (button !== undefined
          && (typeof button !== 'string' || !REMOTE_MOUSE_BUTTONS.has(button)))
        || (amount !== undefined
          && (!Number.isInteger(amount) || (amount as number) < -10 || (amount as number) > 10))
      ) {
        return null
      }
      return {
        type: message.type,
        payload: {
          action,
          x_ratio: xRatio,
          y_ratio: yRatio,
          ...(typeof button === 'string' ? { button } : {}),
          ...(typeof amount === 'number' ? { amount } : {}),
        },
        source_device_id: deviceId,
        source_device_name: deviceName,
      }
    }

    const text = controlPayload.text
    const key = controlPayload.key
    if (
      (typeof text === 'string' && (text.length === 0 || text.length > 1000))
      || (typeof key === 'string' && !REMOTE_KEYBOARD_KEYS.has(key.toLowerCase().trim()))
      || (text !== undefined && typeof text !== 'string')
      || (key !== undefined && typeof key !== 'string')
      || ((text === undefined) === (key === undefined))
    ) {
      return null
    }
    return {
      type: message.type,
      payload: {
        ...(typeof text === 'string' ? { text } : {}),
        ...(typeof key === 'string' ? { key: key.toLowerCase().trim() } : {}),
      },
      source_device_id: deviceId,
      source_device_name: deviceName,
    }
  }
  if (message.type === 'SUBAGENT_QUERY') {
    const value = payload as Record<string, unknown>
    const action = value.action
    const correlationId = value.correlation_id
    const profileId = value.profile_id
    const text = value.message
    if (
      typeof action !== 'string'
      || !['list_profiles', 'get_status', 'chat'].includes(action)
      || typeof correlationId !== 'string'
      || !/^[A-Za-z0-9-]{10,64}$/.test(correlationId)
      || (profileId !== undefined
        && (typeof profileId !== 'string'
          || !/^[a-z0-9][a-z0-9_-]{1,39}$/.test(profileId)))
      || (action === 'chat'
        && (typeof profileId !== 'string'
          || typeof text !== 'string'
          || text.trim().length === 0
          || text.length > 4000))
    ) {
      return null
    }
    return {
      type: 'SUBAGENT_QUERY',
      payload: {
        action,
        correlation_id: correlationId,
        ...(typeof profileId === 'string' ? { profile_id: profileId } : {}),
        ...(typeof text === 'string' ? { message: text } : {}),
      },
      source_device_id: deviceId,
      source_device_name: deviceName,
    }
  }
  if (message.type === 'CONFIRMATION_RESPONSE') {
    const requestId = (payload as Record<string, unknown>).request_id
    const approved = (payload as Record<string, unknown>).approved
    if (
      typeof requestId !== 'string'
      || !CONFIRMATION_ID_PATTERN.test(requestId)
      || typeof approved !== 'boolean'
    ) {
      return null
    }
    return {
      type: 'CONFIRMATION_RESPONSE',
      payload: { request_id: requestId, approved },
      source_device_id: deviceId,
      source_device_name: deviceName,
    }
  }
  if (message.type === 'USER_QUESTION_ANSWER') {
    const requestId = (payload as Record<string, unknown>).request_id
    const key = (payload as Record<string, unknown>).key
    const text = (payload as Record<string, unknown>).text
    if (
      typeof requestId !== 'string'
      || !CONFIRMATION_ID_PATTERN.test(requestId)
      || typeof key !== 'string'
      || !/^[a-z]$/.test(key)
      || typeof text !== 'string'
      || text.length > 4000
    ) {
      return null
    }
    return {
      type: 'USER_QUESTION_ANSWER',
      payload: {
        request_id: requestId,
        key,
        text,
        answered_by: 'mobile',
      },
      source_device_id: deviceId,
      source_device_name: deviceName,
    }
  }
  if (message.type !== 'USER_TEXT') return null
  const rawText = (payload as Record<string, unknown>).text
  if (
    typeof rawText !== 'string'
    || rawText.trim().length === 0
    || rawText.length > MAX_MOBILE_TEXT_LENGTH
  ) {
    return null
  }
  const rawModel = (payload as Record<string, unknown>).model
  const safeModel = typeof rawModel === 'string' && rawModel.length < 120 ? rawModel : undefined
  const rawHistory =
    (payload as Record<string, unknown>).conversation_history ?? []
  if (!Array.isArray(rawHistory) || rawHistory.length > MAX_MOBILE_HISTORY_MESSAGES) {
    return null
  }
  let historyCharacters = 0
  const safeHistory: Array<{ role: string; content: string }> = []
  for (const entry of rawHistory) {
    if (
      !isRecord(entry)
      || (entry.role !== 'user' && entry.role !== 'assistant')
      || typeof entry.content !== 'string'
      || entry.content.length > 4000
    ) {
      return null
    }
    historyCharacters += entry.content.length
    if (historyCharacters > MAX_MOBILE_HISTORY_CHARACTERS) return null
    safeHistory.push({ role: entry.role, content: entry.content })
  }
  const mobileShellCommand = (payload as Record<string, unknown>).mobile_shell_command
  if (mobileShellCommand !== undefined && typeof mobileShellCommand !== 'boolean') {
    return null
  }

  return {
    type: 'USER_TEXT',
    payload: {
      text: rawText,
      conversation_id: `mobile_${deviceId}`,
      conversation_history: safeHistory,
      ...(safeModel ? { model: safeModel } : {}),
      ...(mobileShellCommand === true ? { mobile_shell_command: true } : {}),
    },
    source_device_id: deviceId,
    source_device_name: deviceName,
  }
}

export function sanitizeDesktopMessage(
  message: {
    type?: unknown
    payload?: unknown
    target_device_id?: unknown
  },
): {
  type: string
  payload: Record<string, unknown>
  target_device_id: string
} | null {
  if (
    typeof message.type !== 'string'
    || !DESKTOP_TO_MOBILE_TYPES.has(message.type)
    || typeof message.target_device_id !== 'string'
    || !DEVICE_ID_PATTERN.test(message.target_device_id)
    || !message.payload
    || typeof message.payload !== 'object'
    || Array.isArray(message.payload)
  ) {
    return null
  }
  const payload = message.payload as Record<string, unknown>
  if (message.type === 'user_question') {
    const questionId = payload.id
    const question = payload.question
    const options = payload.options
    const conversationId = payload.conversation_id
    if (
      typeof questionId !== 'string'
      || !CONFIRMATION_ID_PATTERN.test(questionId)
      || typeof question !== 'string'
      || question.trim().length === 0
      || question.length > 2000
      || conversationId !== `mobile_${message.target_device_id}`
      || !Array.isArray(options)
      || options.length < 1
      || options.length > 10
    ) {
      return null
    }
    const safeOptions: Array<{ key: string; label: string; free_text: boolean }> = []
    for (const option of options) {
      if (
        !isRecord(option)
        || typeof option.key !== 'string'
        || !/^[a-z]$/.test(option.key)
        || typeof option.label !== 'string'
        || option.label.trim().length === 0
        || option.label.length > 300
        || typeof option.free_text !== 'boolean'
      ) {
        return null
      }
      safeOptions.push({
        key: option.key,
        label: option.label,
        free_text: option.free_text,
      })
    }
    return {
      type: message.type,
      payload: {
        id: questionId,
        question,
        options: safeOptions,
        allow_free_text: payload.allow_free_text === true,
        conversation_id: conversationId,
      },
      target_device_id: message.target_device_id,
    }
  }
  if (message.type === 'user_question_resolved') {
    const requestId = payload.request_id
    const status = payload.status
    const conversationId = payload.conversation_id
    const answer = payload.answer
    if (
      typeof requestId !== 'string'
      || !CONFIRMATION_ID_PATTERN.test(requestId)
      || !['answered', 'expired'].includes(String(status))
      || conversationId !== `mobile_${message.target_device_id}`
      || (answer !== undefined && (typeof answer !== 'string' || answer.length > 4000))
    ) {
      return null
    }
    return {
      type: message.type,
      payload: {
        request_id: requestId,
        status,
        ...(typeof answer === 'string' ? { answer } : {}),
        conversation_id: conversationId,
      },
      target_device_id: message.target_device_id,
    }
  }
  if (message.type === 'model_selection_response') {
    const correlationId = payload.correlation_id
    const error = payload.error
    const success = payload.success
    if (
      typeof correlationId !== 'string'
      || !/^[A-Za-z0-9-]{10,64}$/.test(correlationId)
      || (error !== undefined && (typeof error !== 'string' || error.length > 500))
      || (success !== undefined && typeof success !== 'boolean')
      || (error === undefined && success !== true)
      || (error !== undefined && success !== undefined)
    ) {
      return null
    }
    return {
      type: message.type,
      payload: {
        correlation_id: correlationId,
        ...(success === true ? { success: true } : {}),
        ...(typeof error === 'string' ? { error } : {}),
      },
      target_device_id: message.target_device_id as string,
    }
  }
  if (message.type === 'models_response') {
    const correlationId = payload.correlation_id
    const error = payload.error
    const models = payload.models
    if (
      typeof correlationId !== 'string'
      || !/^[A-Za-z0-9-]{10,64}$/.test(correlationId)
      || (error !== undefined && (typeof error !== 'string' || error.length > 500))
      || (models !== undefined && (!Array.isArray(models) || models.length > 200))
      || (error === undefined && models === undefined)
    ) {
      return null
    }
    const safeModels: Array<{
      id: string
      provider: string
      display_name: string
      capabilities?: { cost_tier: string }
    }> = []
    for (const model of models ?? []) {
      if (!isRecord(model)) return null
      const { id, provider, display_name: displayName, capabilities } = model
      const costTier = isRecord(capabilities) ? capabilities.cost_tier : undefined
      if (
        typeof id !== 'string'
        || id.length === 0
        || id.length > 120
        || /[\u0000-\u001f\u007f]/.test(id)
        || typeof provider !== 'string'
        || !['copilot', 'opencode', 'claude_code', 'openai_codex', 'antigravity'].includes(provider)
        || typeof displayName !== 'string'
        || displayName.length === 0
        || displayName.length > 120
        || (costTier !== undefined
          && (typeof costTier !== 'string' || costTier.length > 40))
      ) {
        return null
      }
      safeModels.push({
        id,
        provider,
        display_name: displayName,
        ...(typeof costTier === 'string'
          ? { capabilities: { cost_tier: costTier } }
          : {}),
      })
    }
    return {
      type: message.type,
      payload: {
        correlation_id: correlationId,
        ...(typeof error === 'string' ? { error } : {}),
        ...(models !== undefined ? { models: safeModels } : {}),
      },
      target_device_id: message.target_device_id as string,
    }
  }
  if (message.type === 'VOICE_MESSAGE') {
    const voiceType = payload.voice_type
    const voicePayload = sanitizeServerVoicePayload(voiceType, payload.voice_payload)
    if (!voicePayload) return null
    return {
      type: 'VOICE_MESSAGE',
      payload: {
        voice_type: voiceType as string,
        voice_payload: voicePayload,
      },
      target_device_id: message.target_device_id,
    }
  }
  if (message.type === 'subagent_response') {
    const correlationId = payload.correlation_id
    const error = payload.error
    const result = payload.result
    if (
      typeof correlationId !== 'string'
      || !/^[A-Za-z0-9-]{10,64}$/.test(correlationId)
      || (error !== undefined && (typeof error !== 'string' || error.length > 500))
      || (result !== undefined && !isRecord(result))
    ) {
      return null
    }
    return {
      type: message.type,
      payload: {
        correlation_id: correlationId,
        ...(typeof error === 'string' ? { error } : {}),
        ...(isRecord(result) ? { result } : {}),
      },
      target_device_id: message.target_device_id,
    }
  }
  if (message.type === 'browser_frame') {
    const conversationId = payload.conversation_id
    const mimeType = payload.mime_type
    const imageBase64 = payload.image_base64
    if (
      conversationId !== `mobile_${message.target_device_id}`
      || mimeType !== 'image/jpeg'
      || typeof imageBase64 !== 'string'
      || imageBase64.length > 800_000
      || !/^[A-Za-z0-9+/]+={0,2}$/.test(imageBase64)
    ) {
      return null
    }
    return {
      type: message.type,
      payload: {
        conversation_id: conversationId,
        mime_type: mimeType,
        image_base64: imageBase64,
      },
      target_device_id: message.target_device_id,
    }
  }
  if (message.type === 'desktop_frame') {
    const sourceDeviceId = payload.source_device_id
    const mimeType = payload.mime_type
    const imageBase64 = payload.image_base64
    if (
      sourceDeviceId !== message.target_device_id
      || mimeType !== 'image/jpeg'
      || typeof imageBase64 !== 'string'
      || imageBase64.length > 800_000
      || !/^[A-Za-z0-9+/]+={0,2}$/.test(imageBase64)
    ) {
      return null
    }
    return {
      type: message.type,
      payload: {
        source_device_id: sourceDeviceId,
        mime_type: mimeType,
        image_base64: imageBase64,
      },
      target_device_id: message.target_device_id,
    }
  }
  if (message.type === 'skills_response') {
    const skills = payload.skills
    if (
      !Array.isArray(skills)
      || skills.length > 256
    ) {
      return null
    }
    const safeSkills: Array<{ name: string; description: string }> = []
    for (const skill of skills) {
      if (!isRecord(skill)) return null
      const { name, description } = skill
      if (
        typeof name !== 'string'
        || !/^[A-Za-z0-9_.-]{1,80}$/.test(name)
        || typeof description !== 'string'
        || description.length > 500
      ) {
        return null
      }
      safeSkills.push({ name, description })
    }
    return {
      type: message.type,
      payload: { skills: safeSkills },
      target_device_id: message.target_device_id,
    }
  }
  if (
    (message.type === 'confirmation_request'
      && (
        typeof payload.id !== 'string'
        || !CONFIRMATION_ID_PATTERN.test(payload.id)
        || payload.conversation_id !== `mobile_${message.target_device_id}`
      ))
    || (message.type === 'confirmation_resolved'
      && (
        typeof payload.request_id !== 'string'
        || !CONFIRMATION_ID_PATTERN.test(payload.request_id)
        || payload.conversation_id !== `mobile_${message.target_device_id}`
      ))
    || (message.type !== 'confirmation_request'
      && message.type !== 'confirmation_resolved'
      && payload.conversation_id !== undefined
      && payload.conversation_id !== `mobile_${message.target_device_id}`)
  ) {
    return null
  }
  return {
    type: message.type,
    payload,
    target_device_id: message.target_device_id,
  }
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url)
    if (url.pathname === '/health' && request.method === 'GET') {
      return jsonResponse({ status: 'ok', service: 'helix-mobile-relay' })
    }

    const match = url.pathname.match(/^\/v1\/rooms\/([^/]+)(\/.*)?$/)
    if (!match || !ROOM_ID_PATTERN.test(match[1])) {
      return jsonResponse({ error: 'Not found' }, 404)
    }

    const id = env.ROOMS.idFromName(match[1])
    return env.ROOMS.get(id).fetch(request)
  },
} satisfies ExportedHandler<Env>

export class RelayRoom extends DurableObject<Env> {
  private readonly initialized: Promise<void>

  constructor(ctx: DurableObjectState, env: Env) {
    super(ctx, env)
    this.initialized = ctx.blockConcurrencyWhile(async () => {
      ctx.storage.sql.exec(`
        CREATE TABLE IF NOT EXISTS metadata (
          key TEXT PRIMARY KEY,
          value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS invitations (
          token_hash TEXT PRIMARY KEY,
          expires_at INTEGER NOT NULL,
          used INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS pairing_requests (
          request_id TEXT PRIMARY KEY,
          device_name TEXT NOT NULL,
          created_at INTEGER NOT NULL,
          expires_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS devices (
          device_id TEXT PRIMARY KEY,
          token_hash TEXT NOT NULL UNIQUE,
          device_name TEXT NOT NULL,
          created_at INTEGER NOT NULL
        );
      `)
    })
  }

  async fetch(request: Request): Promise<Response> {
    await this.initialized
    const url = new URL(request.url)
    const path = url.pathname.replace(/^\/v1\/rooms\/[^/]+/, '')
    if (path === '/register' && request.method === 'POST') return this.register(request)
    if (path === '/invitations' && request.method === 'POST') return this.createInvitation(request)
    if (path === '/pairings' && request.method === 'GET') return this.listPairings(request)
    if (path === '/devices' && request.method === 'GET') return this.listDevices(request)

    const pairingAction = path.match(/^\/pairings\/([A-Za-z0-9_-]{20,64})\/(approve|reject)$/)
    if (pairingAction && request.method === 'POST') {
      return this.resolvePairing(request, pairingAction[1], pairingAction[2])
    }
    const deviceAction = path.match(/^\/devices\/([A-Za-z0-9_-]{20,64})$/)
    if (deviceAction && request.method === 'DELETE') {
      return this.revokeDevice(request, deviceAction[1])
    }
    if (path === '/socket' && isUpgrade(request)) return this.connectSocket(request)
    return jsonResponse({ error: 'Not found' }, 404)
  }

  private async ownerIsAuthorized(request: Request): Promise<boolean> {
    const secret = bearerToken(request)
    if (secret.length < 40) return false
    const stored = this.ctx.storage.sql.exec<{ value: string }>(
      'SELECT value FROM metadata WHERE key = ?',
      'desktop_secret_hash',
    ).toArray()[0]?.value
    if (!stored) return false
    return stored === await digest(secret)
  }

  private async register(request: Request): Promise<Response> {
    const secret = bearerToken(request)
    if (secret.length < 40) return jsonResponse({ error: 'Desktop credential is invalid' }, 401)
    const secretHash = await digest(secret)
    const stored = this.ctx.storage.sql.exec<{ value: string }>(
      'SELECT value FROM metadata WHERE key = ?',
      'desktop_secret_hash',
    ).toArray()[0]?.value
    if (stored && stored !== secretHash) return jsonResponse({ error: 'Room is already registered' }, 409)
    this.ctx.storage.sql.exec(
      'INSERT OR IGNORE INTO metadata (key, value) VALUES (?, ?)',
      'desktop_secret_hash',
      secretHash,
    )
    return new Response(null, { status: 204, headers: { 'Cache-Control': 'no-store' } })
  }

  private async createInvitation(request: Request): Promise<Response> {
    if (!await this.ownerIsAuthorized(request)) return jsonResponse({ error: 'Unauthorized' }, 401)
    let body: { token?: unknown }
    try {
      body = await request.json() as { token?: unknown }
    } catch {
      return jsonResponse({ error: 'Invalid JSON body' }, 400)
    }
    if (typeof body.token !== 'string' || body.token.length < 40 || body.token.length > 128) {
      return jsonResponse({ error: 'Invitation token is invalid' }, 400)
    }
    for (const socket of this.ctx.getWebSockets()) {
      const attachment = socket.deserializeAttachment() as SocketAttachment | null
      if (attachment?.role === 'pending') socket.close(4003, 'Invitation rotated')
    }
    this.ctx.storage.sql.exec('DELETE FROM invitations')
    this.ctx.storage.sql.exec('DELETE FROM pairing_requests')
    const expiresAt = Math.floor(Date.now() / 1000) + PAIRING_TTL_SECONDS
    this.ctx.storage.sql.exec(
      'INSERT INTO invitations (token_hash, expires_at, used) VALUES (?, ?, 0)',
      await digest(body.token),
      expiresAt,
    )
    await this.scheduleCleanup()
    return jsonResponse({ expires_at: expiresAt })
  }

  private async listPairings(request: Request): Promise<Response> {
    if (!await this.ownerIsAuthorized(request)) return jsonResponse({ error: 'Unauthorized' }, 401)
    const now = Math.floor(Date.now() / 1000)
    const pairings = this.ctx.storage.sql.exec<PendingPairing>(
      'SELECT request_id, device_name, created_at, expires_at FROM pairing_requests WHERE expires_at > ? ORDER BY created_at',
      now,
    ).toArray()
    return jsonResponse({ pairings })
  }

  private async listDevices(request: Request): Promise<Response> {
    if (!await this.ownerIsAuthorized(request)) return jsonResponse({ error: 'Unauthorized' }, 401)
    const devices = this.ctx.storage.sql.exec<Device>(
      'SELECT device_id, device_name, created_at FROM devices ORDER BY created_at',
    ).toArray()
    return jsonResponse({ devices })
  }

  private async resolvePairing(request: Request, requestId: string, action: string): Promise<Response> {
    if (!await this.ownerIsAuthorized(request)) return jsonResponse({ error: 'Unauthorized' }, 401)
    const pending = this.ctx.storage.sql.exec<PendingPairing>(
      'SELECT request_id, device_name, created_at, expires_at FROM pairing_requests WHERE request_id = ?',
      requestId,
    ).toArray()[0]
    if (!pending || pending.expires_at <= Math.floor(Date.now() / 1000)) {
      return jsonResponse({ error: 'Pairing request expired or no longer exists' }, 404)
    }

    const socket = this.ctx.getWebSockets(`pending:${requestId}`)[0]
    this.ctx.storage.sql.exec('DELETE FROM pairing_requests WHERE request_id = ?', requestId)
    if (action === 'reject') {
      socket?.close(4003, 'Pairing rejected by Desktop')
      return new Response(null, { status: 204, headers: { 'Cache-Control': 'no-store' } })
    }
    if (!socket) return jsonResponse({ error: 'Mobile connection is no longer active' }, 409)

    const deviceId = crypto.randomUUID().replaceAll('-', '')
    const deviceToken = randomToken()
    const createdAt = Math.floor(Date.now() / 1000)
    this.ctx.storage.sql.exec(
      'INSERT INTO devices (device_id, token_hash, device_name, created_at) VALUES (?, ?, ?, ?)',
      deviceId,
      await digest(deviceToken),
      pending.device_name,
      createdAt,
    )
    const attachment: SocketAttachment = {
      role: 'mobile',
      deviceId,
      deviceName: pending.device_name,
    }
    socket.serializeAttachment(attachment)
    socket.send(JSON.stringify({
      type: 'HELIX_PAIRING_APPROVED',
      payload: { device_id: deviceId, device_token: deviceToken },
    }))
    return jsonResponse({ device_id: deviceId })
  }

  private async revokeDevice(request: Request, deviceId: string): Promise<Response> {
    if (!await this.ownerIsAuthorized(request)) return jsonResponse({ error: 'Unauthorized' }, 401)
    const result = this.ctx.storage.sql.exec('DELETE FROM devices WHERE device_id = ?', deviceId)
    if (result.rowsWritten === 0) return jsonResponse({ error: 'Device not found' }, 404)
    for (const socket of this.ctx.getWebSockets()) {
      const attachment = socket.deserializeAttachment() as SocketAttachment | null
      if (attachment?.role === 'mobile' && attachment.deviceId === deviceId) {
        socket.close(4003, 'Device revoked by Desktop')
      }
    }
    return new Response(null, { status: 204, headers: { 'Cache-Control': 'no-store' } })
  }

  private async connectSocket(request: Request): Promise<Response> {
    const token = bearerToken(request)
    if (token.length < 40) return jsonResponse({ error: 'Authentication required' }, 401)
    const tokenHash = await digest(token)
    const desktopSecretHash = this.ctx.storage.sql.exec<{ value: string }>(
      'SELECT value FROM metadata WHERE key = ?',
      'desktop_secret_hash',
    ).toArray()[0]?.value
    let attachment: SocketAttachment
    let requestId: string | undefined

    if (desktopSecretHash && desktopSecretHash === tokenHash) {
      for (const socket of this.ctx.getWebSockets('desktop')) socket.close(4002, 'Desktop session replaced')
      attachment = { role: 'desktop' }
    } else {
      const device = this.ctx.storage.sql.exec<{ device_id: string; device_name: string }>(
        'SELECT device_id, device_name FROM devices WHERE token_hash = ?',
        tokenHash,
      ).toArray()[0]
      if (device) {
        for (const socket of this.ctx.getWebSockets()) {
          const current = socket.deserializeAttachment() as SocketAttachment | null
          if (current?.role === 'mobile' && current.deviceId === device.device_id) {
            socket.close(4002, 'Mobile device reconnected')
          }
        }
        attachment = {
          role: 'mobile',
          deviceId: device.device_id,
          deviceName: device.device_name,
        }
      } else {
        const now = Math.floor(Date.now() / 1000)
        const invitation = this.ctx.storage.sql.exec<{ token_hash: string; expires_at: number; used: number }>(
          'SELECT token_hash, expires_at, used FROM invitations WHERE token_hash = ?',
          tokenHash,
        ).toArray()[0]
        if (!invitation || invitation.used || invitation.expires_at <= now) {
          return jsonResponse({ error: 'Invitation is invalid, expired or already used' }, 401)
        }
        if (this.ctx.getWebSockets('desktop').length === 0) {
          return jsonResponse({ error: 'Desktop is offline' }, 409)
        }
        if (this.ctx.storage.sql.exec<{ count: number }>(
          'SELECT COUNT(*) AS count FROM pairing_requests WHERE expires_at > ?',
          now,
        ).toArray()[0]?.count >= 5) {
          return jsonResponse({ error: 'Too many pending pairing requests' }, 429)
        }
        requestId = crypto.randomUUID().replaceAll('-', '')
        const deviceName = (request.headers.get('X-HELIX-Device-Name') ?? 'HELIX Mobile')
          .replace(/[\u0000-\u001f\u007f]/g, '')
          .trim()
          .slice(0, 64) || 'HELIX Mobile'
        this.ctx.storage.sql.exec('UPDATE invitations SET used = 1 WHERE token_hash = ?', tokenHash)
        this.ctx.storage.sql.exec(
          'INSERT INTO pairing_requests (request_id, device_name, created_at, expires_at) VALUES (?, ?, ?, ?)',
          requestId,
          deviceName,
          now,
          now + PENDING_TTL_SECONDS,
        )
        attachment = { role: 'pending', requestId }
        await this.scheduleCleanup()
      }
    }

    const pair = new WebSocketPair()
    const client = pair[0]
    const server = pair[1]
    const tags = attachment.role === 'pending' && requestId
      ? [`pending:${requestId}`]
      : attachment.role === 'mobile' && attachment.deviceId
        ? ['mobile', `mobile:${attachment.deviceId}`]
        : [attachment.role]
    this.ctx.acceptWebSocket(server, tags)
    server.serializeAttachment(attachment)
    if (attachment.role === 'pending' && requestId) {
      server.send(JSON.stringify({ type: 'HELIX_PAIRING_PENDING', payload: { request_id: requestId } }))
      this.sendToDesktop(JSON.stringify({
        type: 'HELIX_PAIRING_REQUEST',
        payload: {
          request_id: requestId,
          device_name: this.ctx.storage.sql.exec<{ device_name: string }>(
            'SELECT device_name FROM pairing_requests WHERE request_id = ?',
            requestId,
          ).toArray()[0]?.device_name ?? 'HELIX Mobile',
        },
      }))
    } else if (attachment.role === 'mobile' && attachment.deviceId) {
      server.send(JSON.stringify({
        type: 'HELIX_DEVICE_READY',
        payload: { device_id: attachment.deviceId },
      }))
    } else {
      server.send(JSON.stringify({ type: 'HELIX_DESKTOP_READY' }))
    }
    return new Response(null, { status: 101, webSocket: client })
  }

  webSocketMessage(socket: WebSocket, data: unknown): void {
    const attachment = socket.deserializeAttachment() as SocketAttachment | null
    if (!attachment || !validMessage(data)) {
      socket.close(4400, 'Invalid WebSocket message')
      return
    }
    const text = messageText(data)
    if (new TextEncoder().encode(text).byteLength > MAX_MESSAGE_BYTES) {
      socket.close(4409, 'Message too large')
      return
    }
    let parsed: unknown
    try {
      parsed = JSON.parse(text)
    } catch {
      socket.close(4400, 'Invalid JSON message')
      return
    }
    if (
      parsed === null
      || typeof parsed !== 'object'
      || Array.isArray(parsed)
    ) {
      socket.close(4400, 'Invalid message shape')
      return
    }
    const message = parsed as {
      type?: unknown
      payload?: unknown
      request_id?: unknown
      target_device_id?: unknown
    }
    if (attachment.role === 'pending') {
      socket.close(4403, 'Pairing approval required')
      return
    }

    if (attachment.role === 'mobile') {
      const sanitized = attachment.deviceId
        ? sanitizeMobileMessage(message, attachment.deviceId, attachment.deviceName)
        : null
      if (!sanitized) {
        socket.close(4403, 'Mobile permission denied')
        return
      }
      if (sanitized.type === 'PING') {
        socket.send(JSON.stringify({ type: 'PONG', payload: {} }))
        return
      }
      this.sendToDesktop(JSON.stringify(sanitized))
      return
    }

    if (attachment.role === 'desktop') {
      const sanitized = sanitizeDesktopMessage(message)
      if (!sanitized) {
        socket.close(4403, 'Desktop message is not permitted')
        return
      }
      this.sendToMobile(sanitized.target_device_id, JSON.stringify({
        type: sanitized.type,
        payload: sanitized.payload,
      }))
    }
  }

  webSocketClose(socket: WebSocket): void {
    const attachment = socket.deserializeAttachment() as SocketAttachment | null
    if (attachment?.role === 'pending' && attachment.requestId) {
      this.ctx.storage.sql.exec('DELETE FROM pairing_requests WHERE request_id = ?', attachment.requestId)
    }
  }

  webSocketError(socket: WebSocket): void {
    this.webSocketClose(socket)
  }

  async alarm(): Promise<void> {
    const now = Math.floor(Date.now() / 1000)
    this.ctx.storage.sql.exec('DELETE FROM invitations WHERE expires_at <= ?', now)
    const expired = this.ctx.storage.sql.exec<{ request_id: string }>(
      'SELECT request_id FROM pairing_requests WHERE expires_at <= ?',
      now,
    ).toArray()
    for (const request of expired) {
      for (const socket of this.ctx.getWebSockets(`pending:${request.request_id}`)) {
        socket.close(4003, 'Pairing request expired')
      }
      this.ctx.storage.sql.exec('DELETE FROM pairing_requests WHERE request_id = ?', request.request_id)
    }
    await this.scheduleCleanup()
  }

  private sendToDesktop(message: string): void {
    for (const socket of this.ctx.getWebSockets('desktop')) {
      try {
        socket.send(message)
      } catch {
        socket.close(1011, 'Relay send failed')
      }
    }
  }

  private sendToMobile(deviceId: string, message: string): void {
    for (const socket of this.ctx.getWebSockets()) {
      const attachment = socket.deserializeAttachment() as SocketAttachment | null
      if (attachment?.role !== 'mobile' || attachment.deviceId !== deviceId) continue
      try {
        socket.send(message)
      } catch {
        socket.close(1011, 'Relay send failed')
      }
    }
  }

  private async scheduleCleanup(): Promise<void> {
    const soonest = this.ctx.storage.sql.exec<{ expires_at: number }>(
      `SELECT MIN(expires_at) AS expires_at FROM (
        SELECT expires_at FROM invitations
        UNION ALL
        SELECT expires_at FROM pairing_requests
      )`,
    ).toArray()[0]?.expires_at
    if (typeof soonest === 'number') await this.ctx.storage.setAlarm(soonest * 1000)
    else await this.ctx.storage.deleteAlarm()
  }
}
