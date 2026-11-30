import React, { useState, useRef, useEffect, KeyboardEvent } from 'react'
import { useAgent } from '../../hooks/useAgent'
import { useSettings } from '../../hooks/useSettings'
import { playConfiguredSound } from '../../lib/soundEffects'
import { HelixLogo } from '../HelixLogo/HelixLogo'
import MessageBubble from './MessageBubble'
import ConfirmationPrompt from './ConfirmationPrompt'
import QuestionCard from './QuestionCard'
import TaskStatusBar from './TaskStatusBar'
import ModelFallbackBar from './ModelFallbackBar'
import { toggleSummaryExpanded } from './taskExecutionSummary'
import { getFloatingInputKeyAction, getFloatingInputSize } from './floatingInputBehavior'
import {
  filterMentionOptions,
  findActiveMention,
  replaceActiveMention,
  type ActiveMention,
  type MentionOption,
} from './mentionAutocomplete'
import {
  CHAT_ATTACHMENT_ACCEPT,
  getAttachmentMimeType,
  validateAttachmentSelection,
} from './attachmentFiles'
import { splitSkillMentions, splitWorkflowMentions } from './skillMentions'
import { getTaskProgressMessage } from './taskProgressMessage'
import type {
  ChatAttachment,
  MCPServerStatus,
  SkillSummary,
  WorkflowDefinition,
} from '../../types/global'
import ModelSelectorDropdown from './ModelSelectorDropdown'
import { LiveVoice } from '../LiveVoice/LiveVoice'
import { NormalAudioButton } from '../NormalAudio/NormalAudioButton'
import { SubagentAvatar } from '../AgentPanel/SubagentAvatar'
import './FloatingUI.css'

function AtomIcon({ className }: { className?: string }) {
  return (
    <svg
      className={className}
      width="15"
      height="15"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <circle cx="12" cy="12" r="1.8" fill="currentColor" />
      <ellipse cx="12" cy="12" rx="9" ry="3.8" transform="rotate(30 12 12)" />
      <ellipse cx="12" cy="12" rx="9" ry="3.8" transform="rotate(-30 12 12)" />
      <ellipse cx="12" cy="12" rx="9" ry="3.8" transform="rotate(90 12 12)" />
    </svg>
  )
}

function ChevronDownIcon({ className }: { className?: string }) {
  return (
    <svg
      className={className}
      width="13"
      height="13"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <polyline points="6 9 12 15 18 9" />
    </svg>
  )
}

export default function FloatingUI() {
  const [isLiveVoiceOpen, setIsLiveVoiceOpen] = useState(false)
  const [isLiveVoiceSuppressed, setIsLiveVoiceSuppressed] = useState(false)
  const {
    settings: voiceSettings,
    isLoading: isVoiceSettingsLoading,
    isSaving: isVoiceSettingsSaving,
    error: voiceSettingsError,
    loadSettings,
    saveSettings,
  } = useSettings()
  const tasksWithErrorSoundRef = useRef(new Set<string>())
  const {
    messages, conversationHistory, conversationHistoryError, conversationId, isLoading, tasks, agentUpdates, agentStatus, currentModel, currentProvider,
    taskCount, pendingConfirmation, pendingQuestion, fallbackEvent, browserProgress, browserFrame,
    sendMessage, selectConversation, deleteConversation, startNewConversation,
    cancelTask, pauseTask, resumeTask, confirmAction, rejectAction, answerQuestion, dismissFallback
  } = useAgent({
    persistConversation: true,
    onTaskUpdate: (task) => {
      if (voiceSettings.sound_effects_enabled === false) return
      for (const call of task.execution_summary?.tool_calls ?? []) {
        const kind = call.status === 'succeeded' ? 'success' : 'error'
        if (kind === 'error') {
          tasksWithErrorSoundRef.current.add(task.id)
          if (tasksWithErrorSoundRef.current.size > 200) {
            const oldestTaskId = tasksWithErrorSoundRef.current.values().next().value
            if (oldestTaskId) tasksWithErrorSoundRef.current.delete(oldestTaskId)
          }
        }
        const preset = kind === 'success'
          ? voiceSettings.success_sound_preset ?? 'helix_chime'
          : voiceSettings.error_sound_preset ?? 'low_buzz'
        void playConfiguredSound(kind, preset).catch((error: unknown) => {
          console.error(`[FloatingUI] Could not play ${kind} action sound:`, error)
        })
      }
      if (task.status === 'failed' && !tasksWithErrorSoundRef.current.has(task.id)) {
        tasksWithErrorSoundRef.current.add(task.id)
        void playConfiguredSound('error', voiceSettings.error_sound_preset ?? 'low_buzz').catch((error: unknown) => {
          console.error('[FloatingUI] Could not play task error sound:', error)
        })
        if (tasksWithErrorSoundRef.current.size > 200) {
          const oldestTaskId = tasksWithErrorSoundRef.current.values().next().value
          if (oldestTaskId) tasksWithErrorSoundRef.current.delete(oldestTaskId)
        }
      }
    },
  })

  const [inputText, setInputText] = useState('')
  const [voiceSettingsReady, setVoiceSettingsReady] = useState(false)
  const [isVoiceCapturing, setIsVoiceCapturing] = useState(false)
  const [showTaskSummary, setShowTaskSummary] = useState(false)
  const [showThoughtProgress, setShowThoughtProgress] = useState(false)
  const [pinnedThoughtTaskId, setPinnedThoughtTaskId] = useState<string | null>(null)
  const [showConversationHistory, setShowConversationHistory] = useState(false)
  const [skills, setSkills] = useState<SkillSummary[]>([])
  const [workflows, setWorkflows] = useState<WorkflowDefinition[]>([])
  const [mcpServers, setMcpServers] = useState<MCPServerStatus[]>([])
  const [activeMention, setActiveMention] = useState<ActiveMention | null>(null)
  const [selectedMentionIndex, setSelectedMentionIndex] = useState(0)
  const [attachmentError, setAttachmentError] = useState<string | null>(null)
  const [isReadingAttachments, setIsReadingAttachments] = useState(false)
  const [taskClock, setTaskClock] = useState(Date.now())
  const messagesEndRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const inputHighlightRef = useRef<HTMLDivElement>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const [attachments, setAttachments] = useState<ChatAttachment[]>([])
  const [showSessionInfo, setShowSessionInfo] = useState(false)
  const [providerUsageSummary, setProviderUsageSummary] = useState<string>('Disponible')
  const [goalModeActive, setGoalModeActive] = useState(false)
  const suppressedMode = voiceSettings.floating_ui_mode === 'suppressed'

  useEffect(() => {
    document.body.classList.toggle(
      'floating-ui-transparent',
      suppressedMode || isLiveVoiceSuppressed,
    )
    return () => document.body.classList.remove('floating-ui-transparent')
  }, [suppressedMode, isLiveVoiceSuppressed])

  const setLiveVoiceSuppressed = async (suppressed: boolean) => {
    try {
      const applied = await window.helix?.setLiveVoiceMode?.(true, suppressed)
      if (!applied) {
        throw new Error('The Live Voice window mode was not applied.')
      }
      setIsLiveVoiceSuppressed(suppressed)
    } catch (error) {
      console.error('[FloatingUI] Failed to change Live Voice window mode:', error)
    }
  }

  useEffect(() => {
    if (!window.helix?.setFloatingWindowMode) return
    void window.helix.setFloatingWindowMode(suppressedMode ? 'suppressed' : 'full')
      .catch((error) => console.error('[FloatingUI] Failed to resize floating window:', error))
  }, [suppressedMode])

  useEffect(() => {
    void loadSettings().finally(() => setVoiceSettingsReady(true))
  }, [loadSettings])

  useEffect(() => {
    const captureStarted = window.helix.onVoiceCaptureStarted(() => {
      setIsVoiceCapturing(true)
    })
    const captureStopped = window.helix.onVoiceCaptureStopped(() => {
      setIsVoiceCapturing(false)
    })
    return () => {
      captureStarted()
      captureStopped()
    }
  }, [])

  // Auto-scroll to latest message
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  useEffect(() => {
    const input = inputRef.current
    if (!input) return
    input.style.height = 'auto'
    const size = getFloatingInputSize(input.scrollHeight)
    input.style.height = size.height
    input.style.overflowY = size.overflowY
  }, [inputText])

  useEffect(() => {
    const input = inputRef.current
    const container = input?.parentElement
    if (!input || !container) return
    const resize = () => {
      input.style.height = 'auto'
      const size = getFloatingInputSize(input.scrollHeight)
      input.style.height = size.height
      input.style.overflowY = size.overflowY
    }
    const observer = new ResizeObserver(resize)
    observer.observe(container)
    return () => observer.disconnect()
  }, [])

  useEffect(() => {
    if (!showSessionInfo) return
    let cancelled = false
    void window.helix?.getProviders?.().then((providers) => {
      if (cancelled || !Array.isArray(providers)) return
      const activeId = currentProvider || voiceSettings.preferred_provider || ''
      const match = providers.find((p) => p.id === activeId) || providers.find((p) => p.configured)
      if (!match) return
      const keys = Array.isArray(match.keys) ? match.keys : []
      const configured = keys.filter((k) => k.configured)
      const healthy = configured.filter((k) => k.health === 'healthy')
      setProviderUsageSummary(
        configured.length > 0
          ? `${healthy.length}/${configured.length} claves activas`
          : `${match.models_available ?? 0} modelos disponibles`,
      )
    }).catch(() => {})
    return () => { cancelled = true }
  }, [showSessionInfo, currentProvider, voiceSettings.preferred_provider])

  useEffect(() => {
    if (!goalModeActive) return
    const activeGoalTask = tasks.find((t) => t.status === 'running' || t.status === 'paused')
    if (!activeGoalTask && !isLoading) {
      setGoalModeActive(false)
      return
    }
    const onKeyDown = (event: globalThis.KeyboardEvent) => {
      const target = event.target as HTMLElement | null
      const inEditable = Boolean(
        target && (target.tagName === 'TEXTAREA' || target.tagName === 'INPUT' || target.isContentEditable),
      )
      if (event.key === 'Escape' && activeGoalTask) {
        event.preventDefault()
        cancelTask(activeGoalTask.id)
        setGoalModeActive(false)
        return
      }
      if ((event.key === 'k' || event.key === 'K') && !inEditable && activeGoalTask) {
        event.preventDefault()
        if (activeGoalTask.status === 'paused') {
          resumeTask(activeGoalTask.id)
        } else {
          pauseTask(activeGoalTask.id)
        }
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [goalModeActive, tasks, isLoading, cancelTask, pauseTask, resumeTask])

  // Listen for show-tasks event from main process
  useEffect(() => {
    const cleanup = window.helix?.onShowTasks(() => setShowTaskSummary(true))
    return cleanup
  }, [])

  useEffect(() => {
    if (!activeMention || !['@', '/', '#'].includes(activeMention.trigger)) return
    const timeout = window.setTimeout(() => {
      const request = activeMention.trigger === '@'
        ? window.helix.getSkills().then(setSkills)
        : activeMention.trigger === '/'
          ? window.helix.getWorkflows().then(setWorkflows)
          : window.helix.getMcpServers().then(setMcpServers)
      void request.catch((error: unknown) => {
        console.error('[FloatingUI] Failed to refresh mention suggestions:', error)
      })
    }, 200)
    return () => {
      window.clearTimeout(timeout)
    }
  }, [activeMention?.trigger, activeMention?.query])

  const mentionOptions: MentionOption[] = [
    ...skills.map((skill) => ({
      trigger: '@' as const,
      name: skill.name,
      description: skill.description,
    })),
    ...mcpServers
      .filter((server) => server.enabled !== false)
      .map((server) => ({
        trigger: '#' as const,
        name: server.name,
        description: `MCP server · ${server.tool_count} tools`,
      })),
    ...workflows.map((workflow) => ({
        trigger: '/' as const,
      name: workflow.id,
      description: workflow.description || workflow.name,
    })),
  ]
  const filteredMentionOptions = filterMentionOptions(mentionOptions, activeMention)

  // La recarga asíncrona de workflows/MCP puede encoger la lista filtrada y dejar el índice
  // guardado fuera de rango: se acota para que la opción resaltada y el teclado sigan
  // coherentes (el guardado de la selección ya está protegido en handleKeyDown).
  useEffect(() => {
    setSelectedMentionIndex((current) => (
      current < filteredMentionOptions.length ? current : 0
    ))
  }, [filteredMentionOptions.length])

  const inputSegments = splitSkillMentions(
    inputText,
    skills.map((skill) => skill.name),
  ).flatMap((segment) => {
    if (segment.isSkillMention) {
      return [{ value: segment.value, className: 'skill-mention' }]
    }
    return splitWorkflowMentions(
      segment.value,
      workflows.map((workflow) => workflow.id),
    ).map((workflowSegment) => ({
      value: workflowSegment.value,
      className: workflowSegment.isWorkflowMention ? 'workflow-mention' : undefined,
    }))
  })

  const handleSend = () => {
    const text = inputText.trim()
    if ((!text && attachments.length === 0) || isLoading || isReadingAttachments) return
    if (text.toLowerCase().startsWith('*goal')) {
      setGoalModeActive(true)
    }
    setPinnedThoughtTaskId(null)
    setShowThoughtProgress(false)
    sendMessage(text, attachments)
    setInputText('')
    setAttachments([])
    setAttachmentError(null)
    setActiveMention(null)
  }

  const handleModeToggle = () => {
    const nextMode = suppressedMode ? 'full' : 'suppressed'
    void window.helix?.setFloatingWindowMode(nextMode)
      .catch((error) => console.error('[FloatingUI] Failed to resize floating window:', error))
    void saveSettings({
      floating_ui_mode: nextMode,
      ...(nextMode === 'suppressed' ? { voice_response_enabled: true, voice_enabled: true } : {}),
    })
  }

  const readAttachments = async (files: FileList | File[] | null) => {
    if (!files) return
    const incoming = Array.from(files)
    const validationError = validateAttachmentSelection(
      attachments.map(({ name, size, mime_type }) => ({
        name,
        size,
        type: mime_type,
      })),
      incoming,
    )
    if (validationError) {
      setAttachmentError(validationError)
      return
    }

    setIsReadingAttachments(true)
    try {
      const next = await Promise.all(incoming.map(async (file) => ({
        name: file.name,
        mime_type: getAttachmentMimeType(file),
        size: file.size,
        data_base64: await new Promise<string>((resolve, reject) => {
          const reader = new FileReader()
          reader.onload = () => {
            const result = reader.result
            if (typeof result !== 'string' || !result.startsWith('data:')) {
              reject(new Error('The selected file could not be read.'))
              return
            }
            const separator = result.indexOf(',')
            if (separator < 0) {
              reject(new Error('The selected file could not be read.'))
              return
            }
            resolve(result.slice(separator + 1))
          }
          reader.onerror = () => reject(
            reader.error ?? new Error('The selected file could not be read.'),
          )
          reader.readAsDataURL(file)
        }),
      })))
      setAttachments((current) => [...current, ...next])
      setAttachmentError(null)
    } catch (error) {
      console.error('[FloatingUI] Failed to read chat attachment:', error)
      setAttachmentError('Could not read the selected file. Try choosing it again.')
    } finally {
      setIsReadingAttachments(false)
    }
  }

  const handleInputPaste = (event: React.ClipboardEvent<HTMLTextAreaElement>) => {
    const imageFiles = Array.from(event.clipboardData.items)
      .filter((item) => item.kind === 'file' && item.type.startsWith('image/'))
      .map((item) => item.getAsFile())
      .filter((file): file is File => Boolean(file))
    if (imageFiles.length === 0) return
    event.preventDefault()
    void readAttachments(imageFiles)
  }

  const handleInputDrop = (event: React.DragEvent<HTMLTextAreaElement>) => {
    const files = Array.from(event.dataTransfer.files)
    if (files.length === 0) return
    event.preventDefault()
    void readAttachments(files)
  }

  const updateInput = (value: string, caretPosition: number) => {
    const nextMention = findActiveMention(value, caretPosition)
    setInputText(value)
    setActiveMention(nextMention)
    setSelectedMentionIndex(0)
  }

  const selectMention = (option: MentionOption) => {
    if (!activeMention) return
    const replacement = replaceActiveMention(inputText, activeMention, option)
    setInputText(replacement.value)
    setActiveMention(null)
    requestAnimationFrame(() => {
      inputRef.current?.focus()
      inputRef.current?.setSelectionRange(
        replacement.caretPosition,
        replacement.caretPosition,
      )
    })
  }

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (suppressedMode && e.key === 'Escape') {
      e.preventDefault()
      handleModeToggle()
      return
    }
    const action = getFloatingInputKeyAction(
      e.key,
      e.shiftKey,
      filteredMentionOptions.length > 0,
      Boolean(activeMention),
    )
    if (action === 'move-down' || action === 'move-up') {
      e.preventDefault()
      setSelectedMentionIndex((current) => (
        (current + (action === 'move-down' ? 1 : -1) + filteredMentionOptions.length)
        % filteredMentionOptions.length
      ))
      return
    }
    if (action === 'select-mention') {
      e.preventDefault()
      // Caso borde: los workflows y los servidores MCP se recargan de forma asíncrona mientras se
      // teclea, así que la lista filtrada puede encogerse y dejar el índice seleccionado fuera de
      // rango. Sin esta comprobación, replaceActiveMention recibiría undefined y leería
      // option.trigger sobre undefined (TypeError) al pulsar Tab/Enter.
      const mentionOption = filteredMentionOptions[selectedMentionIndex]
      if (mentionOption) {
        selectMention(mentionOption)
      } else {
        // No hay nada que insertar: se cierra el menú y se reinicia el índice para que el
        // siguiente Enter envíe el mensaje en lugar de quedar bloqueado.
        setActiveMention(null)
        setSelectedMentionIndex(0)
      }
      return
    }
    if (action === 'dismiss-mentions') {
      e.preventDefault()
      setActiveMention(null)
      return
    }
    if (action === 'send') {
      e.preventDefault()
      handleSend()
    }
  }

  const handleStopTask = () => {
    const runningTask = tasks.find((t) => t.status === 'running')
    if (runningTask) cancelTask(runningTask.id)
  }

  const openToolbox = () => window.helix?.openToolbox()

  const statusDotClass = {
    idle: 'status-dot--idle',
    busy: 'status-dot--busy',
    listening: 'status-dot--listening',
    executing: 'status-dot--busy',
    waiting_confirmation: 'status-dot--warning',
    error: 'status-dot--error'
  }[agentStatus] ?? 'status-dot--idle'

  const runningTasks = tasks.filter((task) => (
    task.status === 'running'
    || task.status === 'queued'
    || task.status === 'retrying'
    || task.status === 'waiting_confirmation'
    || task.status === 'paused'
  ))
  const activeTask = tasks.find((task) => task.status === 'running')
    ?? tasks.find((task) => task.status === 'retrying')
    ?? tasks.find((task) => task.status === 'waiting_confirmation')
    ?? tasks.find((task) => task.status === 'queued')
    ?? tasks.find((task) => task.status === 'paused')
  const activeProgressMessage = getTaskProgressMessage(activeTask, taskClock)
  const thoughtTask = activeTask
    ?? tasks.find((task) => task.id === pinnedThoughtTaskId)
    ?? null
  const thoughtEvents = thoughtTask ? [
    ...thoughtTask.execution_summary?.steps?.map((step) => ({
      id: step.id,
      kind: step.status === 'failed' ? 'error' : step.status === 'completed' ? 'result' : 'action',
      text: step.detail || step.label,
    })) ?? [],
    ...thoughtTask.execution_summary?.tool_calls?.map((call, index) => ({
      id: call.id || `tool-${index}`,
      kind: call.status === 'failed' ? 'error' : 'action',
      text: call.tool + (call.result_summary ? ` — ${call.result_summary}` : ''),
    })) ?? [],
    ...thoughtTask.model_requests?.map((request) => ({
      id: request.request_id,
      kind: request.status === 'failed' ? 'error' : request.status === 'succeeded' ? 'result' : 'action',
      text: request.status === 'failed'
        ? `Model failed ${request.provider}/${request.model}${request.error ? ` — ${request.error.code}: ${request.error.message}` : ''}`
        : `${request.status === 'attempting' ? 'Selecting' : 'Selected'} ${request.provider}/${request.model}`,
    })) ?? [],
  ].filter((event, index, events) => (
    events.findIndex((candidate) => candidate.text === event.text) === index
  )) : []

  const subagents = runningTasks.filter((t) => t.task_type === 'subagent' || t.is_subagent === true)
  const activeSubagent = (thoughtTask?.task_type === 'subagent' || thoughtTask?.is_subagent === true ? thoughtTask : null)
    ?? (subagents.length > 0 ? subagents[0] : null)
  const activeSubagentName = activeSubagent ? (activeSubagent.name || activeSubagent.role || 'subagent') : null
  const activeSubagentColor = activeSubagent && 'color' in activeSubagent && typeof activeSubagent.color === 'string'
    ? activeSubagent.color
    : undefined

  useEffect(() => {
    if (activeTask?.id) {
      setPinnedThoughtTaskId(activeTask.id)
    }
  }, [activeTask?.id])

  useEffect(() => {
    if (!activeTask) return
    setTaskClock(Date.now())
    const timer = window.setInterval(() => setTaskClock(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [activeTask?.id])

  return (
        <div className={`floating-ui ${suppressedMode ? 'floating-ui--suppressed' : ''}${isLiveVoiceSuppressed ? ' floating-ui--live-suppressed' : ''}`}>
      {/* ── Header ─────────────────────────────── */}
      <div className="floating-ui__header" style={{ WebkitAppRegion: 'drag' } as React.CSSProperties}>
        <div className="floating-ui__brand">
          <HelixLogo size="sm" showText={true} />
        </div>
        <div className="floating-ui__header-actions" style={{ WebkitAppRegion: 'no-drag' } as React.CSSProperties}>
          <button
            className={`icon-btn ${showConversationHistory ? 'icon-btn--active' : ''}`}
            onClick={() => setShowConversationHistory((visible) => !visible)}
            title="Open chat history"
            aria-label="Open chat history"
            aria-expanded={showConversationHistory}
          >
            <HistoryIcon />
          </button>
          <button
            className="icon-btn"
            onClick={() => window.helix?.openAgentPanel()}
            title="Open subagent workspace"
            aria-label="Open subagent workspace"
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <circle cx="9" cy="8" r="3" />
              <path d="M3.5 19v-1a5.5 5.5 0 0 1 11 0v1" />
              <path d="M16 5.5a3 3 0 0 1 0 5.8M17 14a5 5 0 0 1 3.5 4.8V19" />
            </svg>
          </button>
          <button
            className="icon-btn"
            onClick={() => window.helix?.toggleOrchestrationGraph()}
            title="Mostrar/ocultar grafo de orquestación"
            aria-label="Mostrar u ocultar grafo de orquestación"
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <circle cx="12" cy="12" r="2.5" />
              <circle cx="4" cy="5" r="2" />
              <circle cx="20" cy="6" r="2" />
              <circle cx="5" cy="20" r="2" />
              <circle cx="19" cy="19" r="2" />
              <path d="M10 10 5.5 6.5M14 10l4-2.8M10.5 14l-4 4M13.5 14l3.8 3.5" />
            </svg>
          </button>
          <button
            className="icon-btn"
            onClick={openToolbox}
            title="Open Toolbox & Control Center"
            aria-label="Open Toolbox"
          >
            <GearIcon />
          </button>
          <button
            className={`icon-btn ${suppressedMode ? 'icon-btn--active' : ''}`}
            onClick={handleModeToggle}
            title={suppressedMode ? 'Exit suppression mode' : 'Enable suppression mode'}
            aria-label={suppressedMode ? 'Exit suppression mode' : 'Enable suppression mode'}
            aria-pressed={suppressedMode}
          >
            <span className="floating-ui__suppression-glyph" aria-hidden="true">—</span>
          </button>
          <button
            className="icon-btn floating-ui__quit-btn"
            onClick={() => window.helix?.quit()}
            title="Salir completamente de HELIX"
            aria-label="Salir de HELIX"
          >
            <QuitIcon />
            <span>Salir</span>
          </button>
        </div>
      </div>

      {/* ── Subheader / Model Selector Strip ──── */}
      <div className="floating-ui__model-strip" style={{ WebkitAppRegion: 'no-drag' } as React.CSSProperties}>
        <div className="floating-ui__model-strip-left">
          <ModelSelectorDropdown
            settings={voiceSettings}
            onSave={saveSettings}
          />
          <button
            type="button"
            className={`floating-ui__info-btn ${showSessionInfo ? 'active' : ''}`}
            onClick={() => setShowSessionInfo((prev) => !prev)}
            title="Información de proveedor, modelo y tokens"
          >
            ⓘ
          </button>
          {showSessionInfo && (
            <div className="floating-ui__info-popover">
              <div className="floating-ui__info-row">
                <span>Proveedor</span>
                <strong>{currentProvider || voiceSettings.preferred_provider || 'auto'}</strong>
              </div>
              <div className="floating-ui__info-row">
                <span>Modelo</span>
                <strong>{currentModel || voiceSettings.default_model || 'auto'}</strong>
              </div>
              <div className="floating-ui__info-row">
                <span>Tokens conv.</span>
                <strong>~{Math.max(1, Math.round(messages.reduce((sum, m) => sum + (m.content?.length ?? 0), 0) / 4))}</strong>
              </div>
              <div className="floating-ui__info-row">
                <span>Uso proveedor</span>
                <strong>{providerUsageSummary}</strong>
              </div>
              <button
                type="button"
                className="floating-ui__compact-btn"
                onClick={() => {
                  setShowSessionInfo(false)
                  sendMessage('*compacting', [])
                }}
              >
                Compactar (*compacting)
              </button>
            </div>
          )}
        </div>
        <div className="floating-ui__model-strip-right">
          {goalModeActive && activeTask && (
            <span className="floating-ui__goal-pill">
              *GOAL {activeTask.status === 'paused' ? 'PAUSADO' : 'ACTIVO'}
              <button
                type="button"
                className="floating-ui__goal-action"
                onClick={() => (activeTask.status === 'paused' ? resumeTask(activeTask.id) : pauseTask(activeTask.id))}
                title="Pausar/Reanudar (k)"
              >
                {activeTask.status === 'paused' ? '▶ k' : '⏸ k'}
              </button>
              <button
                type="button"
                className="floating-ui__goal-action"
                onClick={() => {
                  cancelTask(activeTask.id)
                  setGoalModeActive(false)
                }}
                title="Detener (Esc)"
              >
                ■ Esc
              </button>
            </span>
          )}
          <span className="floating-ui__status-pill" title={`Estado de HELIX: ${agentStatus}`}>
            <span className={`status-dot ${statusDotClass}`} />
            <span className="floating-ui__status-text">{agentStatus}</span>
          </span>
        </div>
      </div>

      {/* ── Model Fallback Bar ─────────────────── */}
      {fallbackEvent && (
        <ModelFallbackBar event={fallbackEvent} onDismiss={dismissFallback} />
      )}

      {/* ── Conversation Area ──────────────────── */}
      {showConversationHistory ? (
        <section className="conversation-history" aria-label="Chat history">
          <div className="conversation-history__header">
            <div>
              <h2 className="conversation-history__title">Chat history</h2>
              <p className="conversation-history__description">Saved locally on this device.</p>
            </div>
            <button
              className="conversation-history__new"
              disabled={isLoading}
              onClick={() => {
                startNewConversation()
                setShowConversationHistory(false)
              }}
            >
              + New chat
            </button>
          </div>
          {conversationHistoryError && (
            <p className="conversation-history__error" role="alert">{conversationHistoryError}</p>
          )}
          {conversationHistory.length === 0 ? (
            <p className="conversation-history__empty">Your conversations will appear here.</p>
          ) : (
            <div className="conversation-history__list">
              {conversationHistory.map((conversation) => (
                <article
                  className="conversation-history__item"
                  key={conversation.id}
                >
                  <button
                    type="button"
                    className="conversation-history__open"
                    disabled={isLoading}
                    onClick={() => {
                      selectConversation(conversation.id)
                      setShowConversationHistory(false)
                    }}
                  >
                    <span className="conversation-history__item-title">{conversation.title}</span>
                    <span className="conversation-history__item-preview">
                      {conversation.messages[conversation.messages.length - 1]?.content}
                    </span>
                    <time className="conversation-history__item-date" dateTime={conversation.updatedAt}>
                      {new Date(conversation.updatedAt).toLocaleString()}
                    </time>
                  </button>
                  <button
                    type="button"
                    className="conversation-history__delete"
                    disabled={isLoading}
                    onClick={() => {
                      const deletingCurrent = conversation.id === conversationId
                      const deleted = deleteConversation(conversation.id)
                      if (deleted && deletingCurrent) startNewConversation()
                    }}
                    aria-label={`Delete conversation: ${conversation.title}`}
                    title="Delete conversation"
                  >
                    ×
                  </button>
                </article>
              ))}
            </div>
          )}
        </section>
      ) : (
        <div className="floating-ui__messages">
          {messages.length === 0 && (
            <div className="floating-ui__empty">
              <HelixLogo size="lg" showText={false} className="floating-ui__empty-logo" />
              <p className="floating-ui__empty-text">HELIX is ready. Ask anything or give an OS command.</p>
            </div>
          )}
          {messages.map((msg, idx) => (
            <MessageBubble
              key={`${msg.timestamp}-${idx}`}
              message={msg}
              skillNames={skills.map((skill) => skill.name)}
              workflowIds={workflows.map((workflow) => workflow.id)}
              agentUpdates={agentUpdates}
            />
          ))}
          {(isLoading || pinnedThoughtTaskId) && (thoughtEvents.length > 0 || subagents.length > 0 || (activeTask && (activeTask.execution_summary?.tool_calls?.length ?? 0) > 0)) && (
            <div className="thinking-progress" aria-live="polite">
              <button
                type="button"
                className="thinking-progress__toggle"
                aria-expanded={showThoughtProgress}
                onClick={() => setShowThoughtProgress((visible) => !visible)}
              >
                {activeSubagentName ? (
                  <SubagentAvatar
                    name={activeSubagentName}
                    color={activeSubagentColor}
                    size={16}
                  />
                ) : (
                  <AtomIcon className={`thinking-progress__icon ${isLoading ? 'is-active' : ''}`} />
                )}
                <span className="thinking-progress__label">
                  {browserProgress
                    ? `${browserProgress.status === 'running' ? 'Browser' : `Browser ${browserProgress.status}`}: ${browserProgress.action}`
                    : activeProgressMessage}
                </span>
                <ChevronDownIcon
                  className={`thinking-progress__arrow ${showThoughtProgress ? 'is-open' : ''}`}
                />
              </button>
              {showThoughtProgress && (
                <ul className="thinking-progress__list">
                  {subagents.length > 0 && (
                    <div className="thinking-progress__subagents-group">
                      {subagents.map((sub) => (
                        <li className="thinking-progress__event thinking-progress__event--subagent" key={sub.id}>
                          <SubagentAvatar
                            name={sub.name || sub.role || 'subagent'}
                            color={'color' in sub && typeof sub.color === 'string' ? sub.color : undefined}
                            size={14}
                          />
                          <span>
                            <strong>{sub.name || (sub.role ? `Subagente · ${sub.role}` : 'Subagente')}:</strong>{' '}
                            {sub.execution_summary?.progress_label || sub.current_action || sub.status || 'Thinking…'}
                          </span>
                        </li>
                      ))}
                    </div>
                  )}
                  {thoughtEvents.length > 0 ? (
                    thoughtEvents.map((event) => (
                      <li
                        className={`thinking-progress__event thinking-progress__event--${event.kind}`}
                        key={event.id}
                      >
                        <span className="thinking-progress__event-bullet">•</span>
                        <span>{event.text}</span>
                      </li>
                    ))
                  ) : subagents.length === 0 ? (
                    <li className="thinking-progress__event">
                      <span className="thinking-progress__event-bullet">•</span>
                      <span>
                        {thoughtTask?.status === 'completed'
                          ? 'Task completed.'
                          : 'Analyzing the request…'}
                      </span>
                    </li>
                  ) : null}
                </ul>
              )}
            </div>
          )}
          {browserFrame && (
            <section className="browser-live-viewer" aria-label="HELIX browser activity">
              <div className="browser-live-viewer__header" aria-live="polite">
                <strong>Browser activity</strong>
                {browserProgress && (
                  <span>
                    {browserProgress.status === 'running' ? 'Working' : browserProgress.status}
                    {`: ${browserProgress.action}`}
                  </span>
                )}
              </div>
              <img
                className="browser-live-frame"
                src={browserFrame}
                alt="Latest view of the HELIX-controlled browser, including its virtual cursor"
              />
            </section>
          )}
          <div ref={messagesEndRef} />
        </div>
      )}

      {/* ── Confirmation Prompt ────────────────── */}
      {pendingConfirmation && (
        <ConfirmationPrompt
          request={pendingConfirmation}
          onConfirm={() => confirmAction(pendingConfirmation.id)}
          onReject={() => rejectAction(pendingConfirmation.id)}
        />
      )}

      {/* ── Main agent question card (not a permission prompt) ── */}
      {pendingQuestion && (
        <QuestionCard
          question={pendingQuestion}
          onAnswer={(requestId, key, text) => answerQuestion(requestId, key, text)}
        />
      )}

      {/* ── Task Status Strip ─────────────────── */}
      {runningTasks.length > 0 && (
        <TaskStatusBar
          runningCount={runningTasks.length}
          activeDescription={activeTask?.current_action ?? activeTask?.description ?? null}
          activeTask={activeTask}
          activeProgressMessage={activeProgressMessage}
          runningTasks={runningTasks}
          expanded={showTaskSummary}
          onClick={() => setShowTaskSummary(toggleSummaryExpanded)}
          onResume={() => activeTask?.status === 'paused' && resumeTask(activeTask.id)}
          onCancel={() => activeTask && cancelTask(activeTask.id)}
        />
      )}

      {/* ── Input Area ────────────────────────── */}
      <div className="floating-ui__input-area">
        <input ref={fileInputRef} className="floating-ui__file-input" type="file" multiple accept={CHAT_ATTACHMENT_ACCEPT} disabled={isReadingAttachments} onChange={(event) => { void readAttachments(event.target.files); event.currentTarget.value = '' }} />
        {attachments.length > 0 && <div className="floating-ui__attachments" aria-label="Attached files">
          {attachments.map((attachment) => {
            const isImage = attachment.mime_type.startsWith('image/')
            return <button key={`${attachment.name}-${attachment.size}`} type="button" className={`floating-ui__attachment ${isImage ? 'floating-ui__attachment--image' : ''}`} onClick={() => setAttachments((current) => current.filter((item) => item !== attachment))} title="Remove attachment">
              {isImage && <img src={`data:${attachment.mime_type};base64,${attachment.data_base64}`} alt="" />}
              <span>{attachment.name}</span> ×
            </button>
          })}
        </div>}
        {attachmentError && <div className="floating-ui__attachment-error" role="alert">{attachmentError}</div>}
        <div className="floating-ui__input-wrapper">
          {inputText.length > 0 && (
            <div ref={inputHighlightRef} className="floating-ui__input-highlight" aria-hidden="true">
              {inputSegments.map((segment, index) => (
                <span
                  key={`${index}-${segment.value}`}
                  className={segment.className}
                >
                  {segment.value}
                </span>
              ))}
            </div>
          )}
          <textarea
            ref={inputRef}
            className={`floating-ui__input ${inputText.length > 0 ? 'floating-ui__input--highlighted' : ''}`}
            rows={1}
            placeholder={
              agentStatus === 'listening' ? 'Listening...' :
              agentStatus === 'executing' ? 'Task in progress...' :
              'Ask HELIX...'
            }
            value={inputText}
            onChange={(e) => updateInput(e.target.value, e.target.selectionStart ?? e.target.value.length)}
            onScroll={(e) => {
              if (inputHighlightRef.current) {
                inputHighlightRef.current.scrollTop = e.currentTarget.scrollTop
              }
            }}
            onKeyDown={handleKeyDown}
            onPaste={handleInputPaste}
            onDragOver={(event) => event.preventDefault()}
            onDrop={handleInputDrop}
            onClick={(e) => {
              const mention = findActiveMention(e.currentTarget.value, e.currentTarget.selectionStart ?? undefined)
              setActiveMention(mention)
              setSelectedMentionIndex(0)
            }}
            disabled={isLoading || agentStatus === 'listening'}
            spellCheck={false}
            aria-autocomplete="list"
            aria-label="Message HELIX"
            aria-expanded={filteredMentionOptions.length > 0}
            aria-controls="floating-ui-mention-suggestions"
            autoFocus
          />
          {filteredMentionOptions.length > 0 && (
            <div
              id="floating-ui-mention-suggestions"
              className="floating-ui__mention-suggestions"
              role="listbox"
              aria-label={
                activeMention?.trigger === '@'
                  ? 'Skills'
                  : activeMention?.trigger === '/'
                    ? 'Workflows'
                    : 'MCP servers'
              }
            >
              {filteredMentionOptions.map((option, index) => (
                <button
                  key={`${option.trigger}${option.name}`}
                  type="button"
                  role="option"
                  aria-selected={index === selectedMentionIndex}
                  className={`floating-ui__mention-option ${index === selectedMentionIndex ? 'floating-ui__mention-option--selected' : ''}`}
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={() => selectMention(option)}
                >
                  <span className="floating-ui__mention-name">{option.trigger}{option.name}</span>
                  <span className="floating-ui__mention-description">{option.description}</span>
                </button>
              ))}
            </div>
          )}
        </div>

        <button className="icon-btn" type="button" onClick={() => fileInputRef.current?.click()} disabled={isReadingAttachments} title="Attach files or images" aria-label="Attach files or images"><PaperclipIcon /></button>

        {/* Unified Microphone Button (Normal Audio recording & wake-word indicator) */}
        <NormalAudioButton
          onTranscript={(text) => setInputText((prev) => prev ? `${prev} ${text}` : text)}
          disabled={isLoading}
          isVoiceActive={voiceSettingsReady && voiceSettings.voice_enabled}
          isVoiceCapturing={isVoiceCapturing}
          onToggleVoiceActive={() => void saveSettings({ voice_enabled: !voiceSettings.voice_enabled })}
        />

        {/* Live Voice mode button */}
        <button
          type="button"
          className="floating-ui__live-voice-btn"
          onClick={() => {
            setIsLiveVoiceOpen(true)
            void window.helix?.setLiveVoiceMode?.(true)
          }}
          title="Iniciar Helix Live Voice (Llamada telefónica interactiva)"
          aria-label="Helix Live Voice"
        >
          <span className="floating-ui__live-dot" />
          <span>Live</span>
        </button>

        {/* Send button */}
        <button
          className={`send-btn ${inputText.trim() || attachments.length > 0 ? 'send-btn--active' : ''}`}
          onClick={handleSend}
          disabled={(!inputText.trim() && attachments.length === 0) || isLoading || isReadingAttachments}
          aria-label="Send"
        >
          <SendIcon />
        </button>
        {suppressedMode && (
          <button
            className="floating-ui__restore-btn"
            type="button"
            onClick={handleModeToggle}
            title="Return to the full HELIX floating UI"
            aria-label="Return to the full HELIX floating UI"
          >
            <span aria-hidden="true">↗</span>
          </button>
        )}
      </div>

      {/* ── Stop button (when task running) ───── */}
      {runningTasks.length > 0 && (
        <div className="floating-ui__footer">
          <button className="stop-btn" onClick={handleStopTask}>
            ■ Stop
          </button>
        </div>
      )}

      {/* ── Helix Live Voice Fullscreen Experience ───── */}
      <LiveVoice
        isOpen={isLiveVoiceOpen}
        isSuppressed={isLiveVoiceSuppressed}
        onSuppressionChange={setLiveVoiceSuppressed}
        silenceMs={voiceSettings.voice_live_silence_ms ?? 1000}
        onClose={() => {
          setIsLiveVoiceOpen(false)
          setIsLiveVoiceSuppressed(false)
          void window.helix?.setLiveVoiceMode?.(false)
        }}
        onSwitchToChat={() => {
          setIsLiveVoiceOpen(false)
          setIsLiveVoiceSuppressed(false)
          void window.helix?.setLiveVoiceMode?.(false)
        }}
      />
    </div>
  )
}

// ── Icon Components ────────────────────────────────────────────────────────

function GearIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
      <path d="M10 2h4l.5 3a7.5 7.5 0 0 1 1.8 1l2.8-1 2 3.5-2.2 2a7.5 7.5 0 0 1 0 2l2.2 2-2 3.5-2.8-1a7.5 7.5 0 0 1-1.8 1L14 22h-4l-.5-3a7.5 7.5 0 0 1-1.8-1l-2.8 1-2-3.5 2.2-2a7.5 7.5 0 0 1 0-2l-2.2-2 2-3.5 2.8 1a7.5 7.5 0 0 1 1.8-1L10 2Z" />
      <circle cx="12" cy="12" r="3" />
    </svg>
  )
}

function HistoryIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
      <path d="M3 12a9 9 0 1 0 2.64-6.36L3 8" />
      <path d="M3 3v5h5" />
      <path d="M12 7v5l3 2" />
    </svg>
  )
}

function QuitIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <path d="M10 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h5" />
      <path d="M16 17l5-5-5-5" />
      <path d="M21 12H9" />
    </svg>
  )
}

function SendIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
      <line x1="22" y1="2" x2="11" y2="13" />
      <polygon points="22 2 15 22 11 13 2 9 22 2" />
    </svg>
  )
}

function PaperclipIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="m21.4 11.6-8.8 8.8a6 6 0 0 1-8.5-8.5l9.2-9.2a4 4 0 0 1 5.7 5.7l-9.2 9.2a2 2 0 0 1-2.8-2.8l8.5-8.5" />
    </svg>
  )
}
