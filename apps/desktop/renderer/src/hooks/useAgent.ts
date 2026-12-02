import { useState, useEffect, useCallback, useRef } from 'react'
import type {
  AgentMessage, AgentStatus, AgentStatusUpdate, TaskDefinition,
  ConfirmationRequest, FallbackEvent, ProviderStatus, ModelDefinition,
  ProviderID, ModelRequestEvent, AgentLifecycleEvent,
  BrowserProgressEvent, UserQuestion, AgentDirectMessage,
} from '../types/global'
import type { ChatAttachment } from '../types/global'
import { appendAgentMessageForConversation } from './agentMessageStream'
import {
  readConversationHistory,
  saveConversation,
  deleteConversation as deleteStoredConversation,
  type StoredConversation,
} from './conversationHistory'
import { getUserFacingError } from '../lib/userError'

// D-03: durante el streaming cada fragmento reemplaza el último mensaje y antes se reescribía
// todo el histórico (JSON.parse + JSON.stringify + localStorage.setItem) por token, O(histórico)
// por chunk. Se agrupa la escritura en 500 ms, imperceptible para el usuario y suficiente para
// agrupar una ráfaga de chunks. Ese debounce abre una ventana en la que puede haber datos sin
// persistir; se cubre en tres puntos, y ninguno más: (1) el volcado al cambiar de conversación,
// (2) el volcado al desmontar un componente que sí se desmonte, y (3) el flush de
// `pagehide`/`visibilitychange` del efecto de cierre. El caso (2) NO cubre el cierre de la
// aplicación: en producción FloatingUI es la raíz y nunca se desmonta, y al cerrar la ventana el
// renderer termina sin ejecutar los cleanups de React.
const CONVERSATION_PERSIST_DEBOUNCE_MS = 500

interface UseAgentReturn {
  messages: AgentMessage[]
  conversationHistory: StoredConversation[]
  conversationHistoryError: string | null
  conversationId: string
  isLoading: boolean
  tasks: TaskDefinition[]
  agentUpdates: AgentLifecycleEvent[]
  agentMessages: AgentDirectMessage[]
  agentStatus: AgentStatus
  currentModel: string | null
  currentProvider: ProviderID | null
  taskCount: number
  pendingConfirmation: ConfirmationRequest | null
  pendingQuestion: UserQuestion | null
  fallbackEvent: FallbackEvent | null
  browserProgress: BrowserProgressEvent | null
  browserFrame: string | null
  providers: ProviderStatus[]
  models: ModelDefinition[]
  sendMessage: (text: string, attachments?: ChatAttachment[]) => void
  selectConversation: (id: string) => void
  deleteConversation: (id: string) => boolean
  startNewConversation: () => void
  cancelTask: (taskId: string) => void
  pauseTask: (taskId: string) => void
  resumeTask: (taskId: string) => void
  confirmAction: (requestId: string) => void
  rejectAction: (requestId: string) => void
  answerQuestion: (requestId: string, key: string, text?: string) => void
  loadProviders: () => Promise<void>
  loadModels: () => Promise<void>
  loadTasks: () => Promise<void>
  dismissFallback: () => void
}

interface UseAgentOptions {
  persistConversation?: boolean
  onTaskUpdate?: (task: TaskDefinition) => void
}

export function useAgent(options: UseAgentOptions = {}): UseAgentReturn {
  const persistConversation = options.persistConversation ?? false
  const onTaskUpdateRef = useRef(options.onTaskUpdate)
  const seenToolCallIdsRef = useRef(new Set<string>())
  onTaskUpdateRef.current = options.onTaskUpdate
  const [messages, setMessages] = useState<AgentMessage[]>([])
  const [conversationId, setConversationId] = useState<string>(() => crypto.randomUUID())
  const conversationIdRef = useRef(conversationId)
  conversationIdRef.current = conversationId
  const [conversationHistory, setConversationHistory] = useState<StoredConversation[]>([])
  const [conversationHistoryError, setConversationHistoryError] = useState<string | null>(null)
  const [isLoading, setIsLoading] = useState(false)
  const [tasks, setTasks] = useState<TaskDefinition[]>([])
  const [agentUpdates, setAgentUpdates] = useState<AgentLifecycleEvent[]>([])
  const [agentMessages, setAgentMessages] = useState<AgentDirectMessage[]>([])
  const [agentStatus, setAgentStatus] = useState<AgentStatus>('idle')
  const [currentModel, setCurrentModel] = useState<string | null>(null)
  const [currentProvider, setCurrentProvider] = useState<ProviderID | null>(null)
  const [taskCount, setTaskCount] = useState(0)
  const [pendingConfirmation, setPendingConfirmation] = useState<ConfirmationRequest | null>(null)
  const [pendingQuestion, setPendingQuestion] = useState<UserQuestion | null>(null)
  const [fallbackEvent, setFallbackEvent] = useState<FallbackEvent | null>(null)
  const [browserProgress, setBrowserProgress] = useState<BrowserProgressEvent | null>(null)
  const [browserFrame, setBrowserFrame] = useState<string | null>(null)
  const [providers, setProviders] = useState<ProviderStatus[]>([])
  const [models, setModels] = useState<ModelDefinition[]>([])
  const fallbackTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const modelRequestsByTaskRef = useRef<Record<string, ModelRequestEvent[]>>({})
  const persistTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const pendingConversationRef = useRef<{ id: string; messages: AgentMessage[] } | null>(null)

  // Vuelca de inmediato lo que el debounce tenga pendiente. Es síncrono a propósito: se invoca en
  // el cleanup de los efectos (cambio de conversación y desmontaje de un componente que sí se
  // desmonte) y en el cierre de la ventana, donde ya no habrá otra oportunidad de escribir.
  // Es idempotente: la ref se vacía antes de escribir y el temporizador se cancela, así que dos
  // llamadas seguidas no duplican ni corrompen nada (la segunda sale por el `if (!pending)`).
  // Debe seguir siendo estable (deps []): la identidad del callback es la que depende el debounce.
  const flushPendingConversation = useCallback(() => {
    const pending = pendingConversationRef.current
    if (!pending) return
    pendingConversationRef.current = null
    if (persistTimerRef.current) {
      clearTimeout(persistTimerRef.current)
      persistTimerRef.current = null
    }
    try {
      const current = readConversationHistory()
      setConversationHistory(saveConversation(current, pending.id, pending.messages))
    } catch (error) {
      console.error('Failed to save conversation history:', error)
    }
  }, [])

  useEffect(() => {
    if (!persistConversation) return
    try {
      setConversationHistory(readConversationHistory())
    } catch (error) {
      console.error('Failed to load conversation history:', error)
    }
  }, [persistConversation])

  useEffect(() => {
    if (!persistConversation || messages.length === 0) return
    // Se guarda el último estado en la ref en lugar de escribir: el temporizador se reinicia con
    // cada chunk y solo persiste cuando el streaming se queda quieto.
    pendingConversationRef.current = { id: conversationId, messages }
    if (persistTimerRef.current) clearTimeout(persistTimerRef.current)
    persistTimerRef.current = setTimeout(() => {
      persistTimerRef.current = null
      flushPendingConversation()
    }, CONVERSATION_PERSIST_DEBOUNCE_MS)
    // El cleanup solo cancela el temporizador: la ref se conserva para que el volcado de los
    // efectos de abajo no pierda el último estado.
    return () => {
      if (persistTimerRef.current) {
        clearTimeout(persistTimerRef.current)
        persistTimerRef.current = null
      }
    }
  }, [conversationId, messages, persistConversation, flushPendingConversation])

  // Volcado inmediato al cambiar de conversación y al desmontar. Vive en un efecto aparte porque
  // el cleanup del efecto anterior también corre en cada chunk de streaming y escribiría siempre.
  useEffect(() => flushPendingConversation, [conversationId, flushPendingConversation])

  // Cierre de ventana: React no ejecuta cleanups cuando el renderer termina, así que el debounce
  // podría dejar sin guardar el último tramo (o una conversación nueva entera). `pagehide` es el
  // que dispara Chromium al cerrar/navegar; `visibilitychange` a `hidden` se añade porque en
  // Electron la ventana puede pasar a oculta antes del desmontaje. Ambos son seguros de repetir:
  // `flushPendingConversation` vacía la ref y cancela el temporizador antes de escribir.
  useEffect(() => {
    if (!persistConversation) return
    const flushOnHide = () => {
      if (document.visibilityState === 'hidden') flushPendingConversation()
    }
    window.addEventListener('pagehide', flushPendingConversation)
    document.addEventListener('visibilitychange', flushOnHide)
    return () => {
      window.removeEventListener('pagehide', flushPendingConversation)
      document.removeEventListener('visibilitychange', flushOnHide)
    }
  }, [persistConversation, flushPendingConversation])

  const selectConversation = useCallback((id: string) => {
    try {
      const selected = readConversationHistory().find((item) => item.id === id)
      if (!selected) {
        console.error(`Conversation ${id} is not present in local history`)
        return
      }
      setConversationHistory((current) => {
        const refreshed = [selected, ...current.filter((item) => item.id !== id)]
        return refreshed.sort((left, right) => right.updatedAt.localeCompare(left.updatedAt))
      })
      setConversationId(selected.id)
      conversationIdRef.current = selected.id
      setBrowserProgress(null)
      setBrowserFrame(null)
      setMessages(selected.messages)
    } catch (error) {
      console.error('Failed to open conversation:', error)
    }
  }, [])

  const startNewConversation = useCallback(() => {
    const nextConversationId = crypto.randomUUID()
    conversationIdRef.current = nextConversationId
    setConversationId(nextConversationId)
    setBrowserProgress(null)
    setBrowserFrame(null)
    setMessages([])
    setIsLoading(false)
  }, [])

  const deleteConversation = useCallback((id: string): boolean => {
    // Si el debounce aún tenía mensajes de esta conversación, se descartan antes de borrarla: el
    // volcado del cambio de conversación la resucitaría en localStorage.
    if (pendingConversationRef.current?.id === id) {
      pendingConversationRef.current = null
      if (persistTimerRef.current) {
        clearTimeout(persistTimerRef.current)
        persistTimerRef.current = null
      }
    }
    try {
      const persistedHistory = readConversationHistory()
      const nextHistory = deleteStoredConversation(persistedHistory, id)
      setConversationHistory(nextHistory)
      setConversationHistoryError(null)
      return true
    } catch {
      setConversationHistoryError('Could not delete this chat. Your saved history was left unchanged.')
      return false
    }
  }, [])

  useEffect(() => {
    // Subscribe to all agent events
    const cleanups: Array<() => void> = []

    if (!window.helix) {
      console.warn('window.helix not available — are we in Electron?')
      return
    }

    cleanups.push(
      window.helix.onAgentMessage((msg) => {
        if (msg.conversation_id !== conversationIdRef.current) return
        setMessages((prev) => (
          appendAgentMessageForConversation(prev, msg, conversationIdRef.current)
        ))
        if (msg.role === 'user') {
          setIsLoading(true)
        } else if (msg.role === 'assistant' && !msg.streaming) {
          setIsLoading(false)
          setAgentStatus('idle')
        }
      })
    )

    cleanups.push(
      window.helix.onStatusUpdate((update: AgentStatusUpdate) => {
        setAgentStatus(update.status)
        setCurrentModel(update.model)
        setCurrentProvider(update.provider)
        setTaskCount(update.task_count)
        if (update.status !== 'busy' && update.status !== 'executing') {
          setIsLoading(false)
        }
      })
    )

    cleanups.push(
      window.helix.onTaskUpdate((task) => {
        const newToolCalls = (task.execution_summary?.tool_calls ?? []).filter((call) => {
          if (!call.id || seenToolCallIdsRef.current.has(call.id)) return false
          seenToolCallIdsRef.current.add(call.id)
          if (seenToolCallIdsRef.current.size > 1000) {
            const oldestId = seenToolCallIdsRef.current.values().next().value
            if (oldestId) seenToolCallIdsRef.current.delete(oldestId)
          }
          return true
        })
        onTaskUpdateRef.current?.({
          ...task,
          execution_summary: {
            ...task.execution_summary,
            tool_calls: newToolCalls,
          },
        })
        setTasks((prev) => {
          const idx = prev.findIndex((t) => t.id === task.id)
          const mergedTask = {
            ...task,
            model_requests: modelRequestsByTaskRef.current[task.id] ?? task.model_requests ?? [],
          }
          if (idx === -1) return [...prev, mergedTask]
          const updated = [...prev]
          updated[idx] = mergedTask
          return updated
        })
      })
    )

    cleanups.push(
      window.helix.onAgentUpdate((event) => {
        setAgentUpdates((current) => {
          const index = current.findIndex((item) => item.agent_id === event.agent_id)
          if (index === -1) return [...current, event]
          const next = [...current]
          next[index] = { ...next[index], ...event }
          return next
        })
      })
    )

    cleanups.push(
      window.helix.onModelRequest((request) => {
        const requests = modelRequestsByTaskRef.current[request.task_id] ?? []
        const index = requests.findIndex((item) => item.request_id === request.request_id)
        const nextRequests = [...requests]
        if (index === -1) nextRequests.push(request)
        else {
          const current = nextRequests[index]
          const rank = { attempting: 0, succeeded: 1, failed: 1 }
          nextRequests[index] = rank[request.status] >= rank[current.status]
            ? { ...current, ...request }
            : current
        }
        modelRequestsByTaskRef.current = {
          ...modelRequestsByTaskRef.current,
          [request.task_id]: nextRequests,
        }
        setTasks((prev) => prev.map((task) => {
          if (task.id !== request.task_id) return task
          return { ...task, model_requests: nextRequests }
        }))
      })
    )

    cleanups.push(
      window.helix.onConfirmationRequest((req) => {
        setPendingConfirmation(req)
      })
    )

    cleanups.push(
      window.helix.onConfirmationResolved(({ request_id: requestId }) => {
        setPendingConfirmation((current) => (
          current?.id === requestId ? null : current
        ))
      })
    )

    cleanups.push(
      window.helix.onUserQuestion((question) => {
        setPendingQuestion(question)
      })
    )

    cleanups.push(
      window.helix.onUserQuestionResolved(({ request_id: requestId }) => {
        setPendingQuestion((current) => (
          current?.id === requestId ? null : current
        ))
      })
    )

    cleanups.push(
      window.helix.onSubagentDirectMessage((message) => {
        setAgentMessages((current) => [...current.slice(-99), message])
      })
    )

    cleanups.push(
      window.helix.onFallbackEvent((event) => {
        setFallbackEvent(event)
        // El aviso caduca 5 s después de RECIBIRSE, no de montarse. El temporizador vive en este
        // hook porque es el dueño del estado: useAgent también lo usan Toolbox y TaskManager, que
        // no renderizan la barra, y así el descarte no depende de que un componente esté montado.
        // Reiniciarlo aquí garantiza que un evento nuevo se vea sus 5 s completos aunque el
        // anterior siguiera visible.
        if (fallbackTimerRef.current) clearTimeout(fallbackTimerRef.current)
        fallbackTimerRef.current = setTimeout(() => setFallbackEvent(null), 5000)
      })
    )

    cleanups.push(
      window.helix.onBrowserProgress((event) => {
        if (
          event.conversation_id !== conversationIdRef.current
          || typeof event.action !== 'string'
          || !['running', 'completed', 'failed'].includes(event.status)
        ) return
        setBrowserProgress(event)
      })
    )

    cleanups.push(
      window.helix.onBrowserFrame((event) => {
        if (
          event.conversation_id !== conversationIdRef.current
          || event.mime_type !== 'image/jpeg'
          || typeof event.image_base64 !== 'string'
          || event.image_base64.length > 750_000
          || !/^[A-Za-z0-9+/]+={0,2}$/.test(event.image_base64)
        ) return
        setBrowserFrame(`data:${event.mime_type};base64,${event.image_base64}`)
      })
    )

    cleanups.push(
      window.helix.onError((err) => {
        console.error('[useAgent] Agent error:', err)
        if (
          err.source === 'camera'
          || err.source === 'microphone'
          || err.source === 'agent_connection'
        ) {
          const fallback = err.source === 'camera'
            ? 'No se pudo acceder a la cámara. Revisa los permisos e inténtalo de nuevo.'
            : err.source === 'microphone'
              ? 'No se pudo acceder al micrófono. Revisa los permisos e inténtalo de nuevo.'
              : 'No se pudo conectar con HELIX. Comprueba la conexión e inténtalo de nuevo.'
          setMessages((previous) => [
            ...previous,
            {
              role: 'assistant',
              content: getUserFacingError(err.message, fallback),
              timestamp: new Date().toISOString(),
            },
          ])
        }
        setIsLoading(false)
        setAgentStatus('error')
      })
    )

    // Initial data load
    loadProviders()
    loadTasks()

    return () => {
      cleanups.forEach((fn) => fn())
      if (fallbackTimerRef.current) clearTimeout(fallbackTimerRef.current)
    }
  }, [])

  const sendMessage = useCallback((text: string, attachments: ChatAttachment[] = []) => {
    if (!text.trim() && attachments.length === 0) return
    setBrowserProgress(null)
    setBrowserFrame(null)
    const attachmentSummary = attachments.length
      ? `\n\nAdjuntos: ${attachments.map((item) => item.name).join(', ')}`
      : ''
    const userMessage: AgentMessage = {
      role: 'user',
      content: `${text}${attachmentSummary}`,
      attachments,
      timestamp: new Date().toISOString()
    }
    setMessages((prev) => [...prev, userMessage])
    setIsLoading(true)
    const conversationHistory = messages.reduce<
      Array<{ role: 'user' | 'assistant'; content: string }>
    >((history, message) => {
      if (message.role === 'user' || message.role === 'assistant') {
        history.push({ role: message.role, content: message.content })
      }
      return history
    }, [])
    conversationHistory.push({ role: 'user', content: `${text}${attachmentSummary}` })
    void window.helix.sendMessage({
      text,
      conversation_id: conversationId,
      conversation_history: conversationHistory,
      attachments,
    }).catch((error: unknown) => {
      console.error('[useAgent] Could not deliver message to the agent:', error)
      setIsLoading(false)
      setAgentStatus('error')
      setMessages((previous) => [
        ...previous,
        {
          role: 'assistant',
          content: 'HELIX could not deliver this message to the agent. Check the connection and try again.',
          timestamp: new Date().toISOString(),
        },
      ])
    })
  }, [messages, conversationId])

  const cancelTask = useCallback((taskId: string) => {
    window.helix?.cancelTask(taskId)
  }, [])

  const pauseTask = useCallback((taskId: string) => {
    window.helix?.pauseTask(taskId)
  }, [])

  const resumeTask = useCallback((taskId: string) => {
    window.helix?.resumeTask(taskId)
  }, [])

  const confirmAction = useCallback((requestId: string) => {
    window.helix?.confirmAction(requestId)
    setPendingConfirmation(null)
  }, [])

  const rejectAction = useCallback((requestId: string) => {
    window.helix?.rejectAction(requestId)
    setPendingConfirmation(null)
  }, [])

  const answerQuestion = useCallback((requestId: string, key: string, text?: string) => {
    window.helix?.answerUserQuestion(requestId, key, text)
    setPendingQuestion(null)
  }, [])

  const loadProviders = useCallback(async () => {
    try {
      const result = await window.helix?.getProviders()
      if (result) setProviders(result as ProviderStatus[])
    } catch (err) {
      console.error('Failed to load providers:', err)
    }
  }, [])

  const loadModels = useCallback(async () => {
    try {
      const result = await window.helix?.getModels()
      if (result) setModels(result as ModelDefinition[])
    } catch (err) {
      console.error('Failed to load models:', err)
    }
  }, [])

  const loadTasks = useCallback(async () => {
    try {
      const result = await window.helix?.getTasks()
      if (result) {
        const loadedTasks = result as TaskDefinition[]
        for (const task of loadedTasks) {
          for (const call of task.execution_summary?.tool_calls ?? []) {
            if (call.id) seenToolCallIdsRef.current.add(call.id)
          }
        }
        setTasks(loadedTasks)
      }
    } catch (err) {
      console.error('Failed to load tasks:', err)
    }
  }, [])

  const dismissFallback = useCallback(() => {
    setFallbackEvent(null)
    if (fallbackTimerRef.current) clearTimeout(fallbackTimerRef.current)
  }, [])

  return {
    messages, conversationHistory, conversationHistoryError, conversationId, isLoading, tasks, agentUpdates, agentMessages, agentStatus, currentModel, currentProvider,
    taskCount, pendingConfirmation, pendingQuestion, fallbackEvent, browserProgress, browserFrame, providers, models,
    sendMessage, selectConversation, deleteConversation, startNewConversation, cancelTask, pauseTask, resumeTask, confirmAction, rejectAction, answerQuestion,
    loadProviders, loadModels, loadTasks, dismissFallback
  }
}
