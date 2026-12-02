import React, { useState, useEffect, useRef } from 'react'
import type { HelixSettings, LlamaServerStatus } from '../../types/global'
import {
  getModelCatalog,
  getOllamaStatus,
  type ModelCatalog,
  type OllamaStatus,
} from '../../services/modelCatalogService'
import { getInstalledLocalModelItems } from './installedLocalModels'
import {
  GithubCopilotLogo as CopilotLogo,
  OpenCodeLogo,
  ClaudeLogo,
  OpenAILogo,
  AntigravityLogo,
} from '../Toolbox/sections/aiSectionShared'
import './ModelSelectorDropdown.css'

interface Props {
  settings: HelixSettings
  onSave: (partial: Partial<HelixSettings>) => Promise<unknown>
}

export interface ModelItem {
  id: string
  name: string
  description: string
  provider: string
  tier: 'free' | 'local' | 'cloud' | 'keyless'
  badge?: string
}

interface ProviderMeta {
  id: string
  name: string
  description: string
  type: 'keyless' | 'cloud' | 'local' | 'free'
  isAvailable: boolean
  autoModel?: boolean // For Copilot: model selection is handled automatically
  models: ModelItem[]
}

// ── UI Tier Icons ────────────────────────────────────────────────────────────

function CloudIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#ff914d" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M18 10h-1.26A8 8 0 1 0 9 20h9a5 5 0 0 0 0-10z" />
    </svg>
  )
}

function LocalIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#64b4f6" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
      <rect x="2" y="3" width="20" height="14" rx="2" ry="2" />
      <line x1="8" y1="21" x2="16" y2="21" />
      <line x1="12" y1="17" x2="12" y2="21" />
    </svg>
  )
}

function FreeIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#77d89a" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
      <polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2" />
    </svg>
  )
}

function BackArrowIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <line x1="19" y1="12" x2="5" y2="12" />
      <polyline points="12 19 5 12 12 5" />
    </svg>
  )
}

function ChevronRightIcon() {
  return (
    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <polyline points="9 18 15 12 9 6" />
    </svg>
  )
}

// ── Fallback Base Lists ─────────────────────────────────────────────────────

const FREE_MODELS: ModelItem[] = [
  { id: 'meta-llama/llama-3.3-70b-instruct:free', name: 'Llama 3.3 70B Free', description: 'Meta AI · 70B abierto a 0 coste', provider: 'free', tier: 'free', badge: 'Free' },
  { id: 'deepseek/deepseek-r1:free', name: 'DeepSeek R1 Free', description: 'DeepSeek · Razonamiento paso a paso', provider: 'free', tier: 'free', badge: 'Free' },
  { id: 'deepseek/deepseek-chat:free', name: 'DeepSeek V3 Free', description: 'DeepSeek · Modelo general 671B', provider: 'free', tier: 'free', badge: 'Free' },
  { id: 'qwen/qwen-2.5-coder-32b-instruct:free', name: 'Qwen 2.5 Coder 32B Free', description: 'Alibaba Qwen · Código avanzado', provider: 'free', tier: 'free', badge: 'Free' },
  { id: 'meta-llama/llama-3.2-3b-instruct:free', name: 'Llama 3.2 3B Free', description: 'Meta AI · Ultra rápido para órdenes directas', provider: 'free', tier: 'free', badge: 'Free' },
  { id: 'google/gemini-2.0-flash-exp:free', name: 'Gemini 2.0 Flash Free', description: 'Google · Multimodal ágil y 1M contexto', provider: 'free', tier: 'free', badge: 'Free' },
]

export default function ModelSelectorDropdown({ settings, onSave }: Props) {
  const [isOpen, setIsOpen] = useState(false)
  const [selectedProviderId, setSelectedProviderId] = useState<string | null>(null)
  const [keylessStatus, setKeylessStatus] = useState<Record<string, any>>({})
  const [ollamaStatus, setOllamaStatus] = useState<OllamaStatus | null>(null)
  const [llamaStatus, setLlamaStatus] = useState<LlamaServerStatus | null>(null)
  const [catalog, setCatalog] = useState<ModelCatalog | null>(null)
  const [agentModels, setAgentModels] = useState<any[]>([])

  const dropdownRef = useRef<HTMLDivElement>(null)

  const activeModelId = settings.default_model || 'meta-llama/llama-3.2-3b-instruct:free'
  const activeEffort = settings.speed_preference === 'high' ? 'Bajo' : settings.quality_preference === 'high' ? 'Alto' : 'Medio'

  // Fetch status on open
  useEffect(() => {
    if (!isOpen) {
      setSelectedProviderId(null)
      return
    }

    let mounted = true

    if (window.helix?.getKeylessProviderStatus) {
      window.helix.getKeylessProviderStatus()
        .then((res) => { if (mounted) setKeylessStatus(res || {}) })
        .catch(() => {})
    }

    if (window.helix?.getModels) {
      window.helix.getModels({})
        .then((res: any) => { if (mounted) setAgentModels(Array.isArray(res) ? res : []) })
        .catch(() => {})
    }

    void getModelCatalog()
      .then((cat) => { if (mounted) setCatalog(cat) })
      .catch(() => {})

    void getOllamaStatus()
      .then((status) => { if (mounted) setOllamaStatus(status) })
      .catch(() => {})

    void window.helix.getLlamaServerStatus()
      .then((status) => { if (mounted) setLlamaStatus(status) })
      .catch(() => {})

    return () => {
      mounted = false
    }
  }, [isOpen])

  // Click outside to close
  useEffect(() => {
    if (!isOpen) return
    const handleClickOutside = (e: MouseEvent) => {
      if (dropdownRef.current && !dropdownRef.current.contains(e.target as Node)) {
        setIsOpen(false)
        setSelectedProviderId(null)
      }
    }
    document.addEventListener('mousedown', handleClickOutside)
    return () => document.removeEventListener('mousedown', handleClickOutside)
  }, [isOpen])

  // Build installed local models list
  const installedLocalModels = getInstalledLocalModelItems(
    ollamaStatus?.models ?? [],
    llamaStatus?.models ?? [],
  )

  // Dynamic keyless model lists. The backend registers the real catalog for
  // each session; hardcoding ids advertised models the account cannot use.
  const keylessBadgeLabel = (providerId: string) =>
    providerId === 'copilot'
      ? 'Copilot'
      : providerId === 'opencode'
        ? 'OpenCode'
        : providerId === 'claude_code'
          ? 'Claude Code'
          : providerId === 'antigravity'
            ? 'Antigravity'
            : 'Codex'

  const modelsFor = (providerId: string): ModelItem[] =>
    agentModels
      .filter((m) => m.provider === providerId)
      .map((m) => {
        const display = String(m.display_name || m.id)
        const name = display
          .replace(/\s*\((Copilot|OpenCode|Claude Code|Codex)\)\s*$/i, '')
          .trim()
        return {
          id: m.id,
          name: name || m.id,
          description: `${keylessBadgeLabel(providerId)} · sesión reutilizada${m.capabilities?.cost_tier ? ` · ${m.capabilities.cost_tier}` : ''}`,
          provider: providerId,
          tier: 'keyless' as const,
          badge: keylessBadgeLabel(providerId),
        }
      })

  const codexModelItems: ModelItem[] = modelsFor('openai_codex')

  // Copilot always exposes the auto router; the rest come from the account catalog.
  const copilotCatalog = modelsFor('copilot')
  const copilotModels: ModelItem[] = copilotCatalog.length > 0
    ? copilotCatalog
    : [
        {
          id: 'copilot-auto',
          name: 'Copilot Auto',
          description: 'GitHub elige el modelo disponible según tu plan',
          provider: 'copilot',
          tier: 'keyless',
          badge: 'Copilot',
        },
      ]

  const opencodeModels: ModelItem[] = modelsFor('opencode')
  const claudeCodeModels: ModelItem[] = modelsFor('claude_code')

  const providers: ProviderMeta[] = [
    // 1. GitHub Copilot (live catalog from the account)
    {
      id: 'copilot',
      name: 'GitHub Copilot',
      description: 'Sesión activa · catálogo real de tu suscripción',
      type: 'keyless',
      isAvailable: Boolean(keylessStatus?.copilot?.authenticated),
      models: copilotModels,
    },
    // 2. OpenAI (Codex Desktop)
    {
      id: 'openai_codex',
      name: 'OpenAI (Codex Desktop)',
      description: 'Sesión oficial · modelos de tu suscripción',
      type: 'keyless',
      isAvailable: Boolean(keylessStatus?.openai_codex?.authenticated),
      models: codexModelItems,
    },
    // 3. OpenCode (native service, not an OpenAI-compatible endpoint)
    {
      id: 'opencode',
      name: 'OpenCode (servicio local)',
      description: 'API nativa de OpenCode a través de su CLI',
      type: 'keyless',
      isAvailable: Boolean(keylessStatus?.opencode?.running) && opencodeModels.length > 0,
      models: opencodeModels,
    },
    // 4. Claude Code (optional OpenAI-compatible bridge)
    {
      id: 'claude_code',
      name: 'Claude Code (puente local)',
      description: 'Requiere un puente OpenAI-compatible y CLAUDE_CODE_API_URL',
      type: 'keyless',
      isAvailable: Boolean(keylessStatus?.claude_code?.running),
      models: claudeCodeModels,
    },
    // 5. Google Antigravity (Google OAuth)
    {
      id: 'antigravity',
      name: 'Google Antigravity',
      description: 'Sesión OAuth de Google · sin API key',
      type: 'keyless',
      isAvailable: Boolean(keylessStatus?.antigravity?.authenticated || keylessStatus?.antigravity?.state === 'connected'),
      models: modelsFor('antigravity'),
    },
    // 5. OpenRouter Free Tier
    {
      id: 'free',
      name: 'OpenRouter Free Cloud',
      description: 'Modelos open-weight gratuitos listos para usar sin clave',
      type: 'free',
      isAvailable: true,
      models: FREE_MODELS,
    },
    // 6. Modelos Locales (Ollama / Llama.cpp)
    {
      id: 'local',
      name: 'Modelos Locales GGUF / Ollama',
      description: 'Ejecución offline y privada en tu hardware',
      type: 'local',
      isAvailable: installedLocalModels.length > 0,
      models: installedLocalModels,
    },
  ]

  // Cloud BYOK providers if keys configured
  const byokCategories = catalog?.categories.byok ?? []
  const configuredByok = byokCategories.filter((b) => b.configured)
  if (configuredByok.length > 0) {
    for (const b of configuredByok) {
      providers.push({
        id: b.provider,
        name: `${b.display_name || b.provider.toUpperCase()} (API Key)`,
        description: 'Conectado con tu propia API Key',
        type: 'cloud',
        isAvailable: true,
        models: [
          {
            id: b.id,
            name: b.display_name,
            description: `${b.provider.toUpperCase()} API key`,
            provider: b.provider,
            tier: 'cloud',
            badge: 'BYOK',
          },
        ],
      })
    }
  }

  // Active label resolution
  const activeProvider = providers.find((p) => p.models.some((m) => m.id === activeModelId))
  const activeModel = activeProvider?.models.find((m) => m.id === activeModelId)
  const currentDisplayName = activeModel ? activeModel.name : (activeModelId.split(/[\\/]/).pop()?.split(':')[0] || 'Modelo')

  const handleSelectModel = async (model: ModelItem) => {
    await onSave({
      default_model: model.id,
      preferred_provider: model.provider,
    })
    setIsOpen(false)
    setSelectedProviderId(null)
  }

  const handleSelectProvider = async (p: ProviderMeta) => {
    if (!p.isAvailable) return

    // If it's Copilot (Auto-selection), choose directly and close
    if (p.autoModel && p.models[0]) {
      await handleSelectModel(p.models[0])
      return
    }

    // Otherwise, transition view to show its models
    setSelectedProviderId(p.id)
  }

  const handleSetEffort = async (effort: 'Bajo' | 'Medio' | 'Alto') => {
    if (effort === 'Bajo') {
      await onSave({ speed_preference: 'high', quality_preference: 'low' })
    } else if (effort === 'Alto') {
      await onSave({ speed_preference: 'low', quality_preference: 'high' })
    } else {
      await onSave({ speed_preference: 'balanced', quality_preference: 'balanced' })
    }
  }

  const activeViewingProvider = providers.find((p) => p.id === selectedProviderId)

  return (
    <div className="model-selector-container" ref={dropdownRef}>
      {/* ── Pill Button in Top Header ── */}
      <button
        type="button"
        className={`model-selector-btn ${isOpen ? 'model-selector-btn--active' : ''}`}
        onClick={() => setIsOpen((prev) => !prev)}
        title="Seleccionar proveedor y modelo"
        aria-label="Selector de proveedor y modelo"
        aria-expanded={isOpen}
      >
        <span className="model-selector-btn__icon">
          {activeProvider?.id === 'copilot' ? <CopilotLogo width={15} height={15} /> :
           activeProvider?.id === 'openai_codex' ? <OpenAILogo width={15} height={15} /> :
           activeProvider?.id === 'claude_code' ? <ClaudeLogo width={15} height={15} /> :
           activeProvider?.id === 'opencode' ? <OpenCodeLogo width={15} height={15} /> :
           activeProvider?.id === 'antigravity' ? <AntigravityLogo width={15} height={15} /> :
           activeProvider?.type === 'local' ? <LocalIcon /> :
           activeProvider?.type === 'free' ? <FreeIcon /> : <CloudIcon />}
        </span>
        <span className="model-selector-btn__label">{currentDisplayName}</span>
        <span className="model-selector-btn__effort">{activeEffort}</span>
        <span className="model-selector-btn__chevron">▼</span>
      </button>

      {/* ── Dropdown Dialog ── */}
      {isOpen && (
        <div className="model-dropdown-menu" role="dialog" aria-label="Proveedores y modelos disponibles">
          {/* VISTA 1: LISTA DE PROVEEDORES DISPONIBLES */}
          {!selectedProviderId && (
            <>
              <div className="model-dropdown__section-title">
                <span>Seleccionar Proveedor</span>
              </div>
              <div className="model-dropdown__free-tier-note">
                Elige un proveedor activo para ver y usar sus modelos autorizados.
              </div>

              {providers.map((p) => {
                const isSelected = activeProvider?.id === p.id
                return (
                  <button
                    key={p.id}
                    type="button"
                    className={`model-dropdown__item ${isSelected ? 'model-dropdown__item--selected' : ''} ${
                      !p.isAvailable ? 'model-dropdown__item--unavailable' : ''
                    }`}
                    onClick={() => void handleSelectProvider(p)}
                    title={p.isAvailable ? p.description : 'No configurado o sesión no iniciada'}
                    disabled={!p.isAvailable}
                  >
                    <div className="model-dropdown__item-info">
                      <div className="model-dropdown__item-header">
                        <span style={{ display: 'inline-flex', alignItems: 'center', marginRight: 6 }}>
                          {p.id === 'copilot' ? <CopilotLogo width={15} height={15} /> :
                           p.id === 'openai_codex' ? <OpenAILogo width={15} height={15} /> :
                           p.id === 'claude_code' ? <ClaudeLogo width={15} height={15} /> :
                           p.id === 'opencode' ? <OpenCodeLogo width={15} height={15} /> :
                           p.id === 'antigravity' ? <AntigravityLogo width={15} height={15} /> :
                           p.type === 'local' ? <LocalIcon /> :
                           p.type === 'free' ? <FreeIcon /> : <CloudIcon />}
                        </span>
                        <span className="model-dropdown__item-name">{p.name}</span>
                        {p.autoModel && (
                          <span className="model-dropdown__badge model-dropdown__badge--free">Auto</span>
                        )}
                        {!p.isAvailable && (
                          <span className="model-dropdown__badge model-dropdown__badge--auth">Inactivo</span>
                        )}
                      </div>
                      <span className="model-dropdown__item-desc">{p.description}</span>
                    </div>

                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, opacity: p.isAvailable ? 1 : 0.4 }}>
                      {isSelected && <span className="model-dropdown__check" style={{ marginRight: 4 }}>✓</span>}
                      {p.isAvailable && !p.autoModel && <ChevronRightIcon />}
                    </div>
                  </button>
                )
              })}
            </>
          )}

          {/* VISTA 2: MODELOS DEL PROVEEDOR SELECCIONADO */}
          {selectedProviderId && activeViewingProvider && (
            <>
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 8,
                  padding: '8px 10px',
                  borderBottom: '1px solid rgba(255, 255, 255, 0.08)',
                  marginBottom: 6,
                }}
              >
                <button
                  type="button"
                  className="validate-btn"
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 6,
                    padding: '3px 8px',
                    fontSize: 11,
                  }}
                  onClick={() => setSelectedProviderId(null)}
                >
                  <BackArrowIcon />
                  <span>Volver a proveedores</span>
                </button>
                <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--chalk, #eee)' }}>
                  {activeViewingProvider.name}
                </span>
              </div>

              {activeViewingProvider.models.length === 0 ? (
                <div className="model-dropdown__free-tier-note">
                  No se encontraron modelos disponibles para este proveedor.
                </div>
              ) : (
                activeViewingProvider.models.map((m) => {
                  const isSelected = activeModelId === m.id
                  return (
                    <button
                      key={m.id}
                      type="button"
                      className={`model-dropdown__item ${isSelected ? 'model-dropdown__item--selected' : ''}`}
                      onClick={() => void handleSelectModel(m)}
                      title={m.description}
                    >
                      <div className="model-dropdown__item-info">
                        <div className="model-dropdown__item-header">
                          <span className="model-dropdown__item-name">{m.name}</span>
                          {m.badge && (
                            <span className="model-dropdown__badge model-dropdown__badge--free">{m.badge}</span>
                          )}
                        </div>
                        <span className="model-dropdown__item-desc">{m.description}</span>
                      </div>
                      {isSelected && <span className="model-dropdown__check">✓</span>}
                    </button>
                  )
                })
              )}
            </>
          )}

          <div className="model-dropdown__divider" />

          {/* 4. Selector de Esfuerzo */}
          <div className="model-dropdown__effort-row">
            <span>Esfuerzo</span>
            <div className="model-dropdown__effort-pills">
              {(['Bajo', 'Medio', 'Alto'] as const).map((effort) => (
                <button
                  key={effort}
                  type="button"
                  className={`model-dropdown__effort-pill ${activeEffort === effort ? 'model-dropdown__effort-pill--active' : ''}`}
                  onClick={() => void handleSetEffort(effort)}
                >
                  {effort}
                </button>
              ))}
            </div>
          </div>

        </div>
      )}
    </div>
  )
}
