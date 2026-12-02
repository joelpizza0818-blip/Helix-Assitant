import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  calculateOrbitPositions,
  calculateTreePositions,
  calculateEdgeGeometry,
  MAIN_NODE_RADIUS,
  SUBAGENT_NODE_RADIUS,
} from './orchestrationLayout'

test('orbit layout distributes 2 subagents symmetrically avoiding vertical collapse', () => {
  const center = { x: 180, y: 165 }
  const radiusX = 110
  const radiusY = 85

  const { main, children } = calculateOrbitPositions(2, center, radiusX, radiusY)

  assert.equal(children.length, 2)
  // Ensure the two subagents have distinct X coordinates
  assert.notEqual(children[0].x, children[1].x, 'Subagents must not have identical X coords')
  // Ensure neither subagent is vertically collinear with HELIX
  assert.notEqual(children[0].x, main.x, 'Subagent 0 must not be directly vertical with HELIX')
  assert.notEqual(children[1].x, main.x, 'Subagent 1 must not be directly vertical with HELIX')

  // One is to the left, the other to the right
  assert.ok(children[0].x < main.x, 'Subagent 0 is left of HELIX')
  assert.ok(children[1].x > main.x, 'Subagent 1 is right of HELIX')

  // Both are elevated relative to center forming an upright triangle
  assert.ok(children[0].y < center.y, 'Subagent 0 is above center')
  assert.ok(children[1].y < center.y, 'Subagent 1 is above center')
})

test('orbit layout for 1 subagent creates a balanced horizontal relationship', () => {
  const center = { x: 180, y: 165 }
  const { main, children } = calculateOrbitPositions(1, center, 100, 80)

  assert.equal(children.length, 1)
  assert.notEqual(main.x, children[0].x, 'HELIX and single subagent must not be vertically stacked')
  assert.ok(main.x < children[0].x, 'HELIX is positioned to the left and subagent to the right')
})

test('orbit layout for 4 subagents uses all 4 distinct quadrants', () => {
  const center = { x: 180, y: 165 }
  const { children } = calculateOrbitPositions(4, center, 100, 80)

  assert.equal(children.length, 4)
  // Check that no two children share identical X or Y coords
  const xs = new Set(children.map((c) => c.x))
  const ys = new Set(children.map((c) => c.y))
  assert.equal(xs.size, 2, 'Two pairs of X coordinates')
  assert.equal(ys.size, 2, 'Two pairs of Y coordinates')
})

test('tree layout places root on top and children spaced horizontally below', () => {
  const width = 360
  const height = 340
  const { main, children } = calculateTreePositions(3, width, height)

  assert.equal(main.x, 180)
  assert.ok(main.y < children[0].y, 'Root must be on top')
  assert.equal(children.length, 3)

  // Children should be on the same horizontal plane, sorted by X
  assert.equal(children[0].y, children[1].y)
  assert.equal(children[1].y, children[2].y)
  assert.ok(children[0].x < children[1].x)
  assert.ok(children[1].x < children[2].x)
})

test('calculateEdgeGeometry offsets start and end points to node perimeters', () => {
  const from = { x: 180, y: 185 }
  const to = { x: 80, y: 100 }

  const geom = calculateEdgeGeometry(from, to, MAIN_NODE_RADIUS, SUBAGENT_NODE_RADIUS)
  assert.ok(geom !== null)

  // Start point must be closer to target than the center of 'from'
  const origDist = Math.hypot(to.x - from.x, to.y - from.y)
  const clippedDist = Math.hypot(geom.tx - geom.sx, geom.ty - geom.sy)
  assert.ok(clippedDist < origDist, 'Clipped distance must be shorter than center-to-center distance')
  assert.ok(Math.abs(origDist - clippedDist - (MAIN_NODE_RADIUS + SUBAGENT_NODE_RADIUS)) < 2.5)
})

test('calculateEdgeGeometry curves outward away from center when requested', () => {
  const center = { x: 180, y: 185 }
  const from = { x: 80, y: 100 }
  const to = { x: 280, y: 100 }

  const geom = calculateEdgeGeometry(from, to, SUBAGENT_NODE_RADIUS, SUBAGENT_NODE_RADIUS, {
    center,
    curveOutward: true,
  })

  assert.ok(geom !== null)
  assert.match(geom.path, /^M \d+ \d+ Q \d+ \d+ \d+ \d+$/)
  // Since from and to are at y=100 and center is at y=185, midpoint is at (180, 100).
  // "Away from center" means my < 100 (curving upwards, away from y=185).
  assert.ok(geom.my < 100, `Curve midpoint (${geom.my}) must bow upward away from center (185)`)
})
