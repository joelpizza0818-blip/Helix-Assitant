export type LayoutMode = 'orbit' | 'tree'

export interface Point {
  x: number
  y: number
}

export interface NodePosition extends Point {
  key: string
}

export interface EdgeGeometry {
  path: string
  sx: number
  sy: number
  tx: number
  ty: number
  mx: number
  my: number
}

export const MAIN_NODE_RADIUS = 26
export const SUBAGENT_NODE_RADIUS = 22

/**
 * Calculates positions for nodes in an orbital / radial graph.
 * Specifically avoids degenerate collinear layouts (e.g. 2 nodes forming a single vertical line).
 */
export function calculateOrbitPositions(
  count: number,
  center: Point,
  radiusX: number,
  radiusY: number,
): { main: Point; children: Point[] } {
  if (count === 0) {
    return { main: { ...center }, children: [] }
  }

  if (count === 1) {
    // 1 subagent: offset HELIX slightly to the left, subagent to the right
    // Creating a clean, balanced horizontal flow
    return {
      main: { x: center.x - Math.min(50, radiusX * 0.45), y: center.y },
      children: [{ x: center.x + Math.min(65, radiusX * 0.6), y: center.y }],
    }
  }

  if (count === 2) {
    // 2 subagents: Form a symmetrical upright 2D triangle with HELIX at lower-center
    // Harvey at top-left (-140°), reporter at top-right (-40°)
    // This directly solves the vertical collapse where nodes sat at -90° and +90°.
    const angle1 = (-140 * Math.PI) / 180
    const angle2 = (-40 * Math.PI) / 180
    return {
      main: { x: center.x, y: center.y + Math.min(22, radiusY * 0.25) },
      children: [
        {
          x: Math.round(center.x + Math.cos(angle1) * radiusX),
          y: Math.round(center.y + Math.sin(angle1) * radiusY),
        },
        {
          x: Math.round(center.x + Math.cos(angle2) * radiusX),
          y: Math.round(center.y + Math.sin(angle2) * radiusY),
        },
      ],
    }
  }

  if (count === 3) {
    // 3 subagents: Equilateral triangle around center: top-left (-150°), top-right (-30°), bottom (+90°)
    const angles = [(-150 * Math.PI) / 180, (-30 * Math.PI) / 180, (90 * Math.PI) / 180]
    return {
      main: { ...center },
      children: angles.map((angle) => ({
        x: Math.round(center.x + Math.cos(angle) * radiusX),
        y: Math.round(center.y + Math.sin(angle) * radiusY),
      })),
    }
  }

  if (count === 4) {
    // 4 subagents: 4 distinct quadrants (X shape, not + cross): -135°, -45°, 45°, 135°
    const angles = [
      (-135 * Math.PI) / 180,
      (-45 * Math.PI) / 180,
      (45 * Math.PI) / 180,
      (135 * Math.PI) / 180,
    ]
    return {
      main: { ...center },
      children: angles.map((angle) => ({
        x: Math.round(center.x + Math.cos(angle) * radiusX),
        y: Math.round(center.y + Math.sin(angle) * radiusY),
      })),
    }
  }

  // 5 or more: distribute evenly with an angle offset to prevent pure vertical alignment
  const angleOffset = -Math.PI / 2 + Math.PI / count
  const children = Array.from({ length: count }, (_, index) => {
    const angle = angleOffset + (index * 2 * Math.PI) / count
    return {
      x: Math.round(center.x + Math.cos(angle) * radiusX),
      y: Math.round(center.y + Math.sin(angle) * radiusY),
    }
  })

  return { main: { ...center }, children }
}

/**
 * Calculates positions for a hierarchical tree / DAG layout.
 * HELIX is the root orchestrator on top; subagents branch out below.
 */
export function calculateTreePositions(
  count: number,
  width: number,
  height: number,
): { main: Point; children: Point[] } {
  const rootX = Math.round(width / 2)
  if (count === 0) {
    return { main: { x: rootX, y: Math.round(height / 2) }, children: [] }
  }

  const rootY = Math.max(52, Math.round(height * 0.2))
  const childrenY = Math.min(height - 56, Math.round(height * 0.74))

  if (count === 1) {
    return {
      main: { x: rootX, y: rootY },
      children: [{ x: rootX, y: childrenY }],
    }
  }

  const horizontalMargin = Math.min(60, width * 0.16)
  const usableWidth = width - 2 * horizontalMargin
  const step = usableWidth / (count - 1)

  const children = Array.from({ length: count }, (_, index) => ({
    x: Math.round(horizontalMargin + index * step),
    y: childrenY,
  }))

  return { main: { x: rootX, y: rootY }, children }
}

/**
 * Calculates edge geometry with boundary offsets so arrows and endpoints
 * touch the node perimeters cleanly rather than terminating inside avatars.
 */
export function calculateEdgeGeometry(
  from: Point,
  to: Point,
  sourceRadius: number,
  targetRadius: number,
  options: {
    center?: Point
    isTreeBranch?: boolean
    curveOutward?: boolean
  } = {},
): EdgeGeometry | null {
  const dx = to.x - from.x
  const dy = to.y - from.y
  const dist = Math.hypot(dx, dy)

  if (dist < sourceRadius + targetRadius + 4) {
    return null
  }

  if (options.isTreeBranch) {
    // Smooth top-down cubic Bezier branch
    const sx = from.x
    const sy = from.y + sourceRadius
    const tx = to.x
    const ty = to.y - targetRadius
    const midY = Math.round((sy + ty) / 2)
    return {
      path: `M ${sx} ${sy} C ${sx} ${midY}, ${tx} ${midY}, ${tx} ${ty}`,
      sx,
      sy,
      tx,
      ty,
      mx: (sx + tx) / 2,
      my: midY,
    }
  }

  const ux = dx / dist
  const uy = dy / dist

  // Offset points to node boundary
  const sx = Math.round(from.x + ux * sourceRadius)
  const sy = Math.round(from.y + uy * sourceRadius)
  const tx = Math.round(to.x - ux * targetRadius)
  const ty = Math.round(to.y - uy * targetRadius)

  if (options.curveOutward && options.center) {
    // Quadratic Bezier curved outward away from center (HELIX)
    const midX = (from.x + to.x) / 2
    const midY = (from.y + to.y) / 2

    // Vector from center to midpoint
    const awayX = midX - options.center.x
    const awayY = midY - options.center.y

    // Normal to the chord line
    let nx = -uy
    let ny = ux

    // Ensure normal points away from center
    const dot = nx * awayX + ny * awayY
    if (dot < 0) {
      nx = -nx
      ny = -ny
    }

    const curveAmount = Math.min(32, Math.max(16, dist * 0.22))
    const cx = Math.round(midX + nx * curveAmount)
    const cy = Math.round(midY + ny * curveAmount)

    return {
      path: `M ${sx} ${sy} Q ${cx} ${cy} ${tx} ${ty}`,
      sx,
      sy,
      tx,
      ty,
      mx: cx,
      my: cy,
    }
  }

  // Straight edge
  return {
    path: `M ${sx} ${sy} L ${tx} ${ty}`,
    sx,
    sy,
    tx,
    ty,
    mx: Math.round((sx + tx) / 2),
    my: Math.round((sy + ty) / 2),
  }
}
