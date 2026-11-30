import React, { useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import rehypeHighlight from 'rehype-highlight'
import type { AgentLifecycleEvent, AgentMessage } from '../../types/global'
import { skillMentionPlugin, workflowMentionPlugin } from './skillMentions'
import { SubagentAvatar } from '../AgentPanel/SubagentAvatar'
import './MessageBubble.css'

interface Props {
  message: AgentMessage
  skillNames?: readonly string[]
  workflowIds?: readonly string[]
  agentUpdates?: readonly AgentLifecycleEvent[]
}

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

export function extractRawText(node: React.ReactNode): string {
  if (typeof node === 'string') return node
  if (typeof node === 'number') return String(node)
  if (!node) return ''
  if (Array.isArray(node)) return node.map(extractRawText).join('')
  if (React.isValidElement(node) && node.props && 'children' in (node.props as { children?: React.ReactNode })) {
    return extractRawText((node.props as { children?: React.ReactNode }).children)
  }
  return ''
}

interface CodeBlockCardProps {
  language: string
  rawCode: string
  children: React.ReactNode
}

export function CodeBlockCard({ language, rawCode, children }: CodeBlockCardProps) {
  const [copied, setCopied] = useState(false)
  const [isRunning, setIsRunning] = useState(false)
  const [sandboxResult, setSandboxResult] = useState<{
    exitCode: number
    stdout: string
    stderr: string
    durationMs: number
    timedOut: boolean
    error?: string
  } | null>(null)
  const [showResult, setShowResult] = useState(false)

  const lang = (language || '').toLowerCase().trim()
  const isHtmlPreviewable =
    ['html', 'svg', 'xml', 'htm'].includes(lang) || /<(!DOCTYPE|html|svg|div)/i.test(rawCode)
  const isRunnable = [
    'python',
    'py',
    'javascript',
    'js',
    'node',
    'typescript',
    'ts',
    'powershell',
    'ps1',
    'bash',
    'sh',
    'cmd',
    'bat',
  ].includes(lang)

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(rawCode)
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
    } catch {
      // ignore clipboard error
    }
  }

  const handleVisualPreview = async () => {
    if (window.helix?.openCodePreview) {
      await window.helix.openCodePreview({
        html: rawCode,
        title: `HELIX Preview (${lang || 'html'})`,
      })
    }
  }

  const handleRunSandbox = async () => {
    if (!window.helix?.runSandboxCode) return
    setIsRunning(true)
    setShowResult(true)
    try {
      const res = await window.helix.runSandboxCode({
        language: lang || 'python',
        code: rawCode,
      })
      setSandboxResult(res)
    } catch (err) {
      setSandboxResult({
        exitCode: -1,
        stdout: '',
        stderr: err instanceof Error ? err.message : String(err),
        durationMs: 0,
        timedOut: false,
        error: String(err),
      })
    } finally {
      setIsRunning(false)
    }
  }

  return (
    <div className="code-block-card">
      <div className="code-block-header">
        <span className="code-block-lang">{lang || 'code'}</span>
        <div className="code-block-actions">
          {isHtmlPreviewable && (
            <button
              type="button"
              className="code-block-btn code-block-btn--preview"
              onClick={handleVisualPreview}
              title="Abrir vista previa visual en ventana completa"
            >
              🖥️ Ver Preview Visual
            </button>
          )}
          {isRunnable && (
            <button
              type="button"
              className="code-block-btn code-block-btn--run"
              onClick={handleRunSandbox}
              disabled={isRunning}
              title="Ejecutar en Sandbox aislado"
            >
              {isRunning ? '⏳ Ejecutando...' : '▶ Ejecutar en Sandbox'}
            </button>
          )}
          <button
            type="button"
            className="code-block-btn"
            onClick={handleCopy}
            title="Copiar código"
          >
            {copied ? '✓ Copiado' : 'Copiar'}
          </button>
        </div>
      </div>
      <div className="code-block-content">{children}</div>
      {showResult && sandboxResult && (
        <div className="code-sandbox-output">
          <div className="code-sandbox-output__header">
            <span
              className={`code-sandbox-badge ${sandboxResult.exitCode === 0 ? 'success' : 'error'}`}
            >
              {sandboxResult.exitCode === 0 ? '✓ Exitoso' : `✗ Error (${sandboxResult.exitCode})`}
            </span>
            <span className="code-sandbox-time">{sandboxResult.durationMs}ms</span>
            <button
              type="button"
              className="code-sandbox-close"
              onClick={() => setShowResult(false)}
            >
              ✕
            </button>
          </div>
          {sandboxResult.stdout && (
            <pre className="code-sandbox-stream stdout">
              <code>{sandboxResult.stdout}</code>
            </pre>
          )}
          {sandboxResult.stderr && (
            <pre className="code-sandbox-stream stderr">
              <code>{sandboxResult.stderr}</code>
            </pre>
          )}
        </div>
      )}
    </div>
  )
}

export default function MessageBubble({
  message,
  skillNames = [],
  workflowIds = [],
  agentUpdates = [],
}: Props) {
  const { role, content, timestamp, tool_name, model } = message

  const formattedTime = new Date(timestamp).toLocaleTimeString([], {
    hour: '2-digit',
    minute: '2-digit',
  })
  const childAgents = agentUpdates.filter((event) => event.parent_id === message.task_id)

  if (role === 'system') {
    return (
      <div className="message-bubble message-bubble--system">
        <span className="bubble-system-text">{content}</span>
      </div>
    )
  }

  if (role === 'tool') {
    return (
      <div className="message-bubble message-bubble--tool">
        <div className="bubble-tool">
          <span className="bubble-tool__dot" />
          <span className="bubble-tool__name">{tool_name ?? 'tool'}</span>
          <span className="bubble-tool__content">{content}</span>
          <span className="bubble-tool__time">{formattedTime}</span>
        </div>
      </div>
    )
  }

  // Parse out thinking from either message.thinking or <think>...</think> tags
  let thinking = message.thinking || ''
  let displayContent = content || ''
  if (!thinking && displayContent) {
    const thinkMatch = displayContent.match(/<(?:think|thought)>([\s\S]*?)<\/(?:think|thought)>/i)
    if (thinkMatch) {
      thinking = thinkMatch[1].trim()
      displayContent = displayContent.replace(/<(?:think|thought)>[\s\S]*?<\/(?:think|thought)>/gi, '').trim()
    }
  }

  // Recupera también bloques <think> sin cerrar (el modelo se detuvo a mitad).
  if (!thinking) {
    const unclosedMatch = displayContent.match(/^<(?:think|thought)>([\s\S]+)$/i)
    if (unclosedMatch) {
      thinking = unclosedMatch[1].trim()
      displayContent = ''
    }
  }

  const subagent = agentUpdates.find(
    (agent) => agent.agent_id === message.task_id || (message.model && agent.name === message.model)
  ) ?? (childAgents.length === 1 ? childAgents[0] : null)

  const subagentName = subagent?.name ?? subagent?.role ?? (subagent?.agent_id ? `Subagent-${subagent.agent_id.slice(0, 4)}` : undefined)
  const subagentColor = subagent?.color ?? undefined

  let thinkingLabel = 'Thought for 1 second'
  if (message.streaming) {
    thinkingLabel = subagentName ? `${subagentName} thinking…` : 'Thinking…'
  } else if (thinking) {
    const words = thinking.trim().split(/\s+/).filter(Boolean).length
    const estimatedSeconds = Math.max(1, Math.round(words / 14))
    const duration = `Thought for ${estimatedSeconds} ${estimatedSeconds === 1 ? 'second' : 'seconds'}`
    thinkingLabel = subagentName ? `${subagentName} · ${duration}` : duration
  }

  const isAssistant = role === 'assistant'

  return (
    <div
      className={`message-bubble message-bubble--${role}${isAssistant ? ' message-bubble--fluid' : ''}`}
    >
      <div className={`bubble bubble--${role}${isAssistant ? ' bubble--assistant-fluid' : ''}`}>
        {isAssistant && thinking ? (
          <details className="bubble-thinking" open>
            <summary className="bubble-thinking__summary">
              {subagentName ? (
                <SubagentAvatar name={subagentName} color={subagentColor} size={16} />
              ) : (
                <AtomIcon
                  className={`bubble-thinking__icon${message.streaming ? ' is-streaming' : ''}`}
                />
              )}
              <span className="bubble-thinking__title">{thinkingLabel}</span>
              <ChevronDownIcon className="bubble-thinking__chevron" />
            </summary>
            <div
              className="bubble-thinking__body"
              style={
                subagentColor
                  ? { borderLeftColor: `color-mix(in srgb, ${subagentColor} 50%, transparent)` }
                  : undefined
              }
            >
              <ReactMarkdown remarkPlugins={[remarkGfm]}>{thinking}</ReactMarkdown>
            </div>
          </details>
        ) : null}

        <div className="bubble__content selectable">
          {message.attachments?.length ? (
            <div className="bubble__attachments">
              {message.attachments.map((attachment) =>
                attachment.mime_type.startsWith('image/') ? (
                  <img
                    key={attachment.name}
                    className="bubble__attachment-image"
                    src={`data:${attachment.mime_type};base64,${attachment.data_base64}`}
                    alt={attachment.name}
                  />
                ) : (
                  <span key={attachment.name} className="bubble__attachment-file">
                    {attachment.name}
                  </span>
                ),
              )}
            </div>
          ) : null}
          <ReactMarkdown
            remarkPlugins={[
              remarkGfm,
              skillMentionPlugin(skillNames),
              workflowMentionPlugin(workflowIds),
            ]}
            rehypePlugins={[rehypeHighlight]}
            components={{
              pre({ children }) {
                return <div className="code-pre-wrapper">{children}</div>
              },
              code({ className, children, ...props }) {
                const match = /language-(\w+)/.exec(className || '')
                const isInline =
                  !match && !className && typeof children === 'string' && !children.includes('\n')
                if (isInline) {
                  return (
                    <code className={className} {...props}>
                      {children}
                    </code>
                  )
                }
                const raw = extractRawText(children)
                return (
                  <CodeBlockCard language={match ? match[1] : ''} rawCode={raw}>
                    <pre className="code-pre-inner">
                      <code className={className} {...props}>
                        {children}
                      </code>
                    </pre>
                  </CodeBlockCard>
                )
              },
            }}
          >
            {displayContent}
          </ReactMarkdown>
        </div>
        <div className="bubble__meta">
          {role === 'assistant' && model && <span className="bubble__model">{model}</span>}
          <span className="bubble__time">{formattedTime}</span>
        </div>
        {role === 'assistant' && childAgents.length > 0 && (
          <details className="bubble__agents">
            <summary>Subagents · {childAgents.length}</summary>
            <ul>
              {childAgents.map((agent) => (
                <li key={agent.agent_id}>
                  <SubagentAvatar name={agent.role ?? agent.agent_id} size={18} />
                  <span>
                    {agent.role ?? 'agent'} · {agent.status ?? 'queued'}
                  </span>
                  <span className="bubble__agent-id">{agent.agent_id.slice(0, 8)}</span>
                </li>
              ))}
            </ul>
          </details>
        )}
      </div>
    </div>
  )
}
