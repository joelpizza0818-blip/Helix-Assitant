import React, { useState } from 'react'
import type {
  HelixSettings,
  KeyHealth,
  KeySlot,
  KeylessProviderStatusMap,
  LlamaServerStatus,
  ModelDefinition,
  ProviderID,
  ProviderStatus,
} from '../../../types/global'
import { getUserFacingError } from '../../../lib/userError'
import {
  PROVIDER_NAMES,
  ALL_CORE_PROVIDERS,
  KEY_HEALTH_LABELS,
  KEYLESS_STATE_LABELS,
  renderKeylessBadge,
  formatSeconds,
  CAPABILITY_LABELS,
  GithubCopilotLogo,
  OpenCodeLogo,
  ClaudeLogo,
  OpenAILogo,
  AntigravityLogo,
} from './aiSectionShared'
import '../Toolbox.css'

interface Props {
  providers: ProviderStatus[]
  models: ModelDefinition[]
  settings: HelixSettings
  onSave: (partial: Partial<HelixSettings>) => Promise<void>
  onRefresh: () => void
}
export default function AISection({ providers, models, settings, onSave, onRefresh }: Props) {
  const [keyInputs, setKeyInputs] = useState<Record<string, string>>({})
  const [validating, setValidating] = useState<Record<string, boolean>>({})
  const [validationResults, setValidationResults] = useState<Record<string, KeyHealth>>({})
  const [validationErrors, setValidationErrors] = useState<Record<string, string>>({})
  const [visibleKeySlots, setVisibleKeySlots] = useState<Record<string, number>>({})

  // Custom Endpoint state
  const [customEndpointName, setCustomEndpointName] = useState('')
  const [customBaseUrl, setCustomBaseUrl] = useState('')
  const [customApiKey, setCustomApiKey] = useState('')

  // ── Keyless Providers State (Copilot, OpenCode, Claude Code, Codex) ──────
  const [keylessStatus, setKeylessStatus] = useState<KeylessProviderStatusMap>({})
  const [keylessLoading, setKeylessLoading] = useState(false)
  const [keylessError, setKeylessError] = useState('')

  // GitHub Copilot device flow
  const [copilotFlow, setCopilotFlow] = useState<{
    device_code: string
    user_code: string
    verification_uri: string
    verification_uri_complete?: string
    expires_in: number
    interval: number
  } | null>(null)
  const [copilotPolling, setCopilotPolling] = useState(false)
  const [copilotMsg, setCopilotMsg] = useState('')
  const [copilotCooldown, setCopilotCooldown] = useState(0)
  const [copilotExpiresIn, setCopilotExpiresIn] = useState(0)
  const [copilotVerifying, setCopilotVerifying] = useState(false)

  // Codex
  const [codexTokenInput, setCodexTokenInput] = useState('')
  const [codexSaving, setCodexSaving] = useState(false)
  const [codexConnecting, setCodexConnecting] = useState(false)
  const [codexRefreshing, setCodexRefreshing] = useState(false)
  const [codexDesktopMsg, setCodexDesktopMsg] = useState('')

  // OpenCode service
  const [opencodeBusy, setOpencodeBusy] = useState(false)
  const [opencodeMsg, setOpencodeMsg] = useState('')
  const [opencodePairing, setOpencodePairing] = useState<{ url: string; expiresAt: number } | null>(null)
  const [opencodePairingLoading, setOpencodePairingLoading] = useState(false)
  const [pairingNow, setPairingNow] = useState(Date.now())

  // Antigravity (Google OAuth)
  const [antigravityConnecting, setAntigravityConnecting] = useState(false)
  const [antigravityMsg, setAntigravityMsg] = useState('')

  const refreshKeylessStatus = async () => {
    try {
      if (window.helix?.getKeylessProviderStatus) {
        const res = await window.helix.getKeylessProviderStatus()
        setKeylessStatus(res || {})
        setKeylessError('')
      }
    } catch (err) {
      setKeylessError(getUserFacingError(err, 'No se pudo comprobar el estado de los proveedores sin API key.'))
    }
  }

  React.useEffect(() => {
    void refreshKeylessStatus()
  }, [])

  const handleConnectAntigravity = async () => {
    setAntigravityConnecting(true)
    setAntigravityMsg('')
    try {
      const res = await window.helix.connectAntigravity()
      setAntigravityMsg(res.message || '')
      if (res.status === 'connected') {
        await refreshKeylessStatus()
        onRefresh()
        return
      }
      if (res.status !== 'pending') return
      // The OAuth callback arrives in the browser; poll until the session exists.
      for (let attempt = 0; attempt < 45; attempt += 1) {
        await new Promise((resolve) => setTimeout(resolve, 2000))
        const status = await window.helix.getKeylessProviderStatus()
        setKeylessStatus(status || {})
        if (status?.antigravity?.state === 'connected') {
          setAntigravityMsg('Antigravity conectado correctamente.')
          onRefresh()
          return
        }
      }
      setAntigravityMsg('No se completó la autorización. Vuelve a intentarlo.')
    } catch (err) {
      setAntigravityMsg(getUserFacingError(err, 'No se pudo iniciar la sesión de Antigravity.'))
    } finally {
      setAntigravityConnecting(false)
    }
  }

  // Cooldown ticker: honours the server-side polling interval / slow_down.
  React.useEffect(() => {
    if (copilotCooldown <= 0) return
    const timer = setTimeout(() => setCopilotCooldown((v) => Math.max(0, v - 1)), 1000)
    return () => clearTimeout(timer)
  }, [copilotCooldown])

  // Device-code expiry ticker.
  React.useEffect(() => {
    if (!copilotFlow) return
    setCopilotExpiresIn(Math.max(0, copilotFlow.expires_in || 0))
    const timer = setInterval(() => setCopilotExpiresIn((v) => Math.max(0, v - 1)), 1000)
    return () => clearInterval(timer)
  }, [copilotFlow])

  // Poll Copilot authorization. The agent enforces GitHub's interval, and we
  // reschedule using the retry_after it returns instead of a fixed 5s timer.
  React.useEffect(() => {
    if (!copilotFlow || !copilotPolling) return

    let cancelled = false
    let timer: ReturnType<typeof setTimeout> | null = null

    const run = async () => {
      if (cancelled) return
      try {
        const res = await window.helix.pollCopilotLogin(copilotFlow.device_code)
        if (cancelled) return

        if (res.status === 'authorized') {
          setCopilotPolling(false)
          setCopilotFlow(null)
          setCopilotCooldown(0)
          setCopilotMsg(
            res.warning
              ? `GitHub conectado, pero Copilot no está disponible: ${res.warning}`
              : 'GitHub Copilot conectado correctamente.',
          )
          await refreshKeylessStatus()
          onRefresh()
          return
        }

        if (['expired', 'denied', 'unknown_flow'].includes(res.status)) {
          setCopilotPolling(false)
          setCopilotFlow(null)
          setCopilotCooldown(0)
          setCopilotMsg(res.message || 'La autorización no se completó.')
          return
        }

        if (res.message) setCopilotMsg(res.message)

        // A non-retryable error ends the flow; everything else keeps polling.
        if (res.status === 'error' && !res.retry_after) {
          setCopilotPolling(false)
          setCopilotFlow(null)
          return
        }

        const waitSeconds = Math.max(
          1,
          res.retry_after ?? Math.max(copilotFlow.interval || 5, 5),
        )
        setCopilotCooldown(waitSeconds)
        timer = setTimeout(run, waitSeconds * 1000)
      } catch (err) {
        if (cancelled) return
        const waitSeconds = Math.max(copilotFlow.interval || 5, 5)
        setCopilotMsg(getUserFacingError(err, 'No se pudo comprobar la autorización. Se reintentará.'))
        setCopilotCooldown(waitSeconds)
        timer = setTimeout(run, waitSeconds * 1000)
      }
    }

    // First check after one full interval; polling immediately triggers GitHub's slow_down.
    timer = setTimeout(run, Math.max(copilotFlow.interval || 5, 5) * 1000)

    return () => {
      cancelled = true
      if (timer) clearTimeout(timer)
    }
  }, [copilotFlow?.device_code, copilotPolling])

  const handleStartCopilotLogin = async () => {
    setKeylessLoading(true)
    setCopilotMsg('')
    setCopilotCooldown(0)
    try {
      const flow = await window.helix.startCopilotLogin()
      setCopilotFlow(flow)
      setCopilotPolling(true)
      const target = flow.verification_uri_complete || flow.verification_uri
      if (target) {
        // Prefer the system browser; fall back to window.open in the renderer.
        try {
          window.helix.openExternal(target)
        } catch {
          window.open(target, '_blank')
        }
      }
    } catch (err) {
      setCopilotMsg(getUserFacingError(err, 'No se pudo iniciar el inicio de sesión de GitHub.'))
    } finally {
      setKeylessLoading(false)
    }
  }

  const handleCancelCopilotLogin = () => {
    setCopilotPolling(false)
    setCopilotFlow(null)
    setCopilotCooldown(0)
    setCopilotMsg('Inicio de sesión cancelado.')
  }

  const handleVerifyCopilotNow = async () => {
    if (!copilotFlow || copilotCooldown > 0) return
    setCopilotVerifying(true)
    try {
      const res = await window.helix.pollCopilotLogin(copilotFlow.device_code)
      if (res.status === 'authorized') {
        setCopilotPolling(false)
        setCopilotFlow(null)
        setCopilotMsg(
          res.warning
            ? `GitHub conectado, pero Copilot no está disponible: ${res.warning}`
            : 'GitHub Copilot conectado correctamente.',
        )
        await refreshKeylessStatus()
        onRefresh()
        return
      }
      if (['expired', 'denied', 'unknown_flow'].includes(res.status)) {
        setCopilotPolling(false)
        setCopilotFlow(null)
      }
      if (res.message) setCopilotMsg(res.message)
      if (res.retry_after) setCopilotCooldown(Math.max(1, res.retry_after))
    } catch (err) {
      setCopilotMsg(getUserFacingError(err, 'No se pudo comprobar la autorización.'))
    } finally {
      setCopilotVerifying(false)
    }
  }

  const handleDisconnectKeyless = async (providerId: string, target?: string) => {
    setKeylessLoading(true)
    setKeylessError('')
    try {
      const res = await window.helix.disconnectKeylessProvider(providerId, target)
      if (res.status === 'error') {
        setKeylessError(res.message || 'No se pudo desconectar el proveedor.')
      }
      await refreshKeylessStatus()
      onRefresh()
    } catch (err) {
      setKeylessError(getUserFacingError(err, 'No se pudo desconectar el proveedor.'))
    } finally {
      setKeylessLoading(false)
    }
  }

  const handleSaveCodexToken = async () => {
    if (!codexTokenInput.trim()) return
    setCodexSaving(true)
    setCodexDesktopMsg('')
    try {
      const res = await window.helix.saveCodexAuth(codexTokenInput.trim())
      setCodexTokenInput('')
      setCodexDesktopMsg(res.message || 'Token guardado.')
      await refreshKeylessStatus()
      onRefresh()
    } catch (err) {
      setCodexDesktopMsg(getUserFacingError(err, 'No se pudo guardar el token de OpenAI.'))
    } finally {
      setCodexSaving(false)
    }
  }

  const handleConnectCodexDesktop = async () => {
    setCodexConnecting(true)
    setCodexDesktopMsg('')
    try {
      const res = await window.helix.connectCodexDesktop()
      if (res.status === 'connected') {
        const email = res.user_info?.email || res.user_info?.name || 'OpenAI'
        setCodexDesktopMsg(`Conectado como ${email}`)
      } else {
        setCodexDesktopMsg(
          [res.message, res.hint].filter(Boolean).join(' ') || 'No se pudo conectar a Codex Desktop.',
        )
      }
      await refreshKeylessStatus()
      onRefresh()
    } catch (err) {
      setCodexDesktopMsg(getUserFacingError(err, 'No se pudo conectar a Codex Desktop.'))
    } finally {
      setCodexConnecting(false)
    }
  }

  const handleRefreshCodex = async () => {
    setCodexRefreshing(true)
    setCodexDesktopMsg('')
    try {
      const res = await window.helix.refreshCodexDesktopToken()
      setCodexDesktopMsg(
        res.status === 'refreshed'
          ? 'Sesión de Codex renovada.'
          : [res.message, res.hint].filter(Boolean).join(' ') || 'No se pudo renovar la sesión.',
      )
      await refreshKeylessStatus()
      onRefresh()
    } catch (err) {
      setCodexDesktopMsg(getUserFacingError(err, 'No se pudo renovar la sesión de Codex.'))
    } finally {
      setCodexRefreshing(false)
    }
  }

  const handleStartOpenCode = async () => {
    setOpencodeBusy(true)
    setOpencodeMsg('')
    try {
      const res = await window.helix.startOpenCodeServer()
      setOpencodeMsg(res.started ? res.message || 'Servicio de OpenCode activo.' : res.error || 'No se pudo iniciar OpenCode.')
      await refreshKeylessStatus()
      onRefresh()
    } catch (err) {
      setOpencodeMsg(getUserFacingError(err, 'No se pudo iniciar el servicio de OpenCode.'))
    } finally {
      setOpencodeBusy(false)
    }
  }

  const handleStopOpenCode = async () => {
    setOpencodeBusy(true)
    setOpencodeMsg('')
    try {
      const res = await window.helix.stopOpenCodeServer()
      setOpencodeMsg(res.stopped ? res.message || 'Servicio de OpenCode detenido.' : res.error || 'No se pudo detener OpenCode.')
      setOpencodePairing(null)
      await refreshKeylessStatus()
      onRefresh()
    } catch (err) {
      setOpencodeMsg(getUserFacingError(err, 'No se pudo detener el servicio de OpenCode.'))
    } finally {
      setOpencodeBusy(false)
    }
  }

  const handleCreateOpenCodePairing = async () => {
    setOpencodePairingLoading(true)
    setOpencodeMsg('')
    try {
      const res = await window.helix.getOpenCodePairingLink()
      if (res.ok && res.pairing_url) {
        const expiresIn = Math.max(30, res.expires_in || 300)
        setOpencodePairing({ url: res.pairing_url, expiresAt: Date.now() + expiresIn * 1000 })
        setPairingNow(Date.now())
        try {
          window.helix.openExternal(res.pairing_url)
        } catch {
          window.open(res.pairing_url, '_blank')
        }
        setOpencodeMsg('Enlace de un solo uso generado y abierto en tu navegador.')
      } else {
        setOpencodeMsg(res.error || 'No se pudo generar el enlace de emparejamiento.')
      }
    } catch (err) {
      setOpencodeMsg(getUserFacingError(err, 'No se pudo generar el enlace de emparejamiento.'))
    } finally {
      setOpencodePairingLoading(false)
    }
  }

  // Pairing-link expiry ticker (links are single-use and expire in ~5 min).
  React.useEffect(() => {
    if (!opencodePairing) return
    const timer = setInterval(() => setPairingNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [opencodePairing])

  const pairingSecondsLeft = opencodePairing
    ? Math.max(0, Math.ceil((opencodePairing.expiresAt - pairingNow) / 1000))
    : 0
  const pairingExpired = Boolean(opencodePairing) && pairingSecondsLeft <= 0

  // Llama Server (llama.cpp) state
  const [llamaStatus, setLlamaStatus] = useState<LlamaServerStatus | null>(null)
  const [llamaLoading, setLlamaLoading] = useState(false)

  const refreshLlamaStatus = async () => {
    try {
      setLlamaStatus(await window.helix.getLlamaServerStatus())
    } catch (err) {
      console.warn('[AISection] Failed to get Llama Server status:', err)
    }
  }

  React.useEffect(() => {
    void refreshLlamaStatus()
  }, [])

  const [downloadStatusMsg, setDownloadStatusMsg] = useState('')

  const handleToggleLlamaServer = async (modelPath?: string) => {
    setLlamaLoading(true)
    try {
      if (llamaStatus?.running && (!modelPath || llamaStatus.active_model === modelPath)) {
        const result = await window.helix.stopLlamaServer()
        setLlamaStatus(result.status)
      } else {
        const target = modelPath ?? llamaStatus?.models[0]?.path
        if (target) {
          const result = await window.helix.startLlamaServer(target)
          setLlamaStatus(result.status)
        }
      }
    } catch (err) {
    setDownloadStatusMsg(getUserFacingError(err, 'No se pudo cambiar el modelo local activo.'))
    } finally {
      setLlamaLoading(false)
    }
  }

  // Add Custom Model state
  const [showAddModelModal, setShowAddModelModal] = useState(false)
  const [newModelId, setNewModelId] = useState('')
  const [newModelName, setNewModelName] = useState('')
  const [newModelProvider, setNewModelProvider] = useState<ProviderID>('openai')
  const [newModelContext, setNewModelContext] = useState(128000)
  const [newModelCost, setNewModelCost] = useState<'low' | 'medium' | 'high' | 'premium'>('medium')
  const [newModelCaps, setNewModelCaps] = useState({
    vision: false,
    tool_calling: true,
    coding: true,
    reasoning: true,
    computer_use: false,
    structured_output: true,
    audio: false,
    realtime: false,
    speech_to_text: false,
    text_to_speech: false,
    low_latency: true,
    long_context: false,
    browser_use: false,
    streaming: true,
    text: true
  })
  const editableCapabilities: Array<{ key: keyof typeof newModelCaps; label: string }> = [
    { key: 'vision', label: 'Vision' },
    { key: 'tool_calling', label: 'Tool Calling' },
    { key: 'coding', label: 'Code Execution' },
    { key: 'reasoning', label: 'Reasoning' },
    { key: 'computer_use', label: 'Computer Use' },
    { key: 'structured_output', label: 'JSON Schema' },
  ]

  const getProviderStatus = (providerId: ProviderID) =>
    providers.find((p) => p.id === providerId)

  const getVisibleKeyCount = (providerId: ProviderID) => Math.max(
    3,
    visibleKeySlots[providerId] || 0,
    getProviderStatus(providerId)?.keys?.length || 0,
  )

  const handleKeyInput = (provider: string, slot: KeySlot, value: string) => {
    setKeyInputs((prev) => ({ ...prev, [`${provider}_${slot}`]: value }))
  }

  const handleValidateKey = async (provider: ProviderID, slot: KeySlot) => {
    const key = keyInputs[`${provider}_${slot}`]
    if (!key?.trim()) return
    const resultKey = `${provider}_${slot}`
    setValidating((prev) => ({ ...prev, [resultKey]: true }))
    setValidationErrors((prev) => ({ ...prev, [resultKey]: '' }))
    try {
      // SECURITY: key goes directly to Python via IPC, never logged on renderer side
      const health = await window.helix?.validateKey(provider, slot, key)
      setValidationResults((prev) => ({ ...prev, [resultKey]: health as KeyHealth }))
    } catch (error) {
      setValidationResults((prev) => ({ ...prev, [resultKey]: 'unavailable' }))
      setValidationErrors((prev) => ({
        ...prev,
        [resultKey]: getUserFacingError(
          error,
          'No se pudo comprobar el proveedor. Revisa la clave y la conexión e inténtalo de nuevo.',
        ),
      }))
    } finally {
      setValidating((prev) => ({ ...prev, [resultKey]: false }))
      onRefresh()
    }
  }

  const handleAddCustomEndpoint = async () => {
    if (!customEndpointName.trim() || !customBaseUrl.trim()) return
    const newEndpoint = {
      id: `custom_${Date.now()}`,
      name: customEndpointName.trim(),
      baseUrl: customBaseUrl.trim(),
      apiKey: customApiKey.trim() || undefined,
      enabled: true
    }
    const currentEndpoints = settings.custom_endpoints || []
    await onSave({ custom_endpoints: [...currentEndpoints, newEndpoint] })
    setCustomEndpointName('')
    setCustomBaseUrl('')
    setCustomApiKey('')
  }

  const handleRemoveCustomEndpoint = async (id: string) => {
    const currentEndpoints = settings.custom_endpoints || []
    await onSave({ custom_endpoints: currentEndpoints.filter((e) => e.id !== id) })
  }

  const handleAddCustomModel = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!newModelId.trim() || !newModelName.trim()) return

    const customModel: ModelDefinition = {
      id: newModelId.trim().toLowerCase(),
      provider: newModelProvider,
      display_name: newModelName.trim(),
      priority: 1,
      enabled: true,
      fallback_group: `${newModelProvider}_custom`,
      capabilities: {
        ...newModelCaps,
        context_window: newModelContext,
        cost_tier: newModelCost
      }
    }

    const currentCustomModels = settings.custom_models || []
    await onSave({ custom_models: [...currentCustomModels, customModel] })
    setShowAddModelModal(false)
    setNewModelId('')
    setNewModelName('')
    onRefresh()
  }

  const allModels = [
    ...models,
    ...(settings.custom_models || [])
  ]

  const configuredModels = allModels.filter((m) =>
    providers.some((p) => p.id === m.provider && p.configured) ||
    m.provider === 'custom' ||
    settings.custom_models?.some((cm) => cm.id === m.id)
  )

  return (
    <div className="toolbox-section">
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
        <h2 className="toolbox-section__title" style={{ margin: 0 }}>Model & API Key Orchestration</h2>
        <button
          className="btn-primary"
          style={{ fontSize: 12, padding: '6px 16px', borderRadius: 'var(--radius-btn)' }}
          onClick={() => setShowAddModelModal(true)}
        >
          + Add Custom Model
        </button>
      </div>

      <p className="toolbox-section__desc">
        Manage API keys across OpenAI, Anthropic, Google, and Local/OpenAI-compatible endpoints. Register custom models with custom context windows and capability matrices.
      </p>

      <div className="toolbox-card" style={{ marginBottom: 16 }}>
        <div className="toolbox-card__header">
          <span className="toolbox-card__title">Complex Workflow Planning</span>
          <label className="toggle">
            <input
              type="checkbox"
              checked={settings.complex_workflows_enabled ?? false}
              onChange={(event) => void onSave({
                complex_workflows_enabled: event.target.checked,
              })}
            />
            <span className="toggle__slider" />
          </label>
        </div>
        <p className="toolbox-section__desc">
          When enabled, the model decides whether a request needs coordinated
          tool steps; an explicit request to break down a task also invokes the
          planner. This can add model calls. Planned actions still use normal
          permission checks and confirmations. Off by default.
        </p>
      </div>

      <div className="toolbox-card" style={{ marginBottom: 16 }}>
        <div className="toolbox-card__header">
          <span className="toolbox-card__title">App-level subagent delegation</span>
          <label className={`toggle ${settings.subagents_available ? '' : 'toggle--disabled'}`}>
            <input
              type="checkbox"
              checked={settings.subagents_enabled ?? true}
              disabled={!settings.subagents_available}
              onChange={(event) => onSave({
                subagents_enabled: event.target.checked,
              })}
            />
            <span className="toggle__slider" />
          </label>
        </div>
        <p className="toolbox-section__desc">
          When enabled, HELIX may use its built-in delegate_task tool for focused
          research or coding subtasks. Child agents are separate queued tasks and
          reuse the active provider session with the same permission policy.
          {!settings.subagents_available
            ? ' The current runtime does not expose the delegation capability.'
            : ' Delegation is available only when HELIX chooses to call the tool.'}
        </p>
      </div>

      {/* ── Core Providers (3 Keys Each) ────────────────────────── */}
      {ALL_CORE_PROVIDERS.map((providerId) => {
        const status = getProviderStatus(providerId)
        const isConfigured = status?.configured ?? false

        return (
          <div key={providerId} className="toolbox-card" style={{ marginBottom: 16 }}>
            <div className="toolbox-card__header">
              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <span className="toolbox-card__title">{PROVIDER_NAMES[providerId]}</span>
                <span className="text-xs text-muted">3-Key Automatic Failover Pool</span>
              </div>
              <span className={`status-badge ${isConfigured ? 'status-badge--healthy' : 'status-badge--unconfigured'}`}>
                {isConfigured ? 'Configured' : 'Not Configured'}
              </span>
            </div>

            {/* Three slots are guaranteed; users can add as many more as needed. */}
            {Array.from({ length: getVisibleKeyCount(providerId) }, (_, index) => index + 1).map((slot) => {
              const keyStatus = status?.keys?.find((k) => k.slot === slot)
              const health = keyStatus?.health ?? 'unconfigured'
              const inputKey = `${providerId}_${slot}`
              const isValidating = validating[inputKey]
              const valResult = validationResults[inputKey]
              const displayHealth = valResult ?? health

              return (
                <React.Fragment key={slot}>
                  <div className="key-row">
                    <span className="key-row__slot">SLOT {slot}</span>
                    <input
                      className="form-input key-row__input"
                      type="password"
                      placeholder={keyStatus?.configured ? '••••••••••••••••••••••••••••••••' : `Enter ${PROVIDER_NAMES[providerId]} API Key (Slot ${slot})...`}
                      value={keyInputs[inputKey] ?? ''}
                      onChange={(e) => handleKeyInput(providerId, slot, e.target.value)}
                      autoComplete="off"
                    />
                    <span className={`status-badge ${KEY_HEALTH_LABELS[displayHealth].className}`} style={{ flexShrink: 0 }}>
                      {KEY_HEALTH_LABELS[displayHealth].label}
                    </span>
                    <button
                      className="validate-btn"
                      onClick={() => handleValidateKey(providerId, slot)}
                      disabled={!keyInputs[inputKey]?.trim() || isValidating}
                    >
                      {isValidating ? 'Testing...' : 'Save & Validate'}
                    </button>
                  </div>
                  {validationErrors[inputKey] && (
                    <p role="alert" className="text-xs text-muted" style={{ color: 'var(--red)', margin: '4px 0 8px' }}>
                      {validationErrors[inputKey]}
                    </p>
                  )}
                </React.Fragment>
              )
            })}
            <button
              type="button"
              className="validate-btn"
              style={{ marginTop: 8, fontSize: 12 }}
              onClick={() => setVisibleKeySlots((previous) => ({
                ...previous,
                [providerId]: getVisibleKeyCount(providerId) + 1,
              }))}
            >
              + Add another API key slot
            </button>
          </div>
        )
      })}

      {/* ── Keyless & OAuth Providers (GitHub Copilot, OpenCode, Claude Code, Codex) ── */}
      <div className="toolbox-card" style={{ marginBottom: 16 }}>
        <div className="toolbox-card__header">
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <span className="toolbox-card__title">Proveedores sin API Key (OAuth & Locales)</span>
            <span className="text-xs text-muted">Copilot · OpenCode · Claude Code · Codex · Antigravity</span>
          </div>
          <button
            type="button"
            className="validate-btn"
            style={{ fontSize: 11 }}
            onClick={() => {
              void refreshKeylessStatus()
              onRefresh()
            }}
          >
            Actualizar estados
          </button>
        </div>

        <p className="toolbox-section__desc" style={{ marginBottom: 14 }}>
          Reutiliza las sesiones que ya tienes en este equipo. HELIX nunca pide ni muestra
          las claves de esas cuentas; solo comprueba si la sesión está disponible.
        </p>

        {keylessError && (
          <p className="text-xs" style={{ color: 'var(--orange)', margin: '0 0 10px' }}>
            {keylessError}
          </p>
        )}

        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          {/* 1. GitHub Copilot */}
          <div
            style={{
              padding: 12,
              background: 'var(--canvas)',
              borderRadius: 'var(--radius-btn)',
              border: '1px solid var(--border)',
              display: 'flex',
              flexDirection: 'column',
              gap: 8,
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <GithubCopilotLogo />
                <div>
                  <span className="text-sm weight-medium text-bone">GitHub Copilot</span>
                  <span className="text-xs text-muted" style={{ marginLeft: 8 }}>
                    OAuth Device Flow · usa tu suscripción de Copilot
                  </span>
                </div>
              </div>
              {renderKeylessBadge(keylessStatus?.copilot?.state)}
            </div>

            {(keylessStatus?.copilot?.account || keylessStatus?.copilot?.plan) && (
              <div style={{ fontSize: 12, color: 'var(--muted)', display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                {keylessStatus?.copilot?.account && (
                  <span>
                    Cuenta: <strong>{keylessStatus.copilot.account}</strong>
                  </span>
                )}
                {keylessStatus?.copilot?.plan && <span>· Plan: {keylessStatus.copilot.plan}</span>}
                {typeof keylessStatus?.copilot?.models_count === 'number' && (
                  <span>· {keylessStatus.copilot.models_count} modelos</span>
                )}
              </div>
            )}

            {keylessStatus?.copilot?.detail && (
              <p className="text-xs" style={{ margin: 0, color: 'var(--muted)' }}>
                {keylessStatus.copilot.detail}
              </p>
            )}
            {keylessStatus?.copilot?.hint && (
              <p className="text-xs" style={{ margin: 0, color: 'var(--orange)' }}>
                {keylessStatus.copilot.hint}
              </p>
            )}

            {copilotFlow && (
              <div
                style={{
                  background: 'rgba(56, 189, 248, 0.08)',
                  border: '1px solid rgba(56, 189, 248, 0.3)',
                  borderRadius: 6,
                  padding: 12,
                  marginTop: 6,
                }}
              >
                <p className="text-xs text-bone" style={{ margin: '0 0 8px' }}>
                  1. Copia tu código de un solo uso:
                </p>
                <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 10 }}>
                  <span
                    style={{
                      fontFamily: 'monospace',
                      fontSize: 18,
                      fontWeight: 'bold',
                      letterSpacing: 2,
                      color: 'var(--chalk)',
                      background: 'var(--carbon)',
                      padding: '4px 12px',
                      borderRadius: 4,
                      border: '1px solid var(--border)',
                    }}
                  >
                    {copilotFlow.user_code}
                  </span>
                  <button
                    type="button"
                    className="validate-btn"
                    style={{ fontSize: 11 }}
                    onClick={() => {
                      navigator.clipboard.writeText(copilotFlow.user_code)
                      setCopilotMsg('Código copiado al portapapeles.')
                    }}
                  >
                    Copiar código
                  </button>
                </div>

                <p className="text-xs text-bone" style={{ margin: '0 0 8px' }}>
                  2. Ingresa el código en GitHub:{' '}
                  <a
                    href={copilotFlow.verification_uri_complete || copilotFlow.verification_uri}
                    target="_blank"
                    rel="noreferrer"
                    style={{ color: 'var(--accent)', textDecoration: 'underline' }}
                  >
                    {copilotFlow.verification_uri}
                  </a>
                </p>

                <p className="text-xs text-muted" style={{ margin: '0 0 8px' }}>
                  El código caduca en {formatSeconds(copilotExpiresIn)}.
                  {copilotCooldown > 0 && ` Próxima comprobación en ${formatSeconds(copilotCooldown)}.`}
                </p>

                <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginTop: 8, flexWrap: 'wrap' }}>
                  <span className="text-xs text-muted" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <span
                      style={{
                        display: 'inline-block',
                        width: 8,
                        height: 8,
                        borderRadius: '50%',
                        backgroundColor: 'var(--accent)',
                        animation: 'pulse 1.5s infinite',
                      }}
                    />
                    Esperando que autorices en tu navegador…
                  </span>
                  <button
                    type="button"
                    className="validate-btn"
                    style={{ fontSize: 11 }}
                    disabled={copilotVerifying || copilotCooldown > 0}
                    title={
                      copilotCooldown > 0
                        ? `GitHub pidió esperar ${formatSeconds(copilotCooldown)} antes de comprobar de nuevo.`
                        : 'Comprobar ahora'
                    }
                    onClick={handleVerifyCopilotNow}
                  >
                    {copilotVerifying
                      ? 'Comprobando…'
                      : copilotCooldown > 0
                        ? `Espera ${formatSeconds(copilotCooldown)}`
                        : 'Verificar ahora'}
                  </button>
                  <button
                    type="button"
                    className="validate-btn"
                    style={{ fontSize: 11, marginLeft: 'auto' }}
                    onClick={handleCancelCopilotLogin}
                  >
                    Cancelar
                  </button>
                </div>
              </div>
            )}

            {copilotMsg && (
              <p
                className="text-xs"
                style={{
                  color: copilotMsg.toLowerCase().includes('correctamente') ? 'var(--green)' : 'var(--orange)',
                  margin: '4px 0',
                }}
              >
                {copilotMsg}
              </p>
            )}

            <div style={{ display: 'flex', gap: 8, marginTop: 4, flexWrap: 'wrap' }}>
              {keylessStatus?.copilot?.authenticated ? (
                <button
                  type="button"
                  className="validate-btn"
                  style={{ color: 'var(--red)', borderColor: 'rgba(212, 84, 74, 0.4)' }}
                  disabled={keylessLoading}
                  onClick={() => handleDisconnectKeyless('copilot')}
                >
                  Desconectar GitHub
                </button>
              ) : (
                <button
                  type="button"
                  className="validate-btn"
                  disabled={keylessLoading || copilotPolling}
                  onClick={handleStartCopilotLogin}
                >
                  {copilotPolling ? 'Esperando confirmación…' : 'Conectar con GitHub'}
                </button>
              )}
            </div>

            {!keylessStatus?.copilot?.authenticated && (
              <details style={{ marginTop: 8 }}>
                <summary className="text-xs text-muted" style={{ cursor: 'pointer', userSelect: 'none' }}>
                  Pegar token de GitHub manualmente (avanzado)
                </summary>
                <div style={{ display: 'flex', gap: 8, marginTop: 6 }}>
                  <input
                    className="form-input"
                    type="password"
                    placeholder="gho_… o ghp_… (token de gh auth token)"
                    style={{ flex: 1, fontSize: 11 }}
                    id="copilot-manual-token-input"
                    autoComplete="off"
                  />
                  <button
                    type="button"
                    className="validate-btn"
                    style={{ fontSize: 11 }}
                    onClick={async () => {
                      const input = document.getElementById('copilot-manual-token-input') as HTMLInputElement | null
                      const token = input?.value?.trim()
                      if (!token) return
                      try {
                        const res = await window.helix.saveCopilotToken(token)
                        if (input) input.value = ''
                        setCopilotMsg(
                          [res.message, res.hint].filter(Boolean).join(' ') ||
                            (res.status === 'connected' ? 'Conectado correctamente.' : 'Token guardado.'),
                        )
                        await refreshKeylessStatus()
                        onRefresh()
                      } catch (err) {
                        setCopilotMsg(getUserFacingError(err, 'No se pudo guardar el token de GitHub.'))
                      }
                    }}
                  >
                    Guardar token
                  </button>
                </div>
                <p className="text-xs text-muted" style={{ margin: '4px 0 0' }}>
                  Ejecuta <code>gh auth token</code> en la terminal y pega el resultado aquí.
                </p>
              </details>
            )}
          </div>

          {/* 2. OpenCode (servicio local) */}
          <div
            style={{
              padding: 12,
              background: 'var(--canvas)',
              borderRadius: 'var(--radius-btn)',
              border: '1px solid var(--border)',
              display: 'flex',
              flexDirection: 'column',
              gap: 8,
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <OpenCodeLogo />
                <div>
                  <span className="text-sm weight-medium text-bone">OpenCode (servicio local)</span>
                  <span className="text-xs text-muted" style={{ marginLeft: 8 }}>
                    API nativa de OpenCode · sin clave para HELIX
                  </span>
                </div>
              </div>
              {renderKeylessBadge(keylessStatus?.opencode?.state)}
            </div>

            <p className="text-xs text-muted" style={{ margin: 0 }}>
              Usa el servicio oficial de OpenCode en{' '}
              <code>{keylessStatus?.opencode?.url || 'http://127.0.0.1:4096'}</code>. HELIX habla con
              él mediante <code>opencode api</code>; no es un endpoint compatible con OpenAI.
              Responde en modo conversación: para tareas que necesiten herramientas o delegación,
              elige Copilot, Codex u otro proveedor.
            </p>

            {keylessStatus?.opencode?.detail && (
              <p className="text-xs" style={{ margin: 0, color: 'var(--muted)' }}>
                {keylessStatus.opencode.detail}
                {keylessStatus.opencode.version ? ` · v${keylessStatus.opencode.version}` : ''}
              </p>
            )}
            {keylessStatus?.opencode?.hint && (
              <p className="text-xs" style={{ margin: 0, color: 'var(--orange)' }}>
                {keylessStatus.opencode.hint}
              </p>
            )}

            {keylessStatus?.opencode?.credentials && keylessStatus.opencode.credentials.length > 0 && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: 2 }}>
                {keylessStatus.opencode.credentials.map((cred, index) => (
                  <div
                    key={cred.id || `${cred.integration}-${index}`}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      gap: 8,
                      padding: '6px 8px',
                      background: 'var(--carbon)',
                      borderRadius: 4,
                      border: '1px solid var(--border)',
                    }}
                  >
                    <span className="text-xs text-bone">
                      {cred.label || cred.integration || 'Cuenta conectada'}
                      {cred.integration ? ` · ${cred.integration}` : ''}
                      {cred.active ? ' · activa' : ''}
                    </span>
                    <button
                      type="button"
                      className="validate-btn"
                      style={{ fontSize: 10, color: 'var(--red)', borderColor: 'rgba(212, 84, 74, 0.4)' }}
                      disabled={keylessLoading}
                      onClick={() => handleDisconnectKeyless('opencode', cred.integration || undefined)}
                    >
                      Desconectar
                    </button>
                  </div>
                ))}
              </div>
            )}

            {opencodeMsg && (
              <span className="text-xs" style={{ color: 'var(--amber)' }}>
                {opencodeMsg}
              </span>
            )}

            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              {!keylessStatus?.opencode?.running ? (
                <button
                  type="button"
                  className="validate-btn"
                  style={{ fontSize: 11 }}
                  disabled={opencodeBusy}
                  onClick={handleStartOpenCode}
                >
                  {opencodeBusy ? 'Iniciando…' : 'Iniciar servicio'}
                </button>
              ) : (
                <button
                  type="button"
                  className="disconnect-btn"
                  style={{ fontSize: 11 }}
                  disabled={opencodeBusy}
                  onClick={handleStopOpenCode}
                >
                  {opencodeBusy ? 'Deteniendo…' : 'Detener servicio'}
                </button>
              )}
              <button
                type="button"
                className="validate-btn"
                style={{ fontSize: 11 }}
                disabled={opencodePairingLoading}
                onClick={handleCreateOpenCodePairing}
              >
                {opencodePairingLoading ? 'Generando enlace…' : 'Conectar cuenta (enlace de emparejamiento)'}
              </button>
              <button
                type="button"
                className="validate-btn"
                style={{ fontSize: 11 }}
                onClick={() => {
                  void refreshKeylessStatus()
                  onRefresh()
                }}
              >
                Comprobar conexión
              </button>
            </div>

            {opencodePairing && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: 4 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, width: '100%' }}>
                  <input
                    type="text"
                    readOnly
                    className="form-input"
                    style={{ fontSize: 11, flex: 1 }}
                    value={opencodePairing.url}
                  />
                  <button
                    type="button"
                    className="validate-btn"
                    style={{ fontSize: 11 }}
                    onClick={() => {
                      navigator.clipboard.writeText(opencodePairing.url)
                      setOpencodeMsg('Enlace copiado al portapapeles.')
                    }}
                  >
                    Copiar enlace
                  </button>
                </div>
                <p className="text-xs" style={{ margin: 0, color: pairingExpired ? 'var(--orange)' : 'var(--muted)' }}>
                  {pairingExpired
                    ? 'El enlace caducó. Genera uno nuevo (son de un solo uso).'
                    : `Enlace de un solo uso · caduca en ${formatSeconds(pairingSecondsLeft)}.`}
                </p>
              </div>
            )}
          </div>

          {/* 3. Claude Code (puente local) */}
          <div
            style={{
              padding: 12,
              background: 'var(--canvas)',
              borderRadius: 'var(--radius-btn)',
              border: '1px solid var(--border)',
              display: 'flex',
              flexDirection: 'column',
              gap: 8,
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <ClaudeLogo />
                <div>
                  <span className="text-sm weight-medium text-bone">Claude Code (puente local)</span>
                  <span className="text-xs text-muted" style={{ marginLeft: 8 }}>
                    Solo si ejecutas un puente OpenAI-compatible
                  </span>
                </div>
              </div>
              {renderKeylessBadge(keylessStatus?.claude_code?.state)}
            </div>

            <p className="text-xs text-muted" style={{ margin: 0 }}>
              Claude Code no expone una API HTTP por sí mismo. HELIX lo usa únicamente si defines
              <code> CLAUDE_CODE_API_URL </code>
              apuntando a un puente compatible con OpenAI en{' '}
              <code>{keylessStatus?.claude_code?.url || 'http://127.0.0.1:3100/v1'}</code>.
            </p>

            {keylessStatus?.claude_code?.detail && (
              <p className="text-xs" style={{ margin: 0, color: 'var(--muted)' }}>
                {keylessStatus.claude_code.detail}
              </p>
            )}
            {keylessStatus?.claude_code?.hint && (
              <p className="text-xs" style={{ margin: 0, color: 'var(--orange)' }}>
                {keylessStatus.claude_code.hint}
              </p>
            )}

            <div style={{ display: 'flex', gap: 8 }}>
              <button
                type="button"
                className="validate-btn"
                style={{ fontSize: 11 }}
                onClick={() => {
                  void refreshKeylessStatus()
                  onRefresh()
                }}
              >
                Comprobar conexión
              </button>
            </div>
          </div>

          {/* 4. OpenAI (sesión de Codex) */}
          <div
            style={{
              padding: 12,
              background: 'var(--canvas)',
              borderRadius: 'var(--radius-btn)',
              border: '1px solid var(--border)',
              display: 'flex',
              flexDirection: 'column',
              gap: 8,
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <OpenAILogo />
                <div>
                  <span className="text-sm weight-medium text-bone">OpenAI (sesión de Codex)</span>
                  <span className="text-xs text-muted" style={{ marginLeft: 8 }}>
                    Reutiliza el inicio de sesión de Codex Desktop
                  </span>
                </div>
              </div>
              {renderKeylessBadge(keylessStatus?.openai_codex?.state)}
            </div>

            {(keylessStatus?.openai_codex?.account ||
              keylessStatus?.openai_codex?.auth_mode ||
              typeof keylessStatus?.openai_codex?.expires_in === 'number') && (
              <div style={{ fontSize: 12, color: 'var(--muted)', display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                {keylessStatus?.openai_codex?.account && (
                  <span>
                    Cuenta: <strong>{keylessStatus.openai_codex.account}</strong>
                  </span>
                )}
                {keylessStatus?.openai_codex?.auth_mode && (
                  <span>
                    ·{' '}
                    {keylessStatus.openai_codex.auth_mode === 'chatgpt'
                      ? 'plan ChatGPT'
                      : 'clave de API'}
                  </span>
                )}
                {typeof keylessStatus?.openai_codex?.expires_in === 'number' && (
                  <span>
                    · token válido{' '}
                    {keylessStatus.openai_codex.expires_in > 0
                      ? formatSeconds(keylessStatus.openai_codex.expires_in)
                      : 'caducado'}
                  </span>
                )}
                {typeof keylessStatus?.openai_codex?.models_count === 'number' && (
                  <span>· {keylessStatus.openai_codex.models_count} modelos</span>
                )}
              </div>
            )}

            {keylessStatus?.openai_codex?.detail && (
              <p className="text-xs" style={{ margin: 0, color: 'var(--muted)' }}>
                {keylessStatus.openai_codex.detail}
              </p>
            )}
            {keylessStatus?.openai_codex?.hint && (
              <p className="text-xs" style={{ margin: 0, color: 'var(--orange)' }}>
                {keylessStatus.openai_codex.hint}
              </p>
            )}

            <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
              <button
                type="button"
                className="validate-btn"
                style={{
                  background: 'var(--accent)',
                  color: '#fff',
                  border: 'none',
                  padding: '6px 14px',
                  cursor: codexConnecting ? 'wait' : 'pointer',
                }}
                disabled={codexConnecting}
                onClick={handleConnectCodexDesktop}
              >
                {codexConnecting
                  ? 'Detectando…'
                  : keylessStatus?.openai_codex?.state === 'connected'
                    ? 'Re-sincronizar Codex Desktop'
                    : 'Conectar desde Codex Desktop'}
              </button>

              <button
                type="button"
                className="validate-btn"
                style={{ fontSize: 11 }}
                disabled={codexRefreshing}
                onClick={handleRefreshCodex}
              >
                {codexRefreshing ? 'Renovando…' : 'Renovar token'}
              </button>

              {keylessStatus?.openai_codex?.authenticated && (
                <button
                  type="button"
                  className="validate-btn"
                  style={{ color: 'var(--red)', borderColor: 'rgba(212, 84, 74, 0.4)' }}
                  disabled={keylessLoading}
                  onClick={() => handleDisconnectKeyless('openai_codex')}
                >
                  Desconectar
                </button>
              )}
            </div>

            {codexDesktopMsg && (
              <div style={{ fontSize: 12, color: 'var(--accent)' }}>{codexDesktopMsg}</div>
            )}

            <details style={{ marginTop: 4 }}>
              <summary style={{ fontSize: 11, color: 'var(--muted)', cursor: 'pointer' }}>
                O ingresar un token de OpenAI manualmente (avanzado)
              </summary>
              <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginTop: 8 }}>
                <input
                  className="form-input"
                  type="password"
                  placeholder={
                    keylessStatus?.openai_codex?.has_manual_token
                      ? '••••••••••••••••••••••••'
                      : 'Pega OPENAI_CODEX_TOKEN o una API Key sk-…'
                  }
                  value={codexTokenInput}
                  onChange={(e) => setCodexTokenInput(e.target.value)}
                  style={{ flex: 1 }}
                  autoComplete="off"
                />
                <button
                  type="button"
                  className="validate-btn"
                  disabled={!codexTokenInput.trim() || codexSaving}
                  onClick={handleSaveCodexToken}
                >
                  {codexSaving ? 'Guardando…' : 'Guardar'}
                </button>
              </div>
            </details>
          </div>

          {/* 5. Google Antigravity (OAuth) */}
          <div
            style={{
              padding: 12,
              background: 'var(--canvas)',
              borderRadius: 'var(--radius-btn)',
              border: '1px solid var(--border)',
              display: 'flex',
              flexDirection: 'column',
              gap: 8,
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <AntigravityLogo />
                <div>
                  <span className="text-sm weight-medium text-bone">Google Antigravity</span>
                  <span className="text-xs text-muted" style={{ marginLeft: 8 }}>
                    OAuth de Google · sin API key
                  </span>
                </div>
              </div>
              {renderKeylessBadge(keylessStatus?.antigravity?.state)}
            </div>

            <p className="text-xs text-muted" style={{ margin: 0 }}>
              Inicia sesión con tu cuenta de Google para usar los modelos de Antigravity
              (Gemini, Claude y GPT-OSS) a través de Cloud Code Assist. El token se guarda
              localmente y se renueva solo.
            </p>

            {keylessStatus?.antigravity?.detail && (
              <p className="text-xs" style={{ margin: 0, color: 'var(--muted)' }}>
                {keylessStatus.antigravity.detail}
                {typeof keylessStatus.antigravity.models_count === 'number'
                  ? ` · ${keylessStatus.antigravity.models_count} modelos`
                  : ''}
              </p>
            )}
            {keylessStatus?.antigravity?.hint && (
              <p className="text-xs" style={{ margin: 0, color: 'var(--orange)' }}>
                {keylessStatus.antigravity.hint}
              </p>
            )}
            {antigravityMsg && (
              <span className="text-xs" style={{ color: 'var(--amber)' }}>
                {antigravityMsg}
              </span>
            )}

            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <button
                type="button"
                className="validate-btn"
                style={{
                  background: 'var(--accent)',
                  color: '#fff',
                  border: 'none',
                  padding: '6px 14px',
                  cursor: antigravityConnecting ? 'wait' : 'pointer',
                }}
                disabled={antigravityConnecting}
                onClick={handleConnectAntigravity}
              >
                {antigravityConnecting
                  ? 'Esperando autorización…'
                  : keylessStatus?.antigravity?.state === 'connected'
                    ? 'Reconectar con Google'
                    : 'Conectar con Google'}
              </button>

              {keylessStatus?.antigravity?.state === 'connected' && (
                <button
                  type="button"
                  className="validate-btn"
                  style={{ color: 'var(--red)', borderColor: 'rgba(212, 84, 74, 0.4)' }}
                  disabled={keylessLoading}
                  onClick={() => handleDisconnectKeyless('antigravity')}
                >
                  Desconectar
                </button>
              )}

              <button
                type="button"
                className="validate-btn"
                style={{ fontSize: 11 }}
                onClick={() => {
                  void refreshKeylessStatus()
                  onRefresh()
                }}
              >
                Comprobar conexión
              </button>
            </div>
          </div>
        </div>
      </div>

      {/* ── llama.cpp local runtime ── */}
      <div className="toolbox-card" style={{ marginBottom: 16 }}>
        <div className="toolbox-card__header">
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <span className="toolbox-card__title">Agentes locales · llama.cpp / GGUF</span>
            <span className="text-xs text-muted">Escanea primero · modelos en tu equipo</span>
          </div>
          <span className={`status-badge ${llamaStatus?.running ? 'status-badge--healthy' : llamaStatus?.installed ? 'status-badge--rate-limited' : 'status-badge--unconfigured'}`}>
            {!llamaStatus
              ? 'Buscando'
              : llamaStatus.running
                ? 'Activo en :8080'
                : llamaStatus.installed
                  ? 'llama-server listo'
                  : llamaStatus.llama_cpp_installed
                    ? 'llama.cpp detectado'
                    : 'No instalado'}
          </span>
        </div>

        <p className="toolbox-section__desc" style={{ marginBottom: 10 }}>
          HELIX busca llama.cpp y modelos GGUF en las carpetas habituales de modelos, descargas y LM Studio, además de <code>{llamaStatus?.models_dir || '%APPDATA%\\Helix\\models'}</code>.
          También puedes añadir rutas con <code>HELIX_GGUF_DIRS</code>. No se descarga nada hasta que elijas una opción.
        </p>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          {llamaStatus?.models && llamaStatus.models.length > 0 ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              {llamaStatus.models.map((m) => (
                <div
                  key={m.path}
                  style={{
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                    padding: '8px 12px',
                    background: 'var(--canvas)',
                    borderRadius: 'var(--radius-btn)',
                    border: '1px solid var(--border)'
                  }}
                >
                  <div>
                    <span className="text-sm weight-medium text-bone">{m.name}</span>
                    <span className="text-xs text-muted" style={{ marginLeft: 8 }}>({m.size_gb} GB)</span>
                    <p className="text-xs text-muted" style={{ margin: '2px 0 0' }}>{m.path}</p>
                    {llamaStatus.active_model === m.path && (
                      <span className="status-badge status-badge--healthy" style={{ marginLeft: 8, fontSize: 10 }}>En uso</span>
                    )}
                  </div>
                  <button
                    type="button"
                    className="validate-btn"
                    disabled={llamaLoading || !llamaStatus.installed}
                    onClick={() => handleToggleLlamaServer(m.path)}
                  >
                    {llamaStatus.running && llamaStatus.active_model === m.path
                      ? 'Detener'
                      : llamaStatus.running
                        ? 'Usar este modelo'
                        : 'Usar'}
                  </button>
                </div>
              ))}
            </div>
          ) : (
            <p className="text-xs text-muted" style={{ margin: '6px 0' }}>
              No se encontraron modelos GGUF en las carpetas escaneadas. También puedes definir <code>HELIX_GGUF_DIRS</code> para incluir otras rutas.
            </p>
          )}

          {llamaStatus && llamaStatus.scan_errors.length > 0 && (
            <p className="text-xs text-muted">
              No se pudieron leer {llamaStatus.scan_errors.length} carpetas durante el escaneo; revisa permisos si esperabas encontrar modelos allí.
            </p>
          )}

          {llamaStatus?.llama_cpp_installed && !llamaStatus.installed && (
            <p className="text-xs text-muted">
              Se encontró llama.cpp, pero no llama-server. Añade el ejecutable <code>llama-server</code> a <code>PATH</code> o define <code>LLAMA_SERVER_PATH</code>.
            </p>
          )}

          {downloadStatusMsg && (
            <p className="text-xs" style={{ color: 'var(--orange)', margin: '4px 0' }}>{downloadStatusMsg}</p>
          )}

          <div style={{ display: 'flex', gap: 8, marginTop: 4 }}>
            {llamaStatus?.running && (
              <button
                type="button"
                className="validate-btn"
                style={{ background: 'rgba(212, 84, 74, 0.15)', borderColor: 'var(--red)', color: 'var(--red)' }}
                disabled={llamaLoading}
                onClick={() => handleToggleLlamaServer()}
              >
                Detener Llama Server
              </button>
            )}
            <button
              type="button"
              className="validate-btn"
              disabled={llamaLoading}
              onClick={() => void refreshLlamaStatus()}
            >
              Recargar modelos GGUF
            </button>
          </div>
        </div>
      </div>

      {/* ── Custom & Local Endpoints (Ollama, LM Studio, vLLM, DeepSeek) ── */}
      <div className="toolbox-card" style={{ marginBottom: 16 }}>
        <div className="toolbox-card__header">
          <span className="toolbox-card__title">Local & Custom OpenAI-Compatible Endpoints</span>
          <span className="text-xs text-muted">Ollama · vLLM · LM Studio · DeepSeek</span>
        </div>

        {/* Existing Custom Endpoints */}
        {settings.custom_endpoints && settings.custom_endpoints.length > 0 && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginBottom: 14 }}>
            {settings.custom_endpoints.map((ep) => (
              <div
                key={ep.id}
                style={{
                  display: 'flex',
                  justifyContent: 'space-between',
                  alignItems: 'center',
                  padding: '8px 12px',
                  background: 'var(--canvas)',
                  borderRadius: 'var(--radius-btn)',
                  border: '1px solid var(--border)'
                }}
              >
                <div>
                  <span className="text-sm weight-medium text-bone">{ep.name}</span>
                  <span className="text-xs text-mono text-muted" style={{ marginLeft: 10 }}>{ep.baseUrl}</span>
                </div>
                <button
                  type="button"
                  style={{ background: 'transparent', border: 'none', color: 'var(--red)', cursor: 'pointer', fontSize: 13 }}
                  onClick={() => handleRemoveCustomEndpoint(ep.id)}
                >
                  Remove
                </button>
              </div>
            ))}
          </div>
        )}

        <div style={{ display: 'grid', gridTemplateColumns: '1.2fr 2fr 1.5fr auto', gap: 8, alignItems: 'center' }}>
          <input
            className="form-input"
            type="text"
            placeholder="Endpoint Name (e.g. Ollama Local)"
            value={customEndpointName}
            onChange={(e) => setCustomEndpointName(e.target.value)}
          />
          <input
            className="form-input"
            type="text"
            placeholder="Base URL (http://localhost:11434/v1)"
            value={customBaseUrl}
            onChange={(e) => setCustomBaseUrl(e.target.value)}
          />
          <input
            className="form-input"
            type="password"
            placeholder="API Key (Optional for Local)"
            value={customApiKey}
            onChange={(e) => setCustomApiKey(e.target.value)}
          />
          <button
            type="button"
            className="validate-btn"
            onClick={handleAddCustomEndpoint}
            disabled={!customEndpointName.trim() || !customBaseUrl.trim()}
          >
            + Add Endpoint
          </button>
        </div>
      </div>

      {/* ── Available & Registered Models ───────────────────────── */}
      <div className="toolbox-card" style={{ marginBottom: 16 }}>
        <div className="toolbox-card__header">
          <span className="toolbox-card__title">Registered Models ({configuredModels.length})</span>
          <button className="refresh-btn" onClick={onRefresh}>Refresh Registry</button>
        </div>

        {configuredModels.length === 0 ? (
          <p className="text-muted text-xs">
            No models available. Enter your API keys above or register a local endpoint.
          </p>
        ) : (
          <div className="models-table">
            <div className="models-table__header">
              <span>Model Name / ID</span>
              <span>Provider</span>
              <span>Capabilities</span>
              <span>Context</span>
              <span>Tier</span>
            </div>
            {configuredModels.map((model) => (
              <div key={model.id} className="models-table__row">
                <span className="model-name text-mono">{model.display_name}</span>
                <span className="model-provider">{PROVIDER_NAMES[model.provider] || model.provider}</span>
                <span className="model-caps">
                  {(Object.entries(CAPABILITY_LABELS) as Array<[keyof ModelDefinition['capabilities'], string]>)
                    .filter(([key]) => model.capabilities[key])
                    .map(([, label]) => (
                      <span key={label} className="cap-badge">{label}</span>
                    ))}
                </span>
                <span className="text-xs text-muted text-mono">
                  {model.capabilities.context_window >= 1000000
                    ? `${(model.capabilities.context_window / 1000000).toFixed(1)}M`
                    : `${Math.round(model.capabilities.context_window / 1000)}k`}
                </span>
                <span className={`cost-badge cost-badge--${model.capabilities.cost_tier}`}>
                  {model.capabilities.cost_tier}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* ── Routing & Fallback Preferences ─────────────────────── */}
      <div className="toolbox-card">
        <div className="toolbox-card__header">
          <span className="toolbox-card__title">Routing & Fallback Preferences</span>
        </div>

        <div className="form-row">
          <label className="form-label">Default Execution Model</label>
          <select
            className="form-input"
            value={settings.default_model ?? ''}
            onChange={(e) => onSave({ default_model: e.target.value || null })}
          >
            <option value="">Auto-select (optimal model per task requirements)</option>
            {configuredModels.map((m) => (
              <option key={m.id} value={m.id}>
                {m.display_name} ({PROVIDER_NAMES[m.provider] || m.provider})
              </option>
            ))}
          </select>
        </div>

        <div className="form-row">
          <label className="form-label">Provider-Bound Fallback</label>
          <label className="toggle">
            <input
              type="checkbox"
              checked={settings.fallback_enabled}
              onChange={(e) => onSave({ fallback_enabled: e.target.checked })}
            />
            <span className="toggle__slider" />
          </label>
          <span className="text-xs text-muted" style={{ marginLeft: 8 }}>
            (Key 1 → Key 2 → Key 3 inside the same provider)
          </span>
        </div>

        <div className="form-row">
          <label className="form-label">Cambio automático de proveedor</label>
          <label className="toggle">
            <input
              type="checkbox"
              checked={settings.cross_provider_fallback}
              onChange={(e) => onSave({ cross_provider_fallback: e.target.checked })}
            />
            <span className="toggle__slider" />
          </label>
          <span className="text-xs text-muted" style={{ marginLeft: 8 }}>
            (Reintenta la solicitud en el siguiente proveedor compatible usando el mismo contexto y los resultados de herramientas)
          </span>
        </div>

        <div className="form-row">
          <label className="form-label">Maximum wait per model response</label>
          <select
            className="form-input"
            value={settings.model_request_timeout_seconds ?? 90}
            onChange={(e) => void onSave({ model_request_timeout_seconds: Number(e.target.value) })}
          >
            <option value="30">30 seconds (fast failover)</option>
            <option value="60">60 seconds</option>
            <option value="90">90 seconds (recommended)</option>
            <option value="180">3 minutes (slow providers)</option>
            <option value="300">5 minutes (large individual turns)</option>
          </select>
          <span className="text-xs text-muted" style={{ marginLeft: 8 }}>
            A timeout switches to the next compatible model; it does not limit the total workflow.
          </span>
        </div>

        <div className="form-row">
          <label className="form-label">Cost Optimization Tier</label>
          <select
            className="form-input"
            value={settings.cost_preference}
            onChange={(e) => onSave({ cost_preference: e.target.value as 'low' | 'balanced' | 'high' })}
          >
            <option value="low">Low Latency / Cost Efficient (Gemini Flash, Haiku, GPT-4o-mini)</option>
            <option value="balanced">Balanced (Default)</option>
            <option value="high">Maximum Reasoning & Synthesis (Claude 3.7 Sonnet, GPT-4o, Gemini Pro)</option>
          </select>
        </div>
      </div>

      {/* ── Add Custom Model Modal ─────────────────────────────── */}
      {showAddModelModal && (
        <div style={{
          position: 'fixed',
          top: 0,
          left: 0,
          right: 0,
          bottom: 0,
          backgroundColor: 'rgba(0,0,0,0.75)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          zIndex: 1000
        }}>
          <div style={{
            background: 'var(--carbon)',
            border: '1px solid var(--border)',
            borderRadius: 'var(--radius-card)',
            padding: 28,
            maxWidth: 540,
            width: '90%',
            boxShadow: '0 20px 50px rgba(0,0,0,0.8)'
          }}>
            <h3 style={{ margin: '0 0 16px', color: 'var(--chalk)', fontSize: 18 }}>Register New Model</h3>

            <form onSubmit={handleAddCustomModel}>
              <div className="form-row" style={{ marginBottom: 12 }}>
                <label className="form-label">Model Identifier</label>
                <input
                  className="form-input"
                  type="text"
                  placeholder="e.g. deepseek-r1, llama-3.3-70b, gpt-4o-mini"
                  value={newModelId}
                  onChange={(e) => setNewModelId(e.target.value)}
                  required
                />
              </div>

              <div className="form-row" style={{ marginBottom: 12 }}>
                <label className="form-label">Display Name</label>
                <input
                  className="form-input"
                  type="text"
                  placeholder="e.g. DeepSeek R1 (Local)"
                  value={newModelName}
                  onChange={(e) => setNewModelName(e.target.value)}
                  required
                />
              </div>

              <div className="form-row" style={{ marginBottom: 12 }}>
                <label className="form-label">Provider</label>
                <select
                  className="form-input"
                  value={newModelProvider}
                  onChange={(e) => setNewModelProvider(e.target.value as ProviderID)}
                >
                  <option value="openai">OpenAI</option>
                  <option value="anthropic">Anthropic</option>
                  <option value="google">Google AI</option>
                  {(settings.custom_endpoints || []).map((endpoint) => (
                    <option key={endpoint.id} value={endpoint.id}>
                      {endpoint.name} ({endpoint.id})
                    </option>
                  ))}
                  <option value="custom">Custom / Local Endpoint (add an endpoint first)</option>
                </select>
              </div>

              <div className="form-row" style={{ marginBottom: 12 }}>
                <label className="form-label">Context Window (tokens)</label>
                <input
                  className="form-input"
                  type="number"
                  value={newModelContext}
                  onChange={(e) => setNewModelContext(parseInt(e.target.value, 10) || 128000)}
                />
              </div>

              <div className="form-row" style={{ marginBottom: 16 }}>
                <label className="form-label">Capabilities</label>
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 8, width: '100%' }}>
                  {editableCapabilities.map(({ key, label }) => (
                    <label key={key} style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12, color: 'var(--bone)', cursor: 'pointer' }}>
                      <input
                        type="checkbox"
                        checked={newModelCaps[key]}
                        onChange={(e) => setNewModelCaps((prev) => ({ ...prev, [key]: e.target.checked }))}
                      />
                      {label}
                    </label>
                  ))}
                </div>
              </div>

              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10 }}>
                <button
                  type="button"
                  className="btn-secondary"
                  onClick={() => setShowAddModelModal(false)}
                >
                  Cancel
                </button>
                <button type="submit" className="btn-primary">
                  Register Model
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  )
}
