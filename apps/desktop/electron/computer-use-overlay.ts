/**
 * Overlay visual independiente del Computer Use Runtime.
 *
 * El cursor dibujado es un espejo del cursor físico: el payload `logical` se
 * calcula en Python desde GetCursorPos y la escala DPI del monitor. Este módulo
 * solo convierte coordenadas globales DIP a coordenadas locales de cada ventana
 * de overlay y genera HTML/JS apto para data URLs.
 */

export const HELIX_ORANGE = '#EE6018'

export type Point = { x: number; y: number }
export type RectLike = { x: number; y: number; width: number; height: number }
export type DisplayLike = {
  id: number
  bounds: RectLike
  workArea?: RectLike
  scaleFactor?: number
}

export type ComputerCursorPayload = {
  physical?: { x: number; y: number }
  logical?: Point
  state?: string
  display_id?: string | null
  released?: boolean
}

export type ComputerFramePayload = {
  visible: boolean
  physical?: RectLike
  logical?: RectLike
  display_id?: string | null
  warning?: string
}

export function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value)
}

export function isValidPoint(value: unknown): value is Point {
  if (!value || typeof value !== 'object') return false
  const point = value as Record<string, unknown>
  return isFiniteNumber(point.x) && isFiniteNumber(point.y)
}

export function isValidRect(value: unknown): value is RectLike {
  if (!value || typeof value !== 'object') return false
  const rect = value as Record<string, unknown>
  return (
    isFiniteNumber(rect.x)
    && isFiniteNumber(rect.y)
    && isFiniteNumber(rect.width)
    && isFiniteNumber(rect.height)
    && rect.width > 0
    && rect.height > 0
  )
}

export function parseCursorPayload(value: unknown): ComputerCursorPayload | null {
  if (!value || typeof value !== 'object') return null
  const payload = value as Record<string, unknown>
  if (!isValidPoint(payload.logical) && !isValidPoint(payload.physical)) return null
  const state = typeof payload.state === 'string' ? payload.state.slice(0, 32) : 'idle'
  return {
    ...(isValidPoint(payload.logical) ? { logical: payload.logical } : {}),
    ...(isValidPoint(payload.physical)
      ? { physical: payload.physical as { x: number; y: number } }
      : {}),
    state: /^[a-z_]+$/.test(state) ? state : 'idle',
    ...(typeof payload.display_id === 'string'
      ? { display_id: payload.display_id.slice(0, 64) }
      : {}),
    released: payload.released === true,
  }
}

export function parseFramePayload(value: unknown): ComputerFramePayload | null {
  if (!value || typeof value !== 'object') return null
  const payload = value as Record<string, unknown>
  return {
    visible: payload.visible === true,
    ...(isValidRect(payload.logical) ? { logical: payload.logical as RectLike } : {}),
    ...(isValidRect(payload.physical) ? { physical: payload.physical as RectLike } : {}),
    ...(typeof payload.display_id === 'string'
      ? { display_id: payload.display_id.slice(0, 64) }
      : {}),
    warning: typeof payload.warning === 'string' ? payload.warning.slice(0, 200) : '',
  }
}

export function displayForLogicalPoint(
  displays: DisplayLike[],
  point: Point,
): DisplayLike | null {
  for (const display of displays) {
    const { x, y, width, height } = display.bounds
    if (point.x >= x && point.y >= y && point.x < x + width && point.y < y + height) {
      return display
    }
  }
  // Fuera del escritorio virtual (monitor desconectado): usar el más cercano.
  let nearest: DisplayLike | null = null
  let best = Number.POSITIVE_INFINITY
  for (const display of displays) {
    const cx = display.bounds.x + display.bounds.width / 2
    const cy = display.bounds.y + display.bounds.height / 2
    const distance = (cx - point.x) ** 2 + (cy - point.y) ** 2
    if (distance < best) {
      best = distance
      nearest = display
    }
  }
  return nearest
}

export function pointToDisplay(point: Point, display: DisplayLike): Point {
  return {
    x: point.x - display.bounds.x,
    y: point.y - display.bounds.y,
  }
}

export function rectToDisplay(rect: RectLike, display: DisplayLike): RectLike | null {
  const left = Math.max(rect.x, display.bounds.x)
  const top = Math.max(rect.y, display.bounds.y)
  const right = Math.min(rect.x + rect.width, display.bounds.x + display.bounds.width)
  const bottom = Math.min(rect.y + rect.height, display.bounds.y + display.bounds.height)
  if (right <= left || bottom <= top) return null
  return {
    x: left - display.bounds.x,
    y: top - display.bounds.y,
    width: right - left,
    height: bottom - top,
  }
}

/** Devuelve el tamaño DPI-adaptado del cursor para un factor de escala. */
export function cursorSizeForScale(scaleFactor: number | undefined): number {
  const safe = isFiniteNumber(scaleFactor) && scaleFactor > 0 ? scaleFactor : 1
  return Math.round(Math.min(48, Math.max(24, 30 * safe)))
}

export function buildComputerOverlayHtml(): string {
  return `<!doctype html>
<html lang="es"><head><meta charset="utf-8" />
<style>
  html, body { margin:0; padding:0; width:100%; height:100%; background:transparent; overflow:hidden; }
  #helix-cursor {
    position:absolute; left:0; top:0; width:36px; height:36px;
    transform:translate(-4px,-3px); opacity:0; pointer-events:none;
    filter: drop-shadow(0 2px 3px rgba(0,0,0,0.45));
    transition: left 70ms linear, top 70ms linear, opacity 90ms ease;
  }
  #helix-cursor.visible { opacity:1; }
  #helix-cursor svg { width:100%; height:100%; display:block; }
  #helix-cursor .body { fill:${HELIX_ORANGE}; stroke:#ffffff; stroke-width:2.4; stroke-linejoin:round; }
  #helix-cursor .state-dot { fill:#ffffff; opacity:0; }
  #helix-cursor[data-state="target"] .state-dot,
  #helix-cursor[data-state="click"] .state-dot,
  #helix-cursor[data-state="double_click"] .state-dot,
  #helix-cursor[data-state="right_click"] .state-dot { opacity:1; }
  #helix-cursor[data-state="click"] { animation:helix-press 180ms ease-out; }
  #helix-cursor[data-state="double_click"] { animation:helix-press 120ms ease-out 2; }
  #helix-cursor[data-state="drag_start"],
  #helix-cursor[data-state="drag_end"] { animation:helix-drag 220ms ease-out; }
  #helix-cursor[data-state="typing"] { animation:helix-type 180ms ease-out; }
  #helix-cursor[data-state="wait"] { animation:helix-wait 900ms ease-in-out infinite; }
  #helix-cursor[data-state="error"] .body,
  #helix-cursor[data-state="cancel"] .body { fill:#ff3b30; }
  #helix-cursor[data-state="release"] { opacity:0.25; }
  @keyframes helix-press { 0%{transform:translate(-4px,-3px) scale(1)} 55%{transform:translate(-4px,-3px) scale(.84)} 100%{transform:translate(-4px,-3px) scale(1)} }
  @keyframes helix-drag { 0%{transform:translate(-4px,-3px) scale(1)} 50%{transform:translate(-2px,-1px) scale(1.08)} 100%{transform:translate(-4px,-3px) scale(1)} }
  @keyframes helix-type { 0%{opacity:1} 50%{opacity:.65} 100%{opacity:1} }
  @keyframes helix-wait { 0%{opacity:1} 50%{opacity:.5} 100%{opacity:1} }
  #helix-frame {
    position:absolute; box-sizing:border-box; border:2px solid ${HELIX_ORANGE};
    border-radius:6px; box-shadow:0 0 10px rgba(238,96,24,0.35); opacity:0;
    pointer-events:none; transition:opacity 120ms ease;
  }
  #helix-frame.visible { opacity:1; }
  #helix-frame.warning { border-color:#ffcc00; box-shadow:0 0 12px rgba(255,204,0,0.55); }
</style></head>
<body>
  <div id="helix-frame"></div>
  <div id="helix-cursor" aria-hidden="true">
    <svg viewBox="0 0 36 36" xmlns="http://www.w3.org/2000/svg">
      <path class="body" d="M7 3.5 Q6 2.6 7.3 2 L28.5 17.2 Q29.8 18 28.4 18.7 L18.6 19.8 L14.1 29.2 Q13.5 30.5 12.2 29.5 Z" />
      <circle class="state-dot" cx="12" cy="12" r="3.2" />
    </svg>
  </div>
<script>
  const cursor = document.getElementById('helix-cursor')
  const frame = document.getElementById('helix-frame')
  let pulseTimer = null
  function setCursor(point, state, size) {
    if (!point) return
    cursor.style.left = (point.x - 3) + 'px'
    cursor.style.top = (point.y - 2) + 'px'
    cursor.style.width = size + 'px'
    cursor.style.height = size + 'px'
    cursor.dataset.state = state || 'idle'
    cursor.classList.add('visible')
    if (pulseTimer) clearTimeout(pulseTimer)
    if (['click','double_click','right_click','drag_start','drag_end','typing','error','cancel'].includes(state)) {
      pulseTimer = setTimeout(() => {
        if (cursor.dataset.state === state) cursor.dataset.state = 'move'
      }, 360)
    }
  }
  function hideCursor() { cursor.classList.remove('visible') }
  function setFrame(rect, warning) {
    if (!rect) { frame.classList.remove('visible'); return }
    frame.style.left = rect.x + 'px'
    frame.style.top = rect.y + 'px'
    frame.style.width = rect.width + 'px'
    frame.style.height = rect.height + 'px'
    frame.classList.toggle('warning', Boolean(warning))
    frame.classList.add('visible')
  }
  function hideFrame() { frame.classList.remove('visible') }
  window.__helixComputerOverlay = { setCursor, hideCursor, setFrame, hideFrame }
</script>
</body></html>`
}

export function buildComputerCardHtml(): string {
  return `<!doctype html>
<html lang="es"><head><meta charset="utf-8" />
<style>
  html, body { margin:0; padding:0; background:transparent; overflow:hidden; }
  #card {
    display:flex; align-items:center; gap:10px; padding:8px 10px;
    font:600 13px/1.2 'Segoe UI',system-ui,sans-serif; color:#fff;
    background:rgba(24,24,28,0.92); border:1px solid ${HELIX_ORANGE};
    border-radius:10px; box-shadow:0 4px 18px rgba(0,0,0,0.45);
    white-space:nowrap; user-select:none;
  }
  #label { letter-spacing:.2px; min-width:0; flex:1 1 auto; overflow:hidden; text-overflow:ellipsis; }
  #exit {
    flex:0 0 auto; border:0; border-radius:6px; padding:5px 9px; cursor:pointer;
    background:${HELIX_ORANGE}; color:#fff; font:700 12px 'Segoe UI',sans-serif;
  }
  #exit:hover { filter:brightness(1.12); }
</style></head>
<body>
  <div id="card"><span id="label">ESC para salir</span><button id="exit" type="button">Salir</button></div>
<script>
  document.getElementById('exit').addEventListener('click', () => {
    window.location.href = 'helix-computer-runtime:exit'
  })
  window.__helixSetCard = (text) => {
    const label = document.getElementById('label')
    if (typeof text === 'string' && text.trim()) label.textContent = text.slice(0, 80)
  }
</script>
</body></html>`
}

export function buildCursorUpdateScript(
  point: Point,
  state: string,
  size: number,
): string {
  const x = Math.round(point.x)
  const y = Math.round(point.y)
  return `if (window.__helixComputerOverlay) window.__helixComputerOverlay.setCursor({x:${x},y:${y}}, ${JSON.stringify(state)}, ${Math.round(size)});`
}

export function buildFrameUpdateScript(rect: RectLike | null, warning: string): string {
  const value = rect
    ? `{x:${Math.round(rect.x)},y:${Math.round(rect.y)},width:${Math.round(rect.width)},height:${Math.round(rect.height)}}`
    : 'null'
  return `if (window.__helixComputerOverlay) window.__helixComputerOverlay.setFrame(${value}, ${JSON.stringify(warning.slice(0, 200))});`
}

export function buildCardUpdateScript(visible: boolean, text: string): string {
  return `if (window.__helixSetCard) window.__helixSetCard(${JSON.stringify(text.slice(0, 80))}); document.getElementById('card').style.display = ${visible ? "'flex'" : "'none'"};`
}

export function buildExitBridgeScript(): string {
  return `window.__helixComputerRuntimeExit = () => { window.postMessage({ type: 'COMPUTER_RUNTIME_EXIT' }, '*'); };`
}

// --- Compatibilidad con eventos DESKTOP_CURSOR del loop ReAct ----------------

export type DesktopScreenBounds = {
  left: number
  top: number
  width: number
  height: number
}

export type DesktopHighlight = {
  x: number
  y: number
  width: number
  height: number
  label: string
  visible: boolean
}

export type DesktopCursorPayload = {
  cursor: { x: number; y: number; visible: boolean }
  action: string | null
  clicked: boolean
  screenBounds: DesktopScreenBounds | null
  highlight: DesktopHighlight | null
}

function safeScale(display: DisplayLike): number {
  return isFiniteNumber(display.scaleFactor) && display.scaleFactor > 0
    ? display.scaleFactor
    : 1
}

function clamp01(value: number): number {
  return Math.min(1, Math.max(0, value))
}

function normalizeScreenBounds(value: unknown): DesktopScreenBounds | null {
  if (!value || typeof value !== 'object') return null
  const raw = value as Record<string, unknown>
  if (
    !isFiniteNumber(raw.left)
    || !isFiniteNumber(raw.top)
    || !isFiniteNumber(raw.width)
    || !isFiniteNumber(raw.height)
    || raw.width <= 0
    || raw.height <= 0
  ) {
    return null
  }
  return {
    left: raw.left,
    top: raw.top,
    width: raw.width,
    height: raw.height,
  }
}

function parseDesktopHighlight(value: unknown): DesktopHighlight | null {
  if (!value || typeof value !== 'object') return null
  const raw = value as Record<string, unknown>
  if (
    !isFiniteNumber(raw.x)
    || !isFiniteNumber(raw.y)
    || !isFiniteNumber(raw.width)
    || !isFiniteNumber(raw.height)
    || raw.x < 0
    || raw.x > 1
    || raw.y < 0
    || raw.y > 1
    || raw.width <= 0
    || raw.height <= 0
    || raw.width > 1
    || raw.height > 1
    || raw.x + raw.width > 1.0001
    || raw.y + raw.height > 1.0001
  ) {
    return null
  }
  return {
    x: raw.x,
    y: raw.y,
    width: raw.width,
    height: raw.height,
    label: typeof raw.label === 'string' ? raw.label.trim().slice(0, 64) : '',
    visible: raw.visible !== false,
  }
}

export function parseDesktopCursorPayload(value: unknown): DesktopCursorPayload | null {
  if (!value || typeof value !== 'object') return null
  const raw = value as Record<string, unknown>
  const rawCursor = raw.cursor
  if (!rawCursor || typeof rawCursor !== 'object') return null
  const cursor = rawCursor as Record<string, unknown>
  if (
    !isFiniteNumber(cursor.x)
    || !isFiniteNumber(cursor.y)
    || cursor.x < 0
    || cursor.x > 1
    || cursor.y < 0
    || cursor.y > 1
    || typeof cursor.visible !== 'boolean'
  ) {
    return null
  }
  const action = typeof raw.action === 'string' && raw.action.trim()
    ? raw.action.trim().slice(0, 48)
    : null
  return {
    cursor: { x: cursor.x, y: cursor.y, visible: cursor.visible },
    action,
    clicked: raw.clicked === true,
    screenBounds: normalizeScreenBounds(raw.screen_bounds),
    highlight: parseDesktopHighlight(raw.overlay_highlight),
  }
}

/** Elige el monitor cuyo área nativa coincide con `screen_bounds`. */
export function matchDisplayForScreenBounds<T extends DisplayLike>(
  displays: T[],
  screenBounds: DesktopScreenBounds | null,
): T | null {
  if (!screenBounds || screenBounds.width <= 0 || screenBounds.height <= 0) return null
  let best: T | null = null
  let bestOverlap = 0
  for (const display of displays) {
    const scale = safeScale(display)
    const left = display.bounds.x * scale
    const top = display.bounds.y * scale
    const right = left + display.bounds.width * scale
    const bottom = top + display.bounds.height * scale
    const overlapWidth = Math.max(
      0,
      Math.min(right, screenBounds.left + screenBounds.width)
        - Math.max(left, screenBounds.left),
    )
    const overlapHeight = Math.max(
      0,
      Math.min(bottom, screenBounds.top + screenBounds.height)
        - Math.max(top, screenBounds.top),
    )
    const overlap = overlapWidth * overlapHeight
    if (overlap > bestOverlap) {
      best = display
      bestOverlap = overlap
    }
  }
  return best
}

function normalizedToLogical(
  point: Point,
  screenBounds: DesktopScreenBounds | null,
  display: DisplayLike,
): Point {
  const scale = safeScale(display)
  const bounds = screenBounds ?? {
    left: display.bounds.x * scale,
    top: display.bounds.y * scale,
    width: display.bounds.width * scale,
    height: display.bounds.height * scale,
  }
  return {
    x: (bounds.left + clamp01(point.x) * bounds.width) / scale,
    y: (bounds.top + clamp01(point.y) * bounds.height) / scale,
  }
}

export function logicalPointFromDesktopCursor(
  state: DesktopCursorPayload,
  display: DisplayLike,
): Point {
  return normalizedToLogical(state.cursor, state.screenBounds, display)
}

export function logicalRectFromDesktopHighlight(
  state: DesktopCursorPayload,
  display: DisplayLike,
): RectLike {
  const highlight = state.highlight
  const topLeft = normalizedToLogical(
    { x: highlight?.x ?? 0, y: highlight?.y ?? 0 },
    state.screenBounds,
    display,
  )
  const bottomRight = normalizedToLogical(
    {
      x: (highlight?.x ?? 0) + (highlight?.width ?? 0),
      y: (highlight?.y ?? 0) + (highlight?.height ?? 0),
    },
    state.screenBounds,
    display,
  )
  return {
    x: topLeft.x,
    y: topLeft.y,
    width: Math.max(0, bottomRight.x - topLeft.x),
    height: Math.max(0, bottomRight.y - topLeft.y),
  }
}

/** Estado visual del overlay para acciones heredadas del adaptador de escritorio. */
export function cursorStateFromDesktopAction(action: string | null, clicked: boolean): string {
  if (clicked) return 'click'
  switch ((action ?? '').toLowerCase()) {
    case 'click':
    case 'mouse_click':
    case 'cursor_click':
      return 'click'
    case 'double_click':
      return 'double_click'
    case 'right_click':
      return 'right_click'
    case 'drag':
    case 'drag_start':
      return 'drag_start'
    case 'drag_end':
      return 'drag_end'
    case 'type':
    case 'type_into_element':
    case 'key':
      return 'typing'
    case 'observe':
    case 'observe_ui':
    case 'screenshot':
    case 'focus':
    case 'focus_window':
      return 'target'
    case 'wait':
      return 'wait'
    case 'error':
      return 'error'
    default:
      return 'move'
  }
}
