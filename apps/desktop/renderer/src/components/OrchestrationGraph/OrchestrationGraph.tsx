import React, { useEffect, useMemo, useRef, useState } from 'react'
import type { AgentLifecycleEvent } from '../../types/global'
import { useAgent } from '../../hooks/useAgent'
import { HelixLogo } from '../HelixLogo/HelixLogo'
import { getSubagentColor, SubagentAvatar } from '../AgentPanel/SubagentAvatar'
import {
  calculateOrbitPositions,
  calculateTreePositions,
  calculateEdgeGeometry,
  MAIN_NODE_RADIUS,
  SUBAGENT_NODE_RADIUS,
  type LayoutMode,
  type Point,
  type EdgeGeometry,
} from './orchestrationLayout'
import './OrchestrationGraph.css'

const COLLAPSED_KEY = 'helix.orchestration.collapsed'
const LAYOUT_KEY = 'helix.orchestration.layout'
const SIGNAL_MS = 4500
const FLASH_MS = 700

const LIFECYCLE_EVENTS = new Set([
  'SUBAGENT_SPAWNED',
  'SUBAGENT_STATUS_CHANGED',
  'SUBAGENT_COMPLETED',
  'SUBAGENT_FAILED',
  'SUBAGENT_CANCELLED',
  'AGENT_STARTED',
  'AGENT_COMPLETED',
  'AGENT_FAILED',
  'AGENT_CANCELLED',
])

type FlashKind = 'ok' | 'error'
type NodeStatus = 'queued' | 'running' | 'completed' | 'failed' | 'cancelled' | 'idle'

interface GraphNode {
  key: string
  label: string
  color: string
  status: NodeStatus
  action: string
  x: number
  y: number
}

interface GraphEdge {
  id: string
  from: string
  to: string
  kind: 'spoke' | 'cross' | 'mesh'
}

interface SignalState {
  until: number
  edges: string[]
  pairs: Array<{ from: string; to: string }>
}

interface FlashState {
  kind: FlashKind
  until: number
  version: number
}

function statusOf(event: AgentLifecycleEvent): NodeStatus {
  const eventType = event.event_type ?? ''
  if (eventType.endsWith('_COMPLETED')) return 'completed'
  if (eventType.endsWith('_FAILED')) return 'failed'
  if (eventType.endsWith('_CANCELLED')) return 'cancelled'
  const status = (event.status ?? '').toLowerCase()
  if (status in { queued: 1, running: 1, completed: 1, failed: 1, cancelled: 1 }) {
    return status as NodeStatus
  }
  return 'idle'
}

function nodeKey(event: AgentLifecycleEvent): string {
  return event.profile_id || event.agent_id || 'unknown-agent'
}

function terminalKind(event: AgentLifecycleEvent): FlashKind | null {
  const type = event.event_type ?? ''
  if (type.endsWith('_COMPLETED')) return 'ok'
  if (type.endsWith('_FAILED')) return 'error'
  return null
}

export default function OrchestrationGraph() {
  const { agentUpdates, agentMessages } = useAgent()
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem(COLLAPSED_KEY) === '1')
  const [layoutMode, setLayoutMode] = useState<LayoutMode>(() => {
    const saved = localStorage.getItem(LAYOUT_KEY)
    return saved === 'tree' ? 'tree' : 'orbit'
  })
  const [flashes, setFlashes] = useState<Record<string, FlashState>>({})
  const [signals, setSignals] = useState<Record<string, SignalState>>({})
  const [now, setNow] = useState(Date.now())

  const containerRef = useRef<HTMLDivElement>(null)
  const [dimensions, setDimensions] = useState<{ width: number; height: number }>({
    width: 360,
    height: 330,
  })
  const [dragOffsets, setDragOffsets] = useState<Record<string, Point>>({})
  const dragState = useRef<{
    key: string
    startX: number
    startY: number
    originOffset: Point
  } | null>(null)

  const seenStatus = useRef<Map<string, string>>(new Map())
  const seenMessages = useRef<number>(0)
  const seenGroupSignals = useRef<Set<string>>(new Set())
  const timers = useRef<number[]>([])

  // Measure container dimensions dynamically so coordinates match 1:1 with SVG
  useEffect(() => {
    const el = containerRef.current
    if (!el) return

    const updateDimensions = () => {
      const { clientWidth, clientHeight } = el
      if (clientWidth > 0 && clientHeight > 0) {
        setDimensions((prev) => {
          if (prev.width === clientWidth && prev.height === clientHeight) return prev
          return { width: clientWidth, height: clientHeight }
        })
      }
    }

    updateDimensions()
    const observer = new ResizeObserver(updateDimensions)
    observer.observe(el)
    return () => observer.disconnect()
  }, [collapsed])

  const clearSignalsAfter = (keys: string[]) => {
    const timer = window.setTimeout(() => {
      setSignals((current) => {
        const next = { ...current }
        for (const key of keys) delete next[key]
        return next
      })
    }, SIGNAL_MS + 60)
    timers.current.push(timer)
  }

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 250)
    return () => window.clearInterval(timer)
  }, [])

  useEffect(() => () => {
    for (const timer of timers.current) window.clearTimeout(timer)
  }, [])

  const lifecycle = useMemo(
    () => agentUpdates.filter((event) => LIFECYCLE_EVENTS.has(event.event_type ?? '')),
    [agentUpdates],
  )

  useEffect(() => {
    const nextStatus = new Map<string, string>()
    const changes: Array<[string, FlashKind]> = []
    for (const event of lifecycle) {
      const key = nodeKey(event)
      const status = statusOf(event)
      nextStatus.set(key, status)
      const previous = seenStatus.current.get(key)
      if (previous !== status) {
        const kind = terminalKind(event)
        if (kind) changes.push([key, kind])
      }
    }
    seenStatus.current = nextStatus
    if (changes.length === 0) return
    setFlashes((current) => {
      const next = { ...current }
      for (const [key, kind] of changes) {
        next[key] = { kind, until: Date.now() + FLASH_MS, version: Date.now() }
      }
      return next
    })
    const timer = window.setTimeout(() => setFlashes({}), FLASH_MS + 60)
    timers.current.push(timer)
  }, [lifecycle])

  useEffect(() => {
    if (agentMessages.length <= seenMessages.current) {
      seenMessages.current = agentMessages.length
      return
    }
    const fresh = agentMessages.slice(seenMessages.current)
    seenMessages.current = agentMessages.length
    const keys = fresh.map((message) => message.message_id)
    setSignals((current) => {
      const next = { ...current }
      for (const message of fresh) {
        const sender = message.sender_profile_id || message.sender_id || 'main'
        const recipient = message.recipient_id || message.recipient_agent_id || 'main'
        next[message.message_id] = {
          until: Date.now() + SIGNAL_MS,
          edges: [
            `cross:${sender}:${recipient}`,
            ...(sender === 'main' ? [`spoke:main:${recipient}`] : []),
            ...(recipient === 'main' ? [`spoke:main:${sender}`] : []),
          ],
          pairs: [{ from: sender, to: recipient }],
        }
      }
      return next
    })
    clearSignalsAfter(keys)
  }, [agentMessages])

  useEffect(() => {
    const fresh = agentUpdates.filter((event) => {
      if (event.event_type !== 'SUBAGENT_GROUP_MESSAGE' || !event.message_id) return false
      if (seenGroupSignals.current.has(event.message_id)) return false
      seenGroupSignals.current.add(event.message_id)
      return true
    })
    if (fresh.length === 0) return
    const keys: string[] = []
    const signaled = fresh
      .map((event) => {
        const sender = event.sender_id || 'main'
        const mentions = Array.isArray(event.mentions) ? event.mentions : []
        const pairs = mentions
          .filter((item): item is string => typeof item === 'string')
          .map((mention) => ({ from: sender, to: mention }))
        const edges = pairs.flatMap(({ from, to }) => [
          `cross:${from}:${to}`,
          ...(from === 'main' ? [`spoke:main:${to}`] : []),
          ...(to === 'main' ? [`spoke:main:${from}`] : []),
        ])
        if (edges.length === 0) return null
        const key = `group:${event.message_id}`
        keys.push(key)
        return { key, edges, pairs }
      })
      .filter((item): item is { key: string; edges: string[]; pairs: Array<{ from: string; to: string }> } => item !== null)
    setSignals((current) => {
      const next = { ...current }
      for (const item of signaled) {
        next[item.key] = { until: Date.now() + SIGNAL_MS, edges: item.edges, pairs: item.pairs }
      }
      return next
    })
    clearSignalsAfter(keys)
  }, [agentUpdates])

  // Compute node layouts
  const { mainNode, nodes } = useMemo(() => {
    const merged = new Map<string, AgentLifecycleEvent>()
    for (const event of lifecycle) {
      const key = nodeKey(event)
      merged.set(key, { ...(merged.get(key) ?? {}), ...event })
    }
    const list = [...merged.entries()]
    const count = list.length

    const center: Point = {
      x: Math.round(dimensions.width / 2),
      y: Math.round(dimensions.height / 2),
    }

    let positions: { main: Point; children: Point[] }
    if (layoutMode === 'tree') {
      positions = calculateTreePositions(count, dimensions.width, dimensions.height)
    } else {
      const radiusX = Math.min((dimensions.width - 90) / 2, 125)
      const radiusY = Math.min((dimensions.height - 90) / 2, 95)
      positions = calculateOrbitPositions(count, center, radiusX, radiusY)
    }

    const clampPoint = (pt: Point, pad = 34): Point => ({
      x: Math.max(pad, Math.min(Math.max(pad, dimensions.width - pad), pt.x)),
      y: Math.max(pad, Math.min(Math.max(pad, dimensions.height - 46), pt.y)),
    })

    const mainOffset = dragOffsets.main ?? { x: 0, y: 0 }
    const adjustedMain = clampPoint({
      x: positions.main.x + mainOffset.x,
      y: positions.main.y + mainOffset.y,
    })

    const calculatedNodes: GraphNode[] = list.map(([key, event], index) => {
      const basePos = positions.children[index] ?? center
      const offset = dragOffsets[key] ?? { x: 0, y: 0 }
      const pos = clampPoint({ x: basePos.x + offset.x, y: basePos.y + offset.y })
      return {
        key,
        label: event.name || event.profile_id || event.agent_id || key,
        color: getSubagentColor(key, event.color ?? undefined),
        status: statusOf(event),
        action: event.current_action ?? event.activity ?? '',
        x: pos.x,
        y: pos.y,
      }
    })

    return {
      mainNode: adjustedMain,
      nodes: calculatedNodes,
    }
  }, [dimensions, dragOffsets, layoutMode, lifecycle])

  const edges = useMemo<GraphEdge[]>(() => {
    const nodeKeys = new Set(nodes.map((node) => node.key))
    const result: GraphEdge[] = []
    const seen = new Set<string>()
    const add = (from: string, to: string, kind: GraphEdge['kind']) => {
      if (from === to || !from || !to) return
      const id = kind === 'mesh' ? `mesh:${from}:${to}` : `${kind}:${from}:${to}`
      if (seen.has(id)) return
      seen.add(id)
      result.push({ id, from, to, kind })
    }

    for (const node of nodes) add('main', node.key, 'spoke')

    for (const event of lifecycle) {
      const parent = event.parent_id
      if (typeof parent === 'string' && nodeKeys.has(parent)) {
        add(parent, nodeKey(event), 'cross')
      }
      if (event.event_type === 'SUBAGENT_GROUP_MESSAGE') {
        const sender = typeof event.sender_id === 'string' ? event.sender_id : null
        const mentions = Array.isArray(event.mentions) ? event.mentions : []
        for (const mention of mentions) {
          if (typeof mention === 'string') add(sender ?? 'main', mention, 'cross')
        }
      }
    }

    for (const message of agentMessages) {
      const sender = message.sender_profile_id || message.sender_id || 'main'
      const recipient = message.recipient_id || message.recipient_agent_id || 'main'
      add(sender, recipient, 'cross')
    }

    // Faint mesh connecting subagents
    for (let index = 0; index < nodes.length; index += 1) {
      for (let other = index + 1; other < nodes.length; other += 1) {
        add(nodes[index].key, nodes[other].key, 'mesh')
      }
    }
    return result
  }, [agentMessages, lifecycle, nodes])

  const { signaledEdges, signaledPairs } = useMemo(() => {
    const active = new Set<string>()
    const pairs = new Map<string, { from: string; to: string }>()
    for (const signal of Object.values(signals)) {
      if (signal.until <= now) continue
      for (const edge of signal.edges) active.add(edge)
      for (const pair of signal.pairs ?? []) {
        pairs.set(`${pair.from}:${pair.to}`, pair)
      }
    }
    return { signaledEdges: active, signaledPairs: pairs }
  }, [now, signals])

  // Calculated edge geometries with proper arrow bounds and active thread signals
  const renderedEdges = useMemo(() => {
    const nodeMap = new Map<string, Point>()
    const labelMap = new Map<string, string>()
    const statusMap = new Map<string, NodeStatus>()
    nodeMap.set('main', mainNode)
    labelMap.set('main', 'HELIX')
    for (const node of nodes) {
      nodeMap.set(node.key, { x: node.x, y: node.y })
      labelMap.set(node.key, node.label)
      statusMap.set(node.key, node.status)
    }

    const items: Array<{
      edge: GraphEdge
      geom: EdgeGeometry
      signaled: boolean
      activeThread: boolean
      commLabel: string | null
    }> = []

    for (const edge of edges) {
      const fromPoint = nodeMap.get(edge.from)
      const toPoint = nodeMap.get(edge.to)
      if (!fromPoint || !toPoint) continue

      const sourceRadius = edge.from === 'main' ? MAIN_NODE_RADIUS : SUBAGENT_NODE_RADIUS
      const targetRadius = edge.to === 'main' ? MAIN_NODE_RADIUS : SUBAGENT_NODE_RADIUS

      const isTreeBranch = layoutMode === 'tree' && edge.from === 'main' && edge.kind === 'spoke'
      const curveOutward = layoutMode === 'orbit' && edge.kind !== 'spoke'

      const geom = calculateEdgeGeometry(fromPoint, toPoint, sourceRadius, targetRadius, {
        center: mainNode,
        isTreeBranch,
        curveOutward,
      })

      if (!geom) continue

      const signaled =
        signaledEdges.has(edge.id) ||
        signaledEdges.has(`cross:${edge.from}:${edge.to}`) ||
        signaledEdges.has(`cross:${edge.to}:${edge.from}`)
      const targetStatus = statusMap.get(edge.to)
      const sourceStatus = statusMap.get(edge.from)
      const activeThread =
        signaled ||
        (edge.kind !== 'mesh' &&
          (targetStatus === 'running' ||
            targetStatus === 'queued' ||
            sourceStatus === 'running'))

      const directPair = signaledPairs.get(`${edge.from}:${edge.to}`)
      const reversePair = signaledPairs.get(`${edge.to}:${edge.from}`)
      let commLabel: string | null = null
      if (directPair) {
        commLabel = `${labelMap.get(directPair.from) ?? directPair.from} → ${labelMap.get(directPair.to) ?? directPair.to}`
      } else if (reversePair) {
        commLabel = `${labelMap.get(reversePair.from) ?? reversePair.from} → ${labelMap.get(reversePair.to) ?? reversePair.to}`
      } else if (activeThread) {
        commLabel = `${labelMap.get(edge.from) ?? edge.from} → ${labelMap.get(edge.to) ?? edge.to}`
      } else if (edge.kind === 'cross') {
        commLabel = `${labelMap.get(edge.from) ?? edge.from} ↔ ${labelMap.get(edge.to) ?? edge.to}`
      }

      items.push({ edge, geom, signaled, activeThread, commLabel })
    }

    return items
  }, [edges, layoutMode, mainNode, nodes, signaledEdges, signaledPairs])

  const startDrag = (key: string) => (event: React.PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return
    event.currentTarget.setPointerCapture(event.pointerId)
    dragState.current = {
      key,
      startX: event.clientX,
      startY: event.clientY,
      originOffset: dragOffsets[key] ?? { x: 0, y: 0 },
    }
  }

  const moveDrag = (key: string) => (event: React.PointerEvent<HTMLDivElement>) => {
    const active = dragState.current
    if (!active || active.key !== key) return
    const dx = event.clientX - active.startX
    const dy = event.clientY - active.startY
    setDragOffsets((current) => ({
      ...current,
      [key]: {
        x: active.originOffset.x + dx,
        y: active.originOffset.y + dy,
      },
    }))
  }

  const endDrag = (key: string) => () => {
    if (dragState.current?.key === key) {
      dragState.current = null
    }
  }

  const toggleCollapsed = () => {
    const next = !collapsed
    setCollapsed(next)
    localStorage.setItem(COLLAPSED_KEY, next ? '1' : '0')
  }

  const toggleLayout = () => {
    const next: LayoutMode = layoutMode === 'orbit' ? 'tree' : 'orbit'
    setLayoutMode(next)
    setDragOffsets({})
    localStorage.setItem(LAYOUT_KEY, next)
  }

  const hasDraggedNodes = Object.keys(dragOffsets).length > 0

  return (
    <div className="orchestration-window">
      <header className="orchestration-window__header">
        <span className="orchestration-window__title">Grafo de orquestación</span>
        <div className="orchestration-window__actions">
          {hasDraggedNodes && (
            <button
              type="button"
              onClick={() => setDragOffsets({})}
              title="Restablecer posiciones del grafo"
              aria-label="Restablecer posiciones del grafo"
            >
              ↺
            </button>
          )}
          <button
            type="button"
            className="orchestration-window__layout-btn"
            onClick={toggleLayout}
            title={layoutMode === 'orbit' ? 'Cambiar a vista de árbol (flujo)' : 'Cambiar a vista de órbita'}
            aria-label="Cambiar modo de vista del grafo"
          >
            {layoutMode === 'orbit' ? (
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <circle cx="12" cy="5" r="3" />
                <circle cx="6" cy="19" r="3" />
                <circle cx="18" cy="19" r="3" />
                <path d="M12 8v5M6 16l6-3 6 3" />
              </svg>
            ) : (
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <circle cx="12" cy="12" r="3" />
                <circle cx="12" cy="4" r="2" />
                <circle cx="20" cy="12" r="2" />
                <circle cx="12" cy="20" r="2" />
                <circle cx="4" cy="12" r="2" />
                <path d="M12 7v2M17 12h-2M12 17v-2M7 12h2" strokeDasharray="1 1" />
              </svg>
            )}
          </button>
          <button type="button" onClick={toggleCollapsed} title={collapsed ? 'Expandir' : 'Colapsar'}>
            {collapsed ? '▢' : '—'}
          </button>
          <button
            type="button"
            title="Cerrar grafo de orquestación"
            aria-label="Cerrar grafo de orquestación"
            onClick={() => window.helix?.closeOrchestrationGraph()}
          >
            ×
          </button>
        </div>
      </header>

      {!collapsed && (
        <div className="orchestration-window__body" ref={containerRef}>
          <svg
            className="orchestration-window__svg"
            width={dimensions.width}
            height={dimensions.height}
            viewBox={`0 0 ${dimensions.width} ${dimensions.height}`}
            aria-hidden="true"
          >
            <defs>
              <marker
                id="arrow-spoke"
                viewBox="0 0 8 8"
                refX="6"
                refY="4"
                markerWidth="6"
                markerHeight="6"
                orient="auto"
              >
                <path d="M 0 1.5 L 6 4 L 0 6.5 Z" fill="var(--orchestration-orange)" />
              </marker>
              <marker
                id="arrow-cross"
                viewBox="0 0 8 8"
                refX="6"
                refY="4"
                markerWidth="5.5"
                markerHeight="5.5"
                orient="auto"
              >
                <path d="M 0 1.8 L 5 4 L 0 6.2 Z" fill="rgba(238, 238, 238, 0.45)" />
              </marker>
              <marker
                id="arrow-signal"
                viewBox="0 0 8 8"
                refX="6.5"
                refY="4"
                markerWidth="7"
                markerHeight="7"
                orient="auto"
              >
                <path d="M 0 1.5 L 6.5 4 L 0 6.5 Z" fill="var(--orchestration-orange)" />
              </marker>
              <pattern id="orchestration-grid" width="16" height="16" patternUnits="userSpaceOnUse">
                <circle cx="8" cy="8" r="0.75" fill="rgba(238, 238, 238, 0.045)" />
              </pattern>
            </defs>

            {/* Background graph grid */}
            <rect width="100%" height="100%" fill="url(#orchestration-grid)" />

            {/* Orbit background rings */}
            {layoutMode === 'orbit' && (
              <g className="orchestration-window__radar" aria-hidden="true">
                <circle
                  cx={mainNode.x}
                  cy={mainNode.y}
                  r={Math.min(dimensions.width, dimensions.height) * 0.28}
                  fill="none"
                  stroke="rgba(238, 96, 24, 0.07)"
                  strokeDasharray="3 6"
                />
                <circle
                  cx={mainNode.x}
                  cy={mainNode.y}
                  r={Math.min(dimensions.width, dimensions.height) * 0.42}
                  fill="none"
                  stroke="rgba(255, 255, 255, 0.035)"
                  strokeDasharray="4 8"
                />
              </g>
            )}

            {/* Render graph edges */}
            {renderedEdges.map(({ edge, geom, signaled, activeThread, commLabel }) => {
              const markerEnd = activeThread
                ? 'url(#arrow-signal)'
                : edge.kind === 'spoke'
                  ? 'url(#arrow-spoke)'
                  : edge.kind === 'cross'
                    ? 'url(#arrow-cross)'
                    : undefined

              return (
                <g key={edge.id} className="orchestration-edge-group">
                  <path
                    d={geom.path}
                    className={`orchestration-edge orchestration-edge--${edge.kind}${activeThread ? ' orchestration-edge--signal' : ''}`}
                    markerEnd={markerEnd}
                  />

                  {/* Anchor connection dots at edge terminals */}
                  <circle
                    cx={geom.sx}
                    cy={geom.sy}
                    r="2.2"
                    className="orchestration-edge__anchor orchestration-edge__anchor--source"
                  />
                  <circle
                    cx={geom.tx}
                    cy={geom.ty}
                    r="2"
                    className="orchestration-edge__anchor orchestration-edge__anchor--target"
                  />

                  {/* Constant traveling signal pulses along active thread */}
                  {activeThread && (
                    <>
                      <circle r="3.4" className="orchestration-signal-pulse">
                        <animateMotion path={geom.path} dur="1.3s" repeatCount="indefinite" />
                      </circle>
                      <circle r="2.4" className="orchestration-signal-pulse orchestration-signal-pulse--trail">
                        <animateMotion path={geom.path} dur="1.3s" begin="0.65s" repeatCount="indefinite" />
                      </circle>
                    </>
                  )}

                  {/* Edge label showing which agent is communicating */}
                  {commLabel && (signaled || activeThread || edge.kind === 'cross') && (
                    <g
                      className={`orchestration-edge__label-group${activeThread ? ' orchestration-edge__label-group--active' : ''}`}
                      transform={`translate(${geom.mx}, ${geom.my})`}
                    >
                      <rect
                        x={-Math.min(72, Math.max(28, commLabel.length * 3.1 + 8))}
                        y={-9}
                        width={Math.min(144, Math.max(56, commLabel.length * 6.2 + 16))}
                        height={18}
                        rx={9}
                        className="orchestration-edge__label-bg"
                      />
                      <text
                        x={0}
                        y={3}
                        textAnchor="middle"
                        className="orchestration-edge__label-text"
                      >
                        {commLabel.length > 22 ? `${commLabel.slice(0, 21)}…` : commLabel}
                      </text>
                    </g>
                  )}
                </g>
              )
            })}
          </svg>

          {/* Central HELIX orchestrator vertex */}
          <div
            className="orchestration-node orchestration-node--main"
            style={{ left: mainNode.x, top: mainNode.y }}
            title="HELIX • Orquestador principal (arrastra para mover)"
            onPointerDown={startDrag('main')}
            onPointerMove={moveDrag('main')}
            onPointerUp={endDrag('main')}
            onPointerCancel={endDrag('main')}
          >
            <div className="orchestration-node__avatar">
              <HelixLogo size="sm" showText={false} />
              <span className="orchestration-node__pulse-ring" />
            </div>
            <div className="orchestration-node__info">
              <span className="orchestration-node__label">HELIX</span>
              <span className="orchestration-node__role">ORQUESTADOR</span>
            </div>
          </div>

          {/* Subagent vertices */}
          {nodes.map((node) => {
            const flash = flashes[node.key]
            const flashing = flash && flash.until > now
            return (
              <div
                key={node.key}
                className={[
                  'orchestration-node',
                  `orchestration-node--${node.status}`,
                  flashing ? `orchestration-node--flash-${flash.kind}` : '',
                ].join(' ')}
                style={{
                  left: node.x,
                  top: node.y,
                  ['--node-color' as string]: node.color,
                }}
                title={node.action ? `${node.label} • ${node.action} (arrastra para mover)` : `${node.label} (arrastra para mover)`}
                onPointerDown={startDrag(node.key)}
                onPointerMove={moveDrag(node.key)}
                onPointerUp={endDrag(node.key)}
                onPointerCancel={endDrag(node.key)}
              >
                <div className="orchestration-node__avatar">
                  <SubagentAvatar name={node.label} color={node.color} size={36} />
                  {node.status === 'running' && (
                    <span className="orchestration-node__status-dot orchestration-node__status-dot--running" />
                  )}
                  {node.status === 'completed' && (
                    <span className="orchestration-node__status-dot orchestration-node__status-dot--completed" />
                  )}
                </div>
                <div className="orchestration-node__info">
                  <span className="orchestration-node__label">{node.label}</span>
                  <span className="orchestration-node__role" style={{ color: node.color }}>
                    SUBAGENTE
                  </span>
                </div>
              </div>
            )
          })}

          {nodes.length === 0 && (
            <p className="orchestration-window__empty">
              Sin agentes activos. Cuando HELIX delegue trabajo, aparecerán conectados en este grafo.
            </p>
          )}
        </div>
      )}
    </div>
  )
}
