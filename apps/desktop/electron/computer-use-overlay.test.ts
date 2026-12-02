import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { test } from 'node:test'
import {
  HELIX_ORANGE,
  buildCardUpdateScript,
  buildComputerCardHtml,
  buildComputerOverlayHtml,
  buildCursorUpdateScript,
  buildExitBridgeScript,
  buildFrameUpdateScript,
  cursorSizeForScale,
  cursorStateFromDesktopAction,
  displayForLogicalPoint,
  logicalPointFromDesktopCursor,
  logicalRectFromDesktopHighlight,
  matchDisplayForScreenBounds,
  parseCursorPayload,
  parseDesktopCursorPayload,
  parseFramePayload,
  pointToDisplay,
  rectToDisplay,
} from './computer-use-overlay'

const displays = [
  {
    id: 1,
    bounds: { x: -1920, y: 0, width: 1920, height: 1080 },
    scaleFactor: 1.5,
  },
  {
    id: 2,
    bounds: { x: 0, y: 0, width: 1920, height: 1080 },
    scaleFactor: 1,
  },
]

test('parseCursorPayload keeps physical and logical coordinates and sanitizes state', () => {
  const parsed = parseCursorPayload({
    logical: { x: 120.5, y: 80 },
    physical: { x: 181, y: 120 },
    state: 'click',
    display_id: 'display-1',
    released: true,
  })
  assert.deepEqual(parsed, {
    logical: { x: 120.5, y: 80 },
    physical: { x: 181, y: 120 },
    state: 'click',
    display_id: 'display-1',
    released: true,
  })

  const unsafe = parseCursorPayload({
    logical: { x: 1, y: 2 },
    state: 'click");alert(1);//',
    display_id: 'x'.repeat(200),
  })
  assert.equal(unsafe?.state, 'idle')
  assert.equal(unsafe?.display_id?.length, 64)
  assert.equal(parseCursorPayload({ logical: { x: Number.NaN, y: 2 } }), null)
  assert.equal(parseCursorPayload({ physical: { x: '1', y: 2 } }), null)
  assert.equal(parseCursorPayload(null), null)
})

test('parseFramePayload validates rectangles and clamps warning text', () => {
  const parsed = parseFramePayload({
    visible: true,
    logical: { x: 10, y: 20, width: 100, height: 50 },
    physical: { x: 15, y: 30, width: 150, height: 75 },
    warning: 'w'.repeat(500),
  })
  assert.equal(parsed?.visible, true)
  assert.equal(parsed?.warning?.length, 200)
  assert.deepEqual(parsed?.logical, { x: 10, y: 20, width: 100, height: 50 })

  assert.equal(parseFramePayload({ visible: true, logical: { x: 0, y: 0, width: 0, height: 10 } })?.logical, undefined)
  assert.deepEqual(parseFramePayload({ visible: false }), { visible: false, warning: '' })
})

test('logical point routing handles negative monitors and clipped rectangles', () => {
  assert.equal(displayForLogicalPoint(displays, { x: -10, y: 20 })?.id, 1)
  assert.equal(displayForLogicalPoint(displays, { x: 10, y: 20 })?.id, 2)
  assert.equal(displayForLogicalPoint(displays, { x: -5000, y: 20 })?.id, 1)

  const left = displays[0]
  assert.deepEqual(pointToDisplay({ x: -960, y: 300 }, left), { x: 960, y: 300 })
  assert.deepEqual(rectToDisplay({ x: -120, y: 20, width: 300, height: 80 }, left), {
    x: 1800,
    y: 20,
    width: 120,
    height: 80,
  })
  assert.equal(rectToDisplay({ x: 5000, y: 0, width: 10, height: 10 }, left), null)
})

test('cursor size adapts to DPI and remains bounded', () => {
  assert.equal(cursorSizeForScale(undefined), 30)
  assert.equal(cursorSizeForScale(1), 30)
  assert.equal(cursorSizeForScale(1.5), 45)
  assert.equal(cursorSizeForScale(4), 48)
  assert.equal(cursorSizeForScale(0), 30)
})

test('overlay HTML uses HELIX orange, mirrored cursor and non-blocking frame', () => {
  const html = buildComputerOverlayHtml()
  assert.ok(html.includes(HELIX_ORANGE))
  assert.ok(html.includes('setCursor'))
  assert.ok(html.includes('setFrame'))
  assert.ok(html.includes('pointer-events:none'))
  assert.ok(html.includes('data-state="click"'))
  assert.ok(html.includes('__helixComputerOverlay'))

  const card = buildComputerCardHtml()
  assert.ok(card.includes('ESC para salir'))
  assert.ok(card.includes('<button id="exit"'))
  assert.ok(card.includes('Salir'))
  assert.ok(card.includes('helix-computer-runtime:exit'))
})

test('generated update scripts are escaped and targeted to the overlay API', () => {
  const cursorScript = buildCursorUpdateScript({ x: -12.4, y: 90.6 }, 'click', 30);
  assert.ok(cursorScript.includes('{x:-12,y:91}'))
  assert.ok(cursorScript.includes('"click"'))

  const malicious = buildCursorUpdateScript({ x: 1, y: 2 }, 'a");alert(1);//', 48)
  assert.ok(!malicious.includes(', "a");alert(1);//"'))
  assert.ok(malicious.includes('\\"'))

  const frameScript = buildFrameUpdateScript({ x: -4, y: 5, width: 20, height: 30 }, 'oculto')
  assert.ok(frameScript.includes('{x:-4,y:5,width:20,height:30}'))
  assert.ok(frameScript.includes('"oculto"'))
  assert.ok(buildFrameUpdateScript(null, '').includes('setFrame(null'))

  const cardScript = buildCardUpdateScript(true, 'Procesando...')
  assert.ok(cardScript.includes('"Procesando..."'))
  assert.ok(cardScript.includes("'flex'"))
  assert.ok(buildCardUpdateScript(false, 'x'.repeat(200)).includes('"x'.repeat(1)))
  assert.ok(buildExitBridgeScript().includes('COMPUTER_RUNTIME_EXIT'))
})

test('legacy desktop_cursor payloads are validated and mapped to the runtime overlay', () => {
  const parsed = parseDesktopCursorPayload({
    cursor: { x: 0.25, y: 0.5, visible: true },
    action: 'click',
    clicked: true,
    screen_bounds: { left: -2880, top: 0, width: 2880, height: 1620 },
    overlay_highlight: { x: 0.1, y: 0.2, width: 0.25, height: 0.4, label: 'Botón', visible: true },
  })
  assert.ok(parsed)
  assert.deepEqual(parsed.cursor, { x: 0.25, y: 0.5, visible: true })
  assert.equal(parsed.clicked, true)
  assert.equal(parsed.highlight?.label, 'Botón')

  assert.equal(parseDesktopCursorPayload({ cursor: { x: 1.2, y: 0.5, visible: true } }), null)
  assert.equal(
    parseDesktopCursorPayload({ cursor: { x: 0.1, y: 0.2, visible: 'yes' } }),
    null,
  )
  assert.equal(
    parseDesktopCursorPayload({
      cursor: { x: 0.1, y: 0.2, visible: true },
      overlay_highlight: { x: 0.8, y: 0, width: 0.5, height: 0.1 },
    })?.highlight,
    null,
  )
})

test('legacy normalized coordinates become logical global overlay coordinates', () => {
  const leftDisplay = displays[0]
  const state = parseDesktopCursorPayload({
    cursor: { x: 0.5, y: 0.5, visible: true },
    screen_bounds: { left: -2880, top: 0, width: 2880, height: 1620 },
    overlay_highlight: { x: 0.25, y: 0.5, width: 0.25, height: 0.25, visible: true },
  })
  assert.ok(state)
  assert.equal(matchDisplayForScreenBounds(displays, state.screenBounds)?.id, 1)

  assert.deepEqual(logicalPointFromDesktopCursor(state, leftDisplay), { x: -960, y: 540 })
  assert.deepEqual(logicalRectFromDesktopHighlight(state, leftDisplay), {
    x: -1440,
    y: 540,
    width: 480,
    height: 270,
  })

  const withoutBounds = parseDesktopCursorPayload({
    cursor: { x: 1, y: 1, visible: true },
  })
  assert.ok(withoutBounds)
  assert.deepEqual(logicalPointFromDesktopCursor(withoutBounds, displays[1]), {
    x: 1920,
    y: 1080,
  })
})

test('legacy actions map to supported overlay cursor states', () => {
  assert.equal(cursorStateFromDesktopAction('click', false), 'click')
  assert.equal(cursorStateFromDesktopAction(null, true), 'click')
  assert.equal(cursorStateFromDesktopAction('double_click', false), 'double_click')
  assert.equal(cursorStateFromDesktopAction('type_into_element', false), 'typing')
  assert.equal(cursorStateFromDesktopAction('drag', false), 'drag_start')
  assert.equal(cursorStateFromDesktopAction('unknown_action', false), 'move')
})

test('main reapplies the first overlay paint and shows warnings on the card', () => {
  const mainSource = readFileSync(path.join(__dirname, 'main.ts'), 'utf8')

  assert.match(mainSource, /function scheduleComputerRuntimeOverlayPaint\(\): void/)
  assert.match(mainSource, /setTimeout\(\(\) => applyComputerRuntimeState\(\), 80\)/)
  assert.match(mainSource, /setTimeout\(\(\) => applyComputerRuntimeState\(\), 250\)/)
  assert.match(mainSource, /scheduleComputerRuntimeOverlayPaint\(\)/)
  assert.match(mainSource, /kind === 'warning'/)
  assert.match(mainSource, /computerRuntimeCardText = reason/)
})
