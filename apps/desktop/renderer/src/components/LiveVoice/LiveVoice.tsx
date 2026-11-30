import React, { useEffect, useState } from 'react'
import { useVoiceSession, VoiceState } from '../../hooks/useVoiceSession'
import { HelixNucleus, NUCLEUS_TYPES, NUCLEUS_COLOR_SCHEMES, NUCLEUS_META, type NucleusType, type NucleusColorScheme } from './HelixNucleus'
import { HelixLogo } from '../HelixLogo/HelixLogo'
import type { AgentGroup, AgentProfile } from '../../types/global'
import './LiveVoice.css'

/** Assign a deterministic nucleus type per agent index in collaborative mode */
const COLLAB_NUCLEI: NucleusType[] = [
  'pulsar', 'crystal', 'plasma', 'mandala', 'torus',
  'quantum', 'atom', 'supernova', 'neural', 'wormhole',
]
/** Assign a deterministic color scheme per agent index */
const COLLAB_SCHEMES: NucleusColorScheme[] = [
  'ice', 'violet', 'emerald', 'gold', 'rose',
  'neon', 'fire', 'storm', 'aurora', 'default',
]

interface LiveVoiceProps {
  isOpen: boolean
  isSuppressed: boolean
  onSuppressionChange: (suppressed: boolean) => void | Promise<void>
  silenceMs: number
  onClose: () => void
  onSwitchToChat?: (conversationId?: string) => void
}

function getStateLabel(state: VoiceState): string {
  switch (state) {
    case 'INITIALIZING':
      return 'Conectando con Helix...'
    case 'LISTENING':
      return 'Escuchando tu voz...'
    case 'PROCESSING':
      return 'Comprendiendo audio...'
    case 'THINKING':
      return 'Helix está preparando la respuesta...'
    case 'SPEAKING':
      return 'Helix está hablando'
    case 'AWAITING_CONFIRMATION':
      return 'Esperando tu confirmación'
    case 'INTERRUPTED':
      return 'Interrumpido · Escuchando...'
    case 'MUTED':
      return 'Micrófono silenciado'
    case 'ERROR':
      return 'Error de audio local'
    case 'STOPPING':
      return 'Finalizando sesión...'
    default:
      return 'En espera'
  }
}

export const LiveVoice: React.FC<LiveVoiceProps> = ({
  isOpen,
  isSuppressed,
  onSuppressionChange,
  silenceMs,
  onClose,
  onSwitchToChat,
}) => {
  const {
    sessionId,
    conversationId,
    state,
    isMuted,
    audioLevel,
    transcript,
    lastUserSpeech,
    lastAssistantSpeech,
    activeSpeaker,
    messages,
    pendingConfirmation,
    pendingQuestion,
    error,
    startSession,
    stopSession,
    toggleMute,
    interrupt,
    confirmAction,
    answerQuestion,
  } = useVoiceSession({ silenceMs })

  const [hasStarted, setHasStarted] = useState(false)
  const [nucleusSize, setNucleusSize] = useState(400)
  const [nucleusType, setNucleusType] = useState<NucleusType>('stellar')
  const [colorScheme, setColorScheme] = useState<NucleusColorScheme>('default')
  const [nucleusPickerOpen, setNucleusPickerOpen] = useState(false)
  const [collaborationOpen, setCollaborationOpen] = useState(false)
  const [collaborationProfiles, setCollaborationProfiles] = useState<AgentProfile[]>([])
  const [collaborationGroups, setCollaborationGroups] = useState<AgentGroup[]>([])
  const [selectedParticipants, setSelectedParticipants] = useState<string[]>([])
  const [selectedGroup, setSelectedGroup] = useState<string>('')
  const [collaborationStatus, setCollaborationStatus] = useState<string | null>(null)
  const [collaborationMembers, setCollaborationMembers] = useState<Array<{ id: string; name: string; color: string; role: string }>>([])
  const [selectedSpeakerId, setSelectedSpeakerId] = useState('helix')
  // Whether the selected speaker target is "direct" (bypasses orchestration routing)
  const [directMode, setDirectMode] = useState(false)

  // The same overlay works in the compact 420x640 floating window and in the
  // expanded 920x720 Live Voice window, so the nucleus has to follow the
  // available space instead of assuming a fixed size.
  useEffect(() => {
    if (!isOpen) return

    const updateSize = () => {
      if (isSuppressed) {
        setNucleusSize(
          Math.max(100, Math.min(284, window.innerWidth - 16, window.innerHeight - 16)),
        )
        return
      }
      const verticalChrome = pendingConfirmation ? 350 : 320
      const available = Math.max(180, window.innerHeight - verticalChrome)
      setNucleusSize(Math.round(Math.min(460, window.innerWidth - 64, available)))
    }

    updateSize()
    window.addEventListener('resize', updateSize)
    return () => window.removeEventListener('resize', updateSize)
  }, [isOpen, isSuppressed, pendingConfirmation])

  // Start live session when opened
  useEffect(() => {
    if (isOpen && !hasStarted) {
      setHasStarted(true)
      void startSession('live')
    } else if (!isOpen && hasStarted) {
      setHasStarted(false)
      void stopSession()
    }
  }, [isOpen, hasStarted, startSession, stopSession])

  // Clean exit and switch back to text chat seamlessly
  const handleExitToChat = async () => {
    await stopSession()
    onClose()
    onSwitchToChat?.(conversationId || undefined)
  }

  const handleEndCall = async () => {
    await stopSession()
    onClose()
  }

  const openCollaborationPicker = async () => {
    const [profiles, groups] = await Promise.all([
      window.helix?.getSubagentProfiles?.() ?? Promise.resolve([]),
      window.helix?.getSubagentGroups?.() ?? Promise.resolve([]),
    ])
    setCollaborationProfiles(profiles.slice(0, 50))
    setCollaborationGroups(groups)
    setCollaborationOpen(true)
  }

  const toggleParticipant = (profileId: string) => {
    setSelectedParticipants((current) => current.includes(profileId)
      ? current.filter((id) => id !== profileId)
      : current.length >= 5 ? current : [...current, profileId])
    setSelectedGroup('')
  }

  const startCollaboration = async () => {
    if (!selectedGroup && selectedParticipants.length === 0) return
    try {
      const memberIds = selectedGroup
        ? (collaborationGroups.find((group) => group.group_id === selectedGroup)?.members || []).slice(0, 5)
        : selectedParticipants.slice(0, 5)
      if (memberIds.length === 0) throw new Error('Selecciona al menos un agente.')
      setCollaborationMembers(collaborationProfiles
        .filter((profile) => memberIds.includes(profile.profile_id))
        .map((profile) => ({ id: profile.profile_id, name: profile.name, color: profile.color, role: profile.role })))
      const accepted = await window.helix?.voiceSend?.({
        type: 'VOICE_COLLABORATION_START',
        payload: { session_id: sessionId, profile_ids: memberIds },
      })
      if (!accepted) throw new Error('La sesión de Live Audio no aceptó la selección.')
      setCollaborationStatus(memberIds.length === 1
        ? 'Chat privado activo · agente seleccionado'
        : `Colaboración efímera activa · ${memberIds.length} agentes`)
      setCollaborationOpen(false)
    } catch (error) {
      setCollaborationStatus(error instanceof Error ? error.message : 'No se pudo iniciar el equipo.')
    }
  }

  const selectSpeaker = async (speakerId: string, isDirect = false) => {
    setSelectedSpeakerId(speakerId)
    setDirectMode(isDirect)
    await window.helix?.voiceSend?.({
      type: 'VOICE_CONFIG',
      payload: {
        session_id: sessionId,
        target_agent_id: speakerId,
        // direct_only: true means the message goes straight to that agent
        // without being re-routed by the orchestrator to others.
        direct_only: isDirect,
      },
    })
  }

  if (!isOpen) return null

  return (
    <div
      className={`live-voice-overlay${isSuppressed ? ' live-voice-overlay--suppressed' : ''}`}
      role="dialog"
      aria-modal="true"
    >
      {/* ── Top Header ────────────────────────────────────────── */}
      <header className="live-voice-header">
        <div className="live-voice-brand">
          <HelixLogo size="sm" showText={true} />
          <div className="live-voice-mode-badge">
            <span className={`live-voice-status-dot ${state.toLowerCase()}`} />
            <span>Live Voice</span>
          </div>
        </div>

        <div className="live-voice-header-actions">
          <button
            type="button"
            className="live-voice-suppress-btn"
            onClick={() => void onSuppressionChange(true)}
            title="Mostrar solo el núcleo"
            aria-label="Mostrar solo el núcleo"
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8">
              <circle cx="12" cy="12" r="8" />
              <circle cx="12" cy="12" r="2" />
            </svg>
          </button>
          <button
            type="button"
            className="live-voice-nucleus-btn"
            onClick={() => setNucleusPickerOpen((v) => !v)}
            title="Cambiar tipo de núcleo"
          >
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
              <circle cx="12" cy="12" r="3" /><path d="M12 1v2M12 21v2M4.22 4.22l1.42 1.42M18.36 18.36l1.42 1.42M1 12h2M21 12h2M4.22 19.78l1.42-1.42M18.36 5.64l1.42-1.42" />
            </svg>
            <span>Núcleo</span>
          </button>
          <button
            type="button"
            className="live-voice-collab-btn"
            onClick={() => void openCollaborationPicker()}
            title="Activar modo de colaboración"
          >
            <span>◉</span>
            <span>Colaborar</span>
          </button>
          <button
            type="button"
            className="live-voice-switch-btn"
            onClick={handleExitToChat}
            title="Continuar esta conversación mediante texto en el chat"
          >
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
              <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
            </svg>
            <span>Continuar en chat</span>
          </button>
          <button
            type="button"
            className="live-voice-close-icon-btn"
            onClick={handleEndCall}
            title="Cerrar llamada"
            aria-label="Cerrar llamada"
          >
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
              <line x1="18" y1="6" x2="6" y2="18" />
              <line x1="6" y1="6" x2="18" y2="18" />
            </svg>
          </button>
        </div>
      </header>

      {nucleusPickerOpen && (
        <section className="live-voice-nucleus-picker" aria-label="Seleccionar tipo de núcleo">
          <div className="live-voice-nucleus-picker__header">
            <strong>Núcleo visual</strong>
            <button type="button" onClick={() => setNucleusPickerOpen(false)} aria-label="Cerrar">×</button>
          </div>
          <div className="live-voice-nucleus-picker__schemes">
            <span className="live-voice-nucleus-picker__label">Color</span>
            {NUCLEUS_COLOR_SCHEMES.map((scheme) => (
              <button
                key={scheme}
                type="button"
                className={`live-voice-scheme-chip${colorScheme === scheme ? ' is-active' : ''}`}
                onClick={() => setColorScheme(scheme)}
              >
                {scheme}
              </button>
            ))}
          </div>
          <div className="live-voice-nucleus-picker__grid">
            {NUCLEUS_TYPES.map((type) => (
              <button
                key={type}
                type="button"
                className={`live-voice-nucleus-chip${nucleusType === type ? ' is-active' : ''}`}
                onClick={() => { setNucleusType(type); setNucleusPickerOpen(false) }}
                title={NUCLEUS_META[type].description}
              >
                <div className="live-voice-nucleus-chip__preview">
                  <HelixNucleus
                    state="IDLE"
                    audioLevel={0.1}
                    size={56}
                    nucleusType={type}
                    colorScheme={colorScheme}
                  />
                </div>
                <span>{NUCLEUS_META[type].label}</span>
              </button>
            ))}
          </div>
        </section>
      )}

      {collaborationOpen && (
        <section className="live-voice-collab-picker" aria-label="Seleccionar equipo de colaboración">
          <div className="live-voice-collab-picker__header">
            <strong>Modo colaboración</strong>
            <button type="button" onClick={() => setCollaborationOpen(false)} aria-label="Cerrar selección">×</button>
          </div>
          <p>Elige un grupo existente o hasta 5 agentes. HELIX seguirá moderando los turnos.</p>
          {collaborationGroups.length > 0 && (
            <label className="live-voice-collab-option">
              <span>Grupo existente</span>
              <select value={selectedGroup} onChange={(event) => { setSelectedGroup(event.target.value); setSelectedParticipants([]) }}>
                <option value="">Seleccionar grupo…</option>
                {collaborationGroups.map((group) => <option key={group.group_id} value={group.group_id}>{group.name}</option>)}
              </select>
            </label>
          )}
          <div className="live-voice-collab-list">
            {collaborationProfiles.map((profile) => (
              <button
                type="button"
                key={profile.profile_id}
                className={`live-voice-collab-agent${selectedParticipants.includes(profile.profile_id) ? ' is-selected' : ''}`}
                onClick={() => toggleParticipant(profile.profile_id)}
                disabled={Boolean(selectedGroup)}
              >
                <span className="live-voice-collab-agent__dot" style={{ background: profile.color }} />
                <span>{profile.name}</span>
                <small>{profile.role}</small>
              </button>
            ))}
          </div>
          <button type="button" className="live-voice-collab-start" onClick={() => void startCollaboration()} disabled={!selectedGroup && selectedParticipants.length === 0}>Iniciar equipo</button>
        </section>
      )}

      {/* ── Center Stage: 3D Energetic Nucleus ─────────────────── */}
      <main className="live-voice-stage">
        <div className="live-voice-state-label">
          <span className={`live-voice-state-pulse ${state.toLowerCase()}`} />
          <span>{getStateLabel(state)}</span>
        </div>

        {collaborationStatus && collaborationMembers.length > 0 ? (
          // ── suppressed bubble: in suppressed mode show a compact overview ──
          isSuppressed ? (
            <div
              className="live-voice-nucleus"
              style={{ ['--speaker-color' as string]: activeSpeaker?.color || '#ee6018' }}
              onDoubleClick={() => void onSuppressionChange(false)}
            >
              <HelixNucleus state={state} audioLevel={audioLevel} size={nucleusSize} accentColor={activeSpeaker?.color} nucleusType={nucleusType} colorScheme={colorScheme} />
            </div>
          ) : (
          <div className="live-voice-meet-layout">
            <div className="live-voice-meet-grid" role="group" aria-label="Participantes de la colaboración">
              {/* ── User card ───────────────────────────────── */}
              <div className={`live-voice-meet-card live-voice-meet-card--user${state === 'LISTENING' && !isMuted && audioLevel > 0.08 ? ' is-speaking' : ''}`}>
                <div className="live-voice-meet-card__nucleus">
                  <HelixNucleus
                    state={state === 'LISTENING' && !isMuted ? 'LISTENING' : 'IDLE'}
                    audioLevel={state === 'LISTENING' && !isMuted ? audioLevel : 0}
                    size={Math.min(180, nucleusSize * 0.44)}
                    nucleusType="resonance"
                    colorScheme="emerald"
                  />
                </div>
                <strong>Tú</strong>
                <small>{isMuted ? 'Silenciado' : 'En llamada'}</small>
              </div>

              {/* ── HELIX orchestrator card ─────────────────── */}
              <button
                type="button"
                onClick={() => void selectSpeaker('helix', false)}
                onDoubleClick={() => void selectSpeaker('helix', true)}
                className={`live-voice-meet-card live-voice-meet-card--helix${activeSpeaker?.id === 'helix' ? ' is-speaking' : ''}${selectedSpeakerId === 'helix' ? ' is-selected' : ''}${selectedSpeakerId === 'helix' && directMode ? ' is-direct' : ''}`}
                title={selectedSpeakerId === 'helix' && directMode ? 'Chat directo con HELIX (doble clic para volver a orquestar)' : 'Clic: hablar a través de HELIX · Doble clic: chat directo sin orquestación'}
              >
                <div className="live-voice-meet-card__nucleus">
                  <HelixNucleus
                    state={activeSpeaker?.id === 'helix'
                      ? (state === 'SPEAKING' ? 'SPEAKING' : state === 'LISTENING' ? 'LISTENING' : state)
                      : 'IDLE'}
                    audioLevel={activeSpeaker?.id === 'helix' ? audioLevel : 0}
                    size={Math.min(180, nucleusSize * 0.44)}
                    nucleusType={nucleusType}
                    colorScheme={colorScheme}
                    accentColor="#ee6018"
                  />
                </div>
                <strong>HELIX</strong>
                <small>{selectedSpeakerId === 'helix' && directMode ? '⚡ Directo' : 'Orquestador'}</small>
              </button>

              {/* ── Collaboration member cards ───────────────── */}
              {collaborationMembers.map((member, memberIdx) => {
                const isSpeaking = activeSpeaker?.id === member.id
                const isListening = state === 'LISTENING' && selectedSpeakerId === member.id
                const memberNucleus = COLLAB_NUCLEI[memberIdx % COLLAB_NUCLEI.length]
                const memberScheme = COLLAB_SCHEMES[memberIdx % COLLAB_SCHEMES.length]
                const isSelectedDirect = selectedSpeakerId === member.id && directMode
                return (
                  <button
                    type="button"
                    key={member.id}
                    onClick={() => void selectSpeaker(member.id, false)}
                    onDoubleClick={() => void selectSpeaker(member.id, true)}
                    className={`live-voice-meet-card${isSpeaking ? ' is-speaking' : ''}${isListening ? ' is-listening' : ''}${selectedSpeakerId === member.id ? ' is-selected' : ''}${isSelectedDirect ? ' is-direct' : ''}`}
                    style={{ ['--speaker-color' as string]: member.color }}
                    title={isSelectedDirect ? `Chat directo con ${member.name} · Doble clic para volver a orquestar` : `Clic: hablar con ${member.name} · Doble clic: chat directo sin orquestación`}
                  >
                    <div className="live-voice-meet-card__nucleus">
                      <HelixNucleus
                        state={isSpeaking
                          ? 'SPEAKING'
                          : isListening
                            ? 'LISTENING'
                            : 'IDLE'}
                        audioLevel={isSpeaking ? audioLevel : isListening ? audioLevel * 0.6 : 0}
                        size={Math.min(180, nucleusSize * 0.44)}
                        nucleusType={memberNucleus}
                        colorScheme={memberScheme}
                        accentColor={member.color}
                      />
                    </div>
                    <strong>{member.name}</strong>
                    <small>{isSelectedDirect ? '⚡ Directo' : member.role}</small>
                  </button>
                )
              })}
            </div>

            {messages.length > 0 && (
              <aside className="live-voice-meet-feed" aria-label="Diálogo en tiempo real de la llamada">
                {messages.slice(-8).map((item) => {
                  const isUser = item.role === 'user'
                  const kind = item.utteranceKind ?? 'response'
                  const kindLabel = isUser
                    ? 'Tú'
                    : kind === 'cross_agent'
                      ? `${item.speakerName ?? 'Agente'} → ${item.targetAgentName ?? item.targetAgentId ?? 'Equipo'}`
                      : kind === 'failure_report'
                        ? 'Reporte de fallo'
                        : kind === 'question'
                          ? 'Pregunta'
                          : kind === 'task_update'
                            ? 'Ejecución'
                            : 'Respuesta'
                  return (
                    <div
                      key={item.id}
                      className={`live-voice-meet-turn live-voice-meet-turn--${isUser ? 'user' : kind}`}
                      style={!isUser && item.speakerColor ? { ['--speaker-color' as string]: item.speakerColor } : undefined}
                    >
                      <div className="live-voice-meet-turn__meta">
                        <strong>{isUser ? 'Tú' : (item.speakerName || 'HELIX')}</strong>
                        <span className="live-voice-meet-turn__badge">{kindLabel}</span>
                      </div>
                      <p>{item.text}</p>
                    </div>
                  )
                })}
              </aside>
            )}
          </div>
          )
        ) : (
          <div
            className="live-voice-nucleus"
          style={{ ['--speaker-color' as string]: activeSpeaker?.color || '#ee6018' }}
            onDoubleClick={
              isSuppressed ? () => void onSuppressionChange(false) : undefined
            }
          >
          <HelixNucleus state={state} audioLevel={audioLevel} size={nucleusSize} accentColor={activeSpeaker?.color} nucleusType={nucleusType} colorScheme={colorScheme} />
          </div>
        )}

        {activeSpeaker && (
          <div className="live-voice-speaker-strip" style={{ ['--speaker-color' as string]: activeSpeaker.color }}>
            <span className="live-voice-speaker-dot" />
            <strong>{activeSpeaker.name}</strong>
            {activeSpeaker.role && <span>{activeSpeaker.role}</span>}
            <small>turno activo</small>
          </div>
        )}
        {collaborationStatus && (
          <div className="live-voice-collab-status" role="status">{collaborationStatus}</div>
        )}

        {error && (
          <div className="live-voice-error-banner">
            {error}
          </div>
        )}
      </main>

      {/* ── Universal Confirmation Card ───────────────────────── */}
      {pendingConfirmation && (
        <section className="live-voice-confirmation-card" aria-live="polite">
          <div className="live-voice-confirmation-title">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
              <path d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z" />
            </svg>
            <span>Confirmación requerida</span>
          </div>

          <div className="live-voice-confirmation-speech">
            {pendingConfirmation.speechText || `¿Quieres autorizar la acción "${pendingConfirmation.action}"?`}
          </div>

          {pendingConfirmation.whatWillChange && (
            <div className="live-voice-confirmation-details">
              <strong>Cambio propuesto:</strong> {pendingConfirmation.whatWillChange}
            </div>
          )}

          <div className="live-voice-confirmation-actions">
            <span className="live-voice-voice-hint">
              Puedes responder con naturalidad; te escucharé si quieres continuar o cancelar
            </span>
            <button
              type="button"
              className="live-voice-confirm-btn reject"
              onClick={() => void confirmAction('reject')}
            >
              Cancelar
            </button>
            <button
              type="button"
              className="live-voice-confirm-btn approve"
              onClick={() => void confirmAction('approve')}
            >
              Aprobar acción
            </button>
          </div>
        </section>
      )}

      {pendingQuestion && (
        <section className="live-voice-confirmation-card" aria-live="polite">
          <div className="live-voice-confirmation-title">Decisión requerida</div>
          <div className="live-voice-confirmation-speech">{pendingQuestion.question}</div>
          <div className="live-voice-confirmation-actions">
            {pendingQuestion.options.filter((option) => !option.freeText).map((option) => (
              <button key={option.key} type="button" onClick={() => void answerQuestion(option.key, option.label)}>
                {option.key.toUpperCase()}. {option.label}
              </button>
            ))}
          </div>
        </section>
      )}

      {/* ── Subtitles / Live Transcript Area ──────────────────── */}
      {!pendingConfirmation && !pendingQuestion && (
        <section className="live-voice-transcript-container" aria-live="polite">
          {transcript ? (
            <div className="live-voice-user-transcript">
              “{transcript}”
            </div>
          ) : state === 'SPEAKING' && lastAssistantSpeech ? (
            <div className="live-voice-assistant-speech">
              {lastAssistantSpeech}
            </div>
          ) : lastUserSpeech ? (
            <div className="live-voice-user-transcript">
              “{lastUserSpeech}”
            </div>
          ) : (
            <div className="live-voice-placeholder-text">
              Habla con naturalidad; puedes continuar, cambiar de tema o interrumpir mientras Helix responde.
            </div>
          )}
        </section>
      )}

      {/* ── Bottom Call Controls ──────────────────────────────── */}
      <footer className="live-voice-controls">
        {/* Mute Button */}
        <button
          type="button"
          className={`live-voice-control-btn ${isMuted ? 'active-mute' : ''}`}
          onClick={toggleMute}
          title={isMuted ? 'Activar micrófono' : 'Silenciar micrófono'}
        >
          {isMuted ? (
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
              <line x1="1" y1="1" x2="23" y2="23" />
              <path d="M9 9v3a3 3 0 0 0 5.12 2.12M15 9.34V4a3 3 0 0 0-5.94-.6" />
              <path d="M17 16.95A7 7 0 0 1 5 12v-2m14 0v2a7 7 0 0 1-.11 1.23" />
              <line x1="12" y1="19" x2="12" y2="23" />
              <line x1="8" y1="23" x2="16" y2="23" />
            </svg>
          ) : (
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
              <path d="M12 1a3 3 0 0 0-3 3v8a3 3 0 0 0 6 0V4a3 3 0 0 0-3-3z" />
              <path d="M19 10v2a7 7 0 0 1-14 0v-2" />
              <line x1="12" y1="19" x2="12" y2="23" />
              <line x1="8" y1="23" x2="16" y2="23" />
            </svg>
          )}
          <span className="live-voice-btn-label">{isMuted ? 'Silenciado' : 'Mute'}</span>
        </button>

        {/* Interrupt / Barge-in Button (Active when Helix is speaking) */}
        {['SPEAKING', 'THINKING', 'PROCESSING'].includes(state) && (
          <button
            type="button"
            className="live-voice-control-btn interrupt"
            onClick={interrupt}
            title="Interrumpir y hablar"
            aria-label="Interrumpir y hablar"
          >
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
              <rect x="6" y="4" width="4" height="16" />
              <rect x="14" y="4" width="4" height="16" />
            </svg>
            <span className="live-voice-btn-label">Interrumpir</span>
          </button>
        )}

        {/* End Session Button */}
        <button
          type="button"
          className="live-voice-control-btn end-call"
          onClick={handleEndCall}
          title="Finalizar llamada de voz"
        >
          <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2">
            <path d="M10.68 13.31a16 16 0 0 0 3.41 2.6l1.27-1.27a2 2 0 0 1 2.11-.45 12.84 12.84 0 0 0 2.81.7 2 2 0 0 1 1.72 2v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.42 19.42 0 0 1-6-6 19.8 19.8 0 0 1-3.12-8.68A2 2 0 0 1 4 2h3a2 2 0 0 1 2 1.72 12.84 12.84 0 0 0 .7 2.81 2 2 0 0 1-.45 2.11L7.98 9.91" transform="rotate(135 12 12)" />
          </svg>
          <span className="live-voice-btn-label">Finalizar</span>
        </button>
      </footer>
    </div>
  )
}
