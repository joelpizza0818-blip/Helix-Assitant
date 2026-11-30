/**
 * HelixNucleus — 25 tipos de núcleos animados + variantes de color
 *
 * ESTADOS VISUALES (cada núcleo los implementa):
 *   LISTENING         → aro verde pulsante + tinte verde + expansión media
 *   SPEAKING          → glow naranja/acento intenso, burst radial, veloz
 *   THINKING/PROCESS  → cyan scan giratorio + velocidad alta
 *   AWAITING_CONFIRM  → amarillo destello intermitente
 *   MUTED             → gris desaturado + aro cruzado + lento
 *   ERROR             → rojo + vibración + ring de alerta
 *   IDLE/SILENCE      → calma, slow breathing, sin overlays extra
 *
 * BUG FIX: el canvas ahora usa un clip circular antes de dibujar,
 * eliminando el fondo rectangular visible. Todos los efectos permanecen
 * dentro del disco circular, haciendo el canvas totalmente transparente
 * en las esquinas.
 */

import React, { useEffect, useRef } from 'react'
import type { VoiceState } from '../../hooks/useVoiceSession'

export type NucleusType =
  | 'stellar' | 'pulsar' | 'vortex' | 'crystal' | 'plasma'
  | 'dna' | 'mandala' | 'nebula' | 'torus' | 'blackhole'
  | 'quantum' | 'atom' | 'resonance' | 'prism' | 'helix'
  | 'supernova' | 'tesseract' | 'aurora' | 'starburst' | 'cymatics'
  | 'wormhole' | 'magnetosphere' | 'radial' | 'fractal' | 'neural'

export type NucleusColorScheme =
  | 'default' | 'fire' | 'ice' | 'emerald' | 'violet'
  | 'gold' | 'rose' | 'storm' | 'neon' | 'aurora'

interface HelixNucleusProps {
  state: VoiceState
  audioLevel: number
  size?: number
  className?: string
  accentColor?: string
  nucleusType?: NucleusType
  colorScheme?: NucleusColorScheme
}

type Palette = {
  center: string; mid: string; outer: string; haze: string
  particle1: string; particle2: string
}

const COLOR_SCHEMES: Record<NucleusColorScheme, Palette> = {
  default:  { center: '#ffffff', mid: '#ffea79', outer: '#ee6018', haze: 'rgba(238,96,24,0.3)',   particle1: '#ee6018',  particle2: '#ffffff' },
  fire:     { center: '#fff8e1', mid: '#ff6d00', outer: '#d50000', haze: 'rgba(213,0,0,0.35)',    particle1: '#ff6d00',  particle2: '#ffcc02' },
  ice:      { center: '#e3f2fd', mid: '#40c4ff', outer: '#0091ea', haze: 'rgba(0,145,234,0.3)',   particle1: '#40c4ff',  particle2: '#b3e5fc' },
  emerald:  { center: '#f1f8e9', mid: '#69f0ae', outer: '#00c853', haze: 'rgba(0,200,83,0.3)',    particle1: '#69f0ae',  particle2: '#ccff90' },
  violet:   { center: '#f3e5f5', mid: '#ea80fc', outer: '#aa00ff', haze: 'rgba(170,0,255,0.3)',   particle1: '#ea80fc',  particle2: '#ff80ab' },
  gold:     { center: '#fffde7', mid: '#ffd740', outer: '#ff6f00', haze: 'rgba(255,111,0,0.3)',   particle1: '#ffd740',  particle2: '#ffe57f' },
  rose:     { center: '#fce4ec', mid: '#ff80ab', outer: '#e91e63', haze: 'rgba(233,30,99,0.3)',   particle1: '#ff80ab',  particle2: '#ff4081' },
  storm:    { center: '#eceff1', mid: '#90a4ae', outer: '#455a64', haze: 'rgba(69,90,100,0.3)',   particle1: '#90a4ae',  particle2: '#cfd8dc' },
  neon:     { center: '#f9ffe7', mid: '#ccff00', outer: '#76ff03', haze: 'rgba(118,255,3,0.3)',   particle1: '#ccff00',  particle2: '#b2ff59' },
  aurora:   { center: '#ffffff', mid: '#40ffaa', outer: '#7c4dff', haze: 'rgba(124,77,255,0.3)',  particle1: '#40ffaa',  particle2: '#40c4ff' },
}

function rgba(hex: string, alpha: number): string {
  const v = hex.replace('#', '')
  const p = v.length === 3 ? v.split('').map(c => c + c).join('') : v
  const r = parseInt(p.slice(0,2),16)||238
  const g = parseInt(p.slice(2,4),16)||96
  const b = parseInt(p.slice(4,6),16)||24
  return `rgba(${r},${g},${b},${alpha})`
}

interface AnimState {
  t: number; rotY: number; rotX: number; pulse: number
  level: number; morph: number; speed: number
}

type Renderer = (ctx: CanvasRenderingContext2D, cx: number, cy: number, r: number, anim: AnimState, pal: Palette) => void

// ══════════════════════════════════════════════════════════════════════════════
// STATE BACKGROUND & OVERLAY  — se aplican a TODOS los tipos
// ══════════════════════════════════════════════════════════════════════════════

/** Fondo suave que tinta el disco según el estado */
function drawStateBackground(
  ctx: CanvasRenderingContext2D, cx: number, cy: number, r: number,
  anim: AnimState, currentState: VoiceState
) {
  const { t, level } = anim
  let haze: string | null = null

  if (currentState === 'LISTENING') {
    haze = `rgba(0,200,83,${0.08 + level * 0.1})`
  } else if (currentState === 'SPEAKING') {
    haze = `rgba(238,96,24,${0.12 + level * 0.15})`
  } else if (currentState === 'THINKING' || currentState === 'PROCESSING') {
    haze = `rgba(0,188,212,${0.1 + Math.abs(Math.sin(t * 2)) * 0.08})`
  } else if (currentState === 'ERROR') {
    haze = `rgba(213,0,0,${0.1 + Math.abs(Math.sin(t * 4)) * 0.1})`
  } else if (currentState === 'AWAITING_CONFIRMATION') {
    haze = `rgba(255,180,0,${0.08 + Math.abs(Math.sin(t * 3)) * 0.1})`
  } else if (currentState === 'MUTED') {
    haze = 'rgba(50,50,55,0.55)'
  }

  if (haze) {
    ctx.save()
    const bg = ctx.createRadialGradient(cx, cy, 0, cx, cy, r)
    bg.addColorStop(0, haze)
    bg.addColorStop(1, 'rgba(0,0,0,0)')
    ctx.fillStyle = bg
    ctx.beginPath(); ctx.arc(cx, cy, r, 0, Math.PI * 2); ctx.fill()
    ctx.restore()
  }
}

/** Overlay que se dibuja encima de todos los núcleos para mostrar el estado */
function drawStateOverlay(
  ctx: CanvasRenderingContext2D, cx: number, cy: number, r: number,
  anim: AnimState, currentState: VoiceState
) {
  const { t, level, pulse } = anim

  // ── LISTENING: anillo verde expansivo ─────────────────────────────
  if (currentState === 'LISTENING') {
    for (let ring = 0; ring < 3; ring++) {
      const phase = ((t * 0.5 + ring * 0.33) % 1.0)
      const radius = r * (0.55 + phase * 0.45)
      const alpha = (1 - phase) * (0.5 + level * 0.5)
      ctx.save()
      ctx.strokeStyle = `rgba(0,200,83,${alpha})`
      ctx.lineWidth = 1.5 + (1 - phase) * 2
      ctx.shadowColor = 'rgba(0,200,83,0.6)'
      ctx.shadowBlur = 8
      ctx.beginPath(); ctx.arc(cx, cy, radius, 0, Math.PI * 2); ctx.stroke()
      ctx.restore()
    }
    // micro wave (audio level)
    if (level > 0.08) {
      ctx.save()
      ctx.strokeStyle = `rgba(0,230,100,${0.6 + level * 0.4})`
      ctx.lineWidth = 2 + level * 4
      ctx.shadowColor = 'rgba(0,230,100,0.8)'
      ctx.shadowBlur = 12
      ctx.beginPath()
      const waveR = r * 0.5
      for (let i = 0; i <= 48; i++) {
        const ang = (i / 48) * Math.PI * 2
        const wave = 1 + Math.sin(ang * 8 + pulse * 2) * 0.08 * level
        const x = cx + waveR * wave * Math.cos(ang)
        const y = cy + waveR * wave * Math.sin(ang)
        i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y)
      }
      ctx.closePath(); ctx.stroke()
      ctx.restore()
    }
  }

  // ── SPEAKING: burst radial naranja ────────────────────────────────
  if (currentState === 'SPEAKING') {
    const burstPhase = (t * 1.2) % 1.0
    const burstR = r * (0.4 + burstPhase * 0.6)
    const burstAlpha = (1 - burstPhase) * (0.7 + level * 0.3)
    ctx.save()
    ctx.strokeStyle = `rgba(255,120,0,${burstAlpha})`
    ctx.lineWidth = 3 + (1 - burstPhase) * 3
    ctx.shadowColor = 'rgba(255,120,0,0.8)'
    ctx.shadowBlur = 16
    ctx.beginPath(); ctx.arc(cx, cy, burstR, 0, Math.PI * 2); ctx.stroke()
    ctx.restore()

    // 8 spikes
    ctx.save()
    ctx.shadowColor = 'rgba(255,160,0,0.5)'; ctx.shadowBlur = 10
    for (let i = 0; i < 8; i++) {
      const ang = (i / 8) * Math.PI * 2 + t * 0.5
      const len = r * (0.3 + Math.abs(Math.sin(t * 3 + i)) * 0.25) * (1 + level * 0.3)
      const sg = ctx.createLinearGradient(cx, cy, cx + Math.cos(ang) * len, cy + Math.sin(ang) * len)
      sg.addColorStop(0, `rgba(255,160,0,${0.6 + level * 0.3})`); sg.addColorStop(1, 'rgba(255,100,0,0)')
      ctx.strokeStyle = sg; ctx.lineWidth = 1.5 + level * 1.5
      ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(cx + Math.cos(ang) * len, cy + Math.sin(ang) * len); ctx.stroke()
    }
    ctx.restore()
  }

  // ── THINKING/PROCESSING: scan arc cyan ────────────────────────────
  if (currentState === 'THINKING' || currentState === 'PROCESSING') {
    const scanAngle = t * 2.5
    ctx.save()
    ctx.strokeStyle = 'rgba(0,188,212,0.9)'
    ctx.lineWidth = 2.5
    ctx.shadowColor = 'rgba(0,188,212,0.9)'; ctx.shadowBlur = 14
    ctx.beginPath()
    ctx.arc(cx, cy, r * 0.72, scanAngle, scanAngle + Math.PI * 0.5)
    ctx.stroke()
    // inner scan
    ctx.strokeStyle = 'rgba(0,230,255,0.5)'; ctx.lineWidth = 1.5
    ctx.beginPath(); ctx.arc(cx, cy, r * 0.52, scanAngle + 0.3, scanAngle + Math.PI * 0.5 + 0.3); ctx.stroke()
    ctx.restore()
    // dot at tip
    const tx = cx + r * 0.72 * Math.cos(scanAngle + Math.PI * 0.5)
    const ty = cy + r * 0.72 * Math.sin(scanAngle + Math.PI * 0.5)
    ctx.save()
    ctx.fillStyle = 'rgba(0,230,255,1)'
    ctx.shadowColor = 'rgba(0,230,255,1)'; ctx.shadowBlur = 20
    ctx.beginPath(); ctx.arc(tx, ty, 3, 0, Math.PI * 2); ctx.fill()
    ctx.restore()
  }

  // ── AWAITING_CONFIRMATION: ring dorado parpadeante ─────────────────
  if (currentState === 'AWAITING_CONFIRMATION') {
    const blink = 0.5 + Math.sin(t * 4) * 0.5
    ctx.save()
    ctx.strokeStyle = `rgba(255,214,0,${0.7 * blink})`
    ctx.lineWidth = 2.5
    ctx.shadowColor = 'rgba(255,214,0,0.8)'; ctx.shadowBlur = 14
    ctx.setLineDash([8, 8]); ctx.lineDashOffset = -t * 15
    ctx.beginPath(); ctx.arc(cx, cy, r * 0.82, 0, Math.PI * 2); ctx.stroke()
    ctx.setLineDash([])
    // inner dot
    ctx.fillStyle = `rgba(255,214,0,${0.8 * blink})`
    ctx.shadowBlur = 20
    ctx.beginPath(); ctx.arc(cx, cy, 5 + blink * 3, 0, Math.PI * 2); ctx.fill()
    ctx.restore()
  }

  // ── ERROR: ring rojo + vibración ───────────────────────────────────
  if (currentState === 'ERROR') {
    const vibrate = Math.sin(t * 20) * 2
    ctx.save()
    ctx.translate(vibrate, 0)
    ctx.strokeStyle = `rgba(213,0,0,${0.8 + Math.sin(t * 6) * 0.2})`
    ctx.lineWidth = 2.5
    ctx.shadowColor = 'rgba(255,0,0,0.9)'; ctx.shadowBlur = 16
    ctx.beginPath(); ctx.arc(cx, cy, r * 0.82, 0, Math.PI * 2); ctx.stroke()
    // X cross
    const xSize = r * 0.18
    ctx.strokeStyle = 'rgba(255,80,80,0.9)'; ctx.lineWidth = 3
    ctx.beginPath(); ctx.moveTo(cx - xSize, cy - xSize); ctx.lineTo(cx + xSize, cy + xSize); ctx.stroke()
    ctx.beginPath(); ctx.moveTo(cx + xSize, cy - xSize); ctx.lineTo(cx - xSize, cy + xSize); ctx.stroke()
    ctx.restore()
  }

  // ── MUTED: ring gris + icono silencio ──────────────────────────────
  if (currentState === 'MUTED') {
    ctx.save()
    ctx.strokeStyle = 'rgba(144,164,174,0.5)'
    ctx.lineWidth = 1.5
    ctx.setLineDash([6, 6])
    ctx.beginPath(); ctx.arc(cx, cy, r * 0.80, 0, Math.PI * 2); ctx.stroke()
    ctx.setLineDash([])
    // slash line
    const slashR = r * 0.22
    ctx.strokeStyle = 'rgba(144,164,174,0.7)'; ctx.lineWidth = 2.5
    ctx.beginPath()
    ctx.moveTo(cx - slashR * Math.cos(-0.6), cy - slashR * Math.sin(-0.6))
    ctx.lineTo(cx + slashR * Math.cos(-0.6), cy + slashR * Math.sin(-0.6))
    ctx.stroke()
    ctx.restore()
  }

  // ── INTERRUPTED: flash blanco ──────────────────────────────────────
  if (currentState === 'INTERRUPTED') {
    const flashAlpha = Math.max(0, 1 - (t % 1.5) * 1.5)
    if (flashAlpha > 0) {
      ctx.save()
      const fg = ctx.createRadialGradient(cx, cy, 0, cx, cy, r)
      fg.addColorStop(0, `rgba(255,255,255,${flashAlpha * 0.6})`)
      fg.addColorStop(1, 'rgba(255,255,255,0)')
      ctx.fillStyle = fg; ctx.beginPath(); ctx.arc(cx, cy, r, 0, Math.PI * 2); ctx.fill()
      ctx.restore()
    }
  }
}

// ══════════════════════════════════════════════════════════════════════════════
// NUCLEUS RENDERERS — 25 tipos
// ══════════════════════════════════════════════════════════════════════════════

const renderStellar: Renderer = (ctx, cx, cy, r, anim, pal) => {
  const { level, t, rotY, rotX } = anim
  const SR = r * 0.78
  // outer glow — se mantiene dentro del clip circular
  const og = ctx.createRadialGradient(cx, cy, SR * 0.1, cx, cy, SR * 1.1)
  og.addColorStop(0, rgba(pal.outer, 0.3 + level * 0.2))
  og.addColorStop(0.6, rgba(pal.haze, 0.6))
  og.addColorStop(1, 'rgba(0,0,0,0)')
  ctx.fillStyle = og; ctx.beginPath(); ctx.arc(cx, cy, SR * 1.1, 0, Math.PI * 2); ctx.fill()

  ctx.strokeStyle = rgba(pal.outer, 0.35); ctx.lineWidth = 0.9
  const lats = 7, lons = 8
  for (let i = 1; i <= lats; i++) {
    const phi = ((i / (lats + 1)) - 0.5) * Math.PI
    const rLat = SR * Math.cos(phi); const yLat = SR * Math.sin(phi)
    ctx.beginPath()
    for (let j = 0; j <= 48; j++) {
      const theta = (j / 48) * Math.PI * 2
      const px = rLat * Math.cos(theta), py = yLat, pz = rLat * Math.sin(theta)
      const y1 = py * Math.cos(rotX) - pz * Math.sin(rotX)
      const z1 = py * Math.sin(rotX) + pz * Math.cos(rotX)
      const x2 = px * Math.cos(rotY) + z1 * Math.sin(rotY)
      j === 0 ? ctx.moveTo(cx + x2, cy + y1) : ctx.lineTo(cx + x2, cy + y1)
    }
    ctx.stroke()
  }
  for (let i = 0; i < lons; i++) {
    const lam = (i / lons) * Math.PI; ctx.beginPath()
    for (let j = 0; j <= 48; j++) {
      const theta = (j / 48) * Math.PI * 2
      const px = SR * Math.cos(theta) * Math.cos(lam), py = SR * Math.sin(theta), pz = SR * Math.cos(theta) * Math.sin(lam)
      const y1 = py * Math.cos(rotX) - pz * Math.sin(rotX)
      const z1 = py * Math.sin(rotX) + pz * Math.cos(rotX)
      const x2 = px * Math.cos(rotY) + z1 * Math.sin(rotY)
      j === 0 ? ctx.moveTo(cx + x2, cy + y1) : ctx.lineTo(cx + x2, cy + y1)
    }
    ctx.stroke()
  }
  // 4 orbital rings (caben dentro del disco r)
  const orbits = [
    { rx: SR * 1.1, ry: SR * 0.38, tz: -0.25, tx: 0.35 },
    { rx: SR * 1.15, ry: SR * 0.44, tz: 0.45, tx: -0.2 },
    { rx: SR * 1.0, ry: SR * 0.32, tz: -0.6, tx: 0.4 },
    { rx: SR * 1.18, ry: SR * 0.48, tz: 0.1, tx: 0.5 },
  ]
  orbits.forEach(o => {
    ctx.strokeStyle = rgba(pal.outer, 0.6); ctx.lineWidth = 1.0
    ctx.save(); ctx.translate(cx, cy); ctx.rotate(o.tz + rotY * 0.15); ctx.scale(1, Math.cos(o.tx))
    ctx.beginPath(); ctx.ellipse(0, 0, o.rx + level * 6, o.ry + level * 3, 0, 0, Math.PI * 2); ctx.stroke()
    ctx.restore()
  })
  const cr = SR * (0.18 + level * 0.1) + Math.sin(t) * SR * 0.015
  const cg = ctx.createRadialGradient(cx, cy, 0, cx, cy, cr)
  cg.addColorStop(0, '#ffffff'); cg.addColorStop(0.4, pal.mid); cg.addColorStop(1, pal.outer + '00')
  ctx.fillStyle = cg; ctx.beginPath(); ctx.arc(cx, cy, cr, 0, Math.PI * 2); ctx.fill()
  // lens flare
  const fw = SR * 1.8 + level * 30, fh = 2 + level * 2.5
  const fg = ctx.createLinearGradient(cx - fw / 2, cy, cx + fw / 2, cy)
  fg.addColorStop(0, 'rgba(255,255,255,0)'); fg.addColorStop(0.5, 'rgba(255,255,255,0.85)'); fg.addColorStop(1, 'rgba(255,255,255,0)')
  ctx.fillStyle = fg; ctx.beginPath(); ctx.ellipse(cx, cy, fw / 2, fh / 2, 0, 0, Math.PI * 2); ctx.fill()
}

const renderPulsar: Renderer = (ctx, cx, cy, r, anim, pal) => {
  const { level, t } = anim
  const rings = 6
  for (let i = 0; i < rings; i++) {
    const phase = (t * (0.8 + i * 0.3)) % (Math.PI * 2)
    const radius = r * (0.12 + (i / rings) * 0.78)
    const alpha = (1 - i / rings) * (0.5 + level * 0.5) * Math.abs(Math.sin(phase * 0.5 + i))
    ctx.strokeStyle = rgba(pal.outer, alpha); ctx.lineWidth = (rings - i) * 0.5 + 0.5
    ctx.beginPath(); ctx.arc(cx, cy, radius * (1 + level * 0.08), 0, Math.PI * 2); ctx.stroke()
  }
  const beamLen = r * (1.0 + level * 0.3), angle = anim.rotY * 1.5
  const bx = Math.cos(angle), by = Math.sin(angle)
  for (let side = -1; side <= 1; side += 2) {
    const bg = ctx.createLinearGradient(cx, cy, cx + bx * side * beamLen, cy + by * side * beamLen)
    bg.addColorStop(0, pal.outer); bg.addColorStop(1, 'rgba(0,0,0,0)')
    ctx.strokeStyle = bg; ctx.lineWidth = 2 + level * 4
    ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(cx + bx * side * beamLen, cy + by * side * beamLen); ctx.stroke()
  }
  const cr = r * (0.1 + level * 0.05) + Math.sin(t * 3) * r * 0.015
  const cg = ctx.createRadialGradient(cx, cy, 0, cx, cy, cr)
  cg.addColorStop(0, '#ffffff'); cg.addColorStop(0.6, pal.mid); cg.addColorStop(1, pal.outer + '00')
  ctx.fillStyle = cg; ctx.beginPath(); ctx.arc(cx, cy, cr, 0, Math.PI * 2); ctx.fill()
}

const renderVortex: Renderer = (ctx, cx, cy, r, anim, pal) => {
  const { level, t } = anim
  const arms = 3
  for (let arm = 0; arm < arms; arm++) {
    const armOff = (arm / arms) * Math.PI * 2
    ctx.beginPath()
    for (let i = 0; i <= 200; i++) {
      const frac = i / 200
      const radius = r * 0.9 * frac
      const angle = frac * Math.PI * 8 + armOff + t * (1 + level * 0.5)
      const x = cx + radius * Math.cos(angle), y = cy + radius * Math.sin(angle)
      i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y)
    }
    ctx.strokeStyle = rgba(arm % 2 === 0 ? pal.outer : pal.particle1, 0.6 + level * 0.35)
    ctx.lineWidth = 1 + level * 2; ctx.stroke()
  }
  const hg = ctx.createRadialGradient(cx, cy, 0, cx, cy, r * 0.16)
  hg.addColorStop(0, 'rgba(0,0,0,0.9)'); hg.addColorStop(0.6, pal.haze); hg.addColorStop(1, 'rgba(0,0,0,0)')
  ctx.fillStyle = hg; ctx.beginPath(); ctx.arc(cx, cy, r * 0.18, 0, Math.PI * 2); ctx.fill()
}

const renderCrystal: Renderer = (ctx, cx, cy, r, anim, pal) => {
  const { t, rotY, level } = anim
  const phi = (1 + Math.sqrt(5)) / 2
  const pts: [number, number, number][] = [
    [1,1,1],[1,1,-1],[1,-1,1],[1,-1,-1],
    [-1,1,1],[-1,1,-1],[-1,-1,1],[-1,-1,-1],
    [0,phi,1/phi],[0,phi,-1/phi],[0,-phi,1/phi],[0,-phi,-1/phi],
    [1/phi,0,phi],[-1/phi,0,phi],[1/phi,0,-phi],[-1/phi,0,-phi],
    [phi,1/phi,0],[phi,-1/phi,0],[-phi,1/phi,0],[-phi,-1/phi,0],
  ]
  const scale = r * 0.55
  const rotAngle = rotY + t * 0.3
  const rotXa = 0.4 + Math.sin(t * 0.2) * 0.1
  const v3: [number, number, number][] = pts.map(([px, py, pz]) => {
    const cosY = Math.cos(rotAngle), sinY = Math.sin(rotAngle)
    const cosX = Math.cos(rotXa), sinX = Math.sin(rotXa)
    const x1 = px * cosY + pz * sinY, z1 = -px * sinY + pz * cosY
    const y2 = py * cosX - z1 * sinX
    return [cx + x1 * scale, cy + y2 * scale, z1]
  })
  const edges: [number,number][] = [
    [0,1],[0,2],[0,4],[0,16],[0,8],[1,3],[1,5],[1,16],[1,14],
    [2,3],[2,6],[2,12],[2,17],[3,7],[3,11],[3,17],[3,14],
    [4,5],[4,6],[4,8],[4,18],[5,7],[5,9],[5,18],[5,15],
    [6,7],[6,10],[6,19],[6,13],[7,11],[7,19],
    [8,9],[8,12],[9,15],[10,11],[10,13],[11,19],
    [12,13],[14,15],[16,17],[18,19],
  ]
  edges.forEach(([a,b]) => {
    const [ax,ay,az]=v3[a],[bx,by,bz]=v3[b]
    if(!ax||!bx)return
    const depth=((az+bz)/2+r)/(r*2)
    ctx.strokeStyle=rgba(pal.outer,(0.3+depth*0.6)*(0.6+level*0.4))
    ctx.lineWidth=0.7+depth*1.5
    ctx.beginPath();ctx.moveTo(ax,ay);ctx.lineTo(bx,by);ctx.stroke()
  })
  const cg=ctx.createRadialGradient(cx,cy,0,cx,cy,r*0.16)
  cg.addColorStop(0,'#ffffff');cg.addColorStop(0.5,pal.mid);cg.addColorStop(1,'rgba(0,0,0,0)')
  ctx.fillStyle=cg;ctx.beginPath();ctx.arc(cx,cy,r*0.16*(1+level*0.3),0,Math.PI*2);ctx.fill()
}

const renderPlasma: Renderer = (ctx, cx, cy, r, anim, pal) => {
  const { level, t } = anim
  const blobs = [
    { ox: Math.cos(t*0.7)*r*0.3, oy: Math.sin(t*0.9)*r*0.22, rad: r*(0.24+level*0.09) },
    { ox: Math.cos(t*1.1+2)*r*0.24, oy: Math.sin(t*0.6+1)*r*0.28, rad: r*(0.2+level*0.07) },
    { ox: Math.cos(t*0.5+4)*r*0.19, oy: Math.sin(t*1.3+3)*r*0.15, rad: r*(0.17+level*0.09) },
  ]
  blobs.forEach(b => {
    const og=ctx.createRadialGradient(cx+b.ox,cy+b.oy,0,cx+b.ox,cy+b.oy,b.rad*2.2)
    og.addColorStop(0,rgba(pal.outer,0.6+level*0.3));og.addColorStop(0.5,rgba(pal.mid,0.3));og.addColorStop(1,'rgba(0,0,0,0)')
    ctx.fillStyle=og;ctx.beginPath();ctx.arc(cx+b.ox,cy+b.oy,b.rad*2.2,0,Math.PI*2);ctx.fill()
  })
  blobs.forEach(b => {
    const inner=ctx.createRadialGradient(cx+b.ox,cy+b.oy,0,cx+b.ox,cy+b.oy,b.rad)
    inner.addColorStop(0,'#ffffff');inner.addColorStop(0.5,pal.mid);inner.addColorStop(1,pal.outer+'00')
    ctx.fillStyle=inner;ctx.beginPath();ctx.arc(cx+b.ox,cy+b.oy,b.rad,0,Math.PI*2);ctx.fill()
  })
}

const renderDNA: Renderer = (ctx, cx, cy, r, anim, pal) => {
  const { t, level } = anim
  const steps = 60, helixR = r * 0.28, helixH = r * 1.7
  const topY = cy - helixH / 2
  for (let strand = 0; strand < 2; strand++) {
    ctx.beginPath()
    for (let i = 0; i <= steps; i++) {
      const frac = i / steps
      const y = topY + frac * helixH
      const angle = frac * Math.PI * 5 + t * 0.6 + strand * Math.PI
      const x = cx + helixR * Math.cos(angle) * (1 + level * 0.2)
      i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y)
    }
    ctx.strokeStyle = rgba(strand === 0 ? pal.outer : pal.particle1, 0.85)
    ctx.lineWidth = 2.5 + level * 1.5; ctx.stroke()
  }
  for (let i = 0; i <= steps; i += 3) {
    const frac = i / steps, y = topY + frac * helixH
    const a0 = frac * Math.PI * 5 + t * 0.6
    const x0 = cx + helixR * Math.cos(a0) * (1 + level * 0.2)
    const x1 = cx + helixR * Math.cos(a0 + Math.PI) * (1 + level * 0.2)
    ctx.strokeStyle = rgba(pal.mid, 0.4 + Math.abs(Math.cos(a0)) * 0.5)
    ctx.lineWidth = 1.5; ctx.beginPath(); ctx.moveTo(x0, y); ctx.lineTo(x1, y); ctx.stroke()
  }
  const cg = ctx.createRadialGradient(cx, cy, 0, cx, cy, r * 0.13)
  cg.addColorStop(0, '#ffffff'); cg.addColorStop(1, 'rgba(0,0,0,0)')
  ctx.fillStyle = cg; ctx.beginPath(); ctx.arc(cx, cy, r * 0.13, 0, Math.PI * 2); ctx.fill()
}

const renderMandala: Renderer = (ctx, cx, cy, r, anim, pal) => {
  const { t, level } = anim
  const petals = 8
  for (let layer = 0; layer < 4; layer++) {
    const layerR = r * (0.18 + layer * 0.18)
    const alpha = (1 - layer * 0.18) * (0.6 + level * 0.4)
    const rot = t * (0.3 + layer * 0.1) * (layer % 2 === 0 ? 1 : -1)
    for (let p = 0; p < petals; p++) {
      const angle = (p / petals) * Math.PI * 2 + rot
      const px = cx + layerR * Math.cos(angle), py = cy + layerR * Math.sin(angle)
      const pg = ctx.createRadialGradient(px, py, 0, px, py, layerR * 0.55)
      pg.addColorStop(0, rgba(pal.outer, alpha)); pg.addColorStop(0.5, rgba(pal.mid, alpha * 0.5)); pg.addColorStop(1, 'rgba(0,0,0,0)')
      ctx.fillStyle = pg; ctx.beginPath(); ctx.arc(px, py, layerR * 0.5 * (1 + level * 0.15), 0, Math.PI * 2); ctx.fill()
    }
  }
  ctx.strokeStyle = rgba(pal.outer, 0.3 + level * 0.2); ctx.lineWidth = 0.7
  for (let p = 0; p < petals; p++) {
    const angle = (p / petals) * Math.PI * 2 + t * 0.3
    ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(cx + r * 0.85 * Math.cos(angle), cy + r * 0.85 * Math.sin(angle)); ctx.stroke()
  }
  const cg = ctx.createRadialGradient(cx, cy, 0, cx, cy, r * 0.14)
  cg.addColorStop(0, '#ffffff'); cg.addColorStop(0.6, pal.mid); cg.addColorStop(1, 'rgba(0,0,0,0)')
  ctx.fillStyle = cg; ctx.beginPath(); ctx.arc(cx, cy, r * 0.14, 0, Math.PI * 2); ctx.fill()
}

const renderNebula: Renderer = (ctx, cx, cy, r, anim, pal) => {
  const { level, t } = anim
  for (let i = 0; i < 50; i++) {
    const seed = i * 137.508
    const bx = Math.cos(seed) * r * 0.82, by = Math.sin(seed * 0.618) * r * 0.82
    const drift = t * (0.2 + (i % 5) * 0.07)
    const px = cx + bx * Math.cos(drift) - by * Math.sin(drift * 0.4) * 0.4
    const py = cy + bx * Math.sin(drift * 0.3) + by * Math.cos(drift)
    const pr = (1 + (i % 4)) * (1 + level * 1.5)
    ctx.fillStyle = rgba(i % 2 === 0 ? pal.outer : pal.particle2, 0.3 + ((i % 7) / 7) * 0.5)
    ctx.beginPath(); ctx.arc(px, py, pr, 0, Math.PI * 2); ctx.fill()
  }
  const hg = ctx.createRadialGradient(cx, cy, 0, cx, cy, r * 0.9)
  hg.addColorStop(0, rgba(pal.mid, 0.4 + level * 0.25)); hg.addColorStop(0.5, rgba(pal.outer, 0.1)); hg.addColorStop(1, 'rgba(0,0,0,0)')
  ctx.fillStyle = hg; ctx.beginPath(); ctx.arc(cx, cy, r * 0.9, 0, Math.PI * 2); ctx.fill()
}

const renderTorus: Renderer = (ctx, cx, cy, r, anim, pal) => {
  const { t, level, rotY, rotX } = anim
  const R = r * 0.5, tubeR = r * 0.22
  const steps = 48, tubeSteps = 16
  for (let i = 0; i < steps; i++) {
    const theta = (i / steps) * Math.PI * 2
    ctx.beginPath()
    for (let j = 0; j <= tubeSteps; j++) {
      const phi = (j / tubeSteps) * Math.PI * 2
      const px = (R + tubeR * Math.cos(phi + t * 0.4)) * Math.cos(theta + t * 0.15)
      const py = (R + tubeR * Math.cos(phi + t * 0.4)) * Math.sin(theta + t * 0.15)
      const pz = tubeR * Math.sin(phi + t * 0.4)
      const y1 = py * Math.cos(rotX) - pz * Math.sin(rotX)
      const z1 = py * Math.sin(rotX) + pz * Math.cos(rotX)
      const x2 = px * Math.cos(rotY) + z1 * Math.sin(rotY)
      const depth = (z1 + R + tubeR) / (2 * (R + tubeR))
      ctx.strokeStyle = rgba(pal.outer, depth * (0.5 + level * 0.4))
      ctx.lineWidth = 0.5 + depth; j === 0 ? ctx.moveTo(cx + x2, cy + y1) : ctx.lineTo(cx + x2, cy + y1)
    }
    ctx.stroke()
  }
}

const renderBlackhole: Renderer = (ctx, cx, cy, r, anim, pal) => {
  const { t, level } = anim
  for (let i = 7; i >= 1; i--) {
    const diskR = r * (0.26 + i * 0.08) * (1 + level * 0.07)
    const angle = t * (0.4 + i * 0.1)
    ctx.save(); ctx.translate(cx, cy); ctx.rotate(angle); ctx.scale(1, 0.22)
    ctx.strokeStyle = rgba(pal.mid, (i / 7) * 0.8); ctx.lineWidth = 2 + (7 - i) * 0.5
    ctx.beginPath(); ctx.arc(0, 0, diskR, 0, Math.PI * 2); ctx.stroke()
    ctx.restore()
  }
  const eh = ctx.createRadialGradient(cx, cy, 0, cx, cy, r * 0.26)
  eh.addColorStop(0, 'rgba(0,0,0,1)'); eh.addColorStop(0.8, 'rgba(0,0,0,0.9)'); eh.addColorStop(1, 'rgba(0,0,0,0)')
  ctx.fillStyle = eh; ctx.beginPath(); ctx.arc(cx, cy, r * 0.26, 0, Math.PI * 2); ctx.fill()
  const grim = ctx.createRadialGradient(cx, cy, r * 0.24, cx, cy, r * 0.36)
  grim.addColorStop(0, rgba(pal.outer, 0.9 + level * 0.1)); grim.addColorStop(1, 'rgba(0,0,0,0)')
  ctx.fillStyle = grim; ctx.beginPath(); ctx.arc(cx, cy, r * 0.36, 0, Math.PI * 2); ctx.fill()
}

const renderQuantum: Renderer = (ctx, cx, cy, r, anim, pal) => {
  const { t, level } = anim
  const nodes = 12
  const npos: [number, number, number][] = []
  for (let i = 0; i < nodes; i++) {
    const seed = i * 137.5
    const wobble = Math.sin(t * (1.1 + i * 0.3) + i) * r * 0.08
    npos.push([cx + Math.cos(seed) * r * 0.55 + wobble, cy + Math.sin(seed * 0.6) * r * 0.55 + Math.cos(t * 0.7 + i) * r * 0.08, seed])
  }
  for (let i = 0; i < nodes; i++) {
    const alpha = 0.3 + Math.abs(Math.sin(t * 2 + i)) * 0.6
    const ng = ctx.createRadialGradient(npos[i][0], npos[i][1], 0, npos[i][0], npos[i][1], r * 0.15)
    ng.addColorStop(0, rgba(pal.outer, alpha * (0.6 + level * 0.4))); ng.addColorStop(1, 'rgba(0,0,0,0)')
    ctx.fillStyle = ng; ctx.beginPath(); ctx.arc(npos[i][0], npos[i][1], r * 0.15, 0, Math.PI * 2); ctx.fill()
    for (let j = i + 1; j < nodes; j++) {
      const dist = Math.hypot(npos[i][0] - npos[j][0], npos[i][1] - npos[j][1])
      if (dist < r * 0.65) {
        ctx.strokeStyle = rgba(pal.mid, (1 - dist / (r * 0.65)) * alpha * 0.5)
        ctx.lineWidth = 0.5; ctx.beginPath(); ctx.moveTo(npos[i][0], npos[i][1]); ctx.lineTo(npos[j][0], npos[j][1]); ctx.stroke()
      }
    }
  }
  const cg = ctx.createRadialGradient(cx, cy, 0, cx, cy, r * 0.18 * (1 + level * 0.5))
  cg.addColorStop(0, rgba(pal.mid, 0.8 + level * 0.2)); cg.addColorStop(1, 'rgba(0,0,0,0)')
  ctx.fillStyle = cg; ctx.beginPath(); ctx.arc(cx, cy, r * 0.18 * (1 + level * 0.5), 0, Math.PI * 2); ctx.fill()
}

const renderAtom: Renderer = (ctx, cx, cy, r, anim, pal) => {
  const { t, level, rotY } = anim
  const nR = r * 0.09 * (1 + level * 0.3)
  const ng = ctx.createRadialGradient(cx, cy, 0, cx, cy, nR * 2)
  ng.addColorStop(0, '#ffffff'); ng.addColorStop(0.4, pal.mid); ng.addColorStop(1, 'rgba(0,0,0,0)')
  ctx.fillStyle = ng; ctx.beginPath(); ctx.arc(cx, cy, nR * 2, 0, Math.PI * 2); ctx.fill()
  const electrons = [
    { rx: r * 0.72, ry: r * 0.27, tilt: 0, speed: 0.9 },
    { rx: r * 0.72, ry: r * 0.27, tilt: Math.PI / 3, speed: -0.7 },
    { rx: r * 0.72, ry: r * 0.27, tilt: -Math.PI / 3, speed: 1.1 },
  ]
  electrons.forEach((e, idx) => {
    ctx.save(); ctx.translate(cx, cy); ctx.rotate(e.tilt + rotY * 0.2); ctx.scale(1, e.ry / e.rx)
    ctx.strokeStyle = rgba(pal.outer, 0.35); ctx.lineWidth = 0.8
    ctx.beginPath(); ctx.arc(0, 0, e.rx, 0, Math.PI * 2); ctx.stroke(); ctx.restore()
    const angle = t * e.speed + (idx / electrons.length) * Math.PI * 2 + rotY * 0.2
    const ex = cx + e.rx * Math.cos(angle), ey = cy + (e.ry / e.rx) * e.rx * Math.sin(angle)
    const eg = ctx.createRadialGradient(ex, ey, 0, ex, ey, r * 0.065)
    eg.addColorStop(0, '#ffffff'); eg.addColorStop(0.4, pal.particle1); eg.addColorStop(1, 'rgba(0,0,0,0)')
    ctx.fillStyle = eg; ctx.beginPath(); ctx.arc(ex, ey, r * 0.065, 0, Math.PI * 2); ctx.fill()
  })
}

const renderResonance: Renderer = (ctx, cx, cy, r, anim, pal) => {
  const { t, level } = anim
  const gridSize = 36, cellSize = (r * 2) / gridSize
  ctx.save(); ctx.translate(cx - r, cy - r)
  for (let i = 0; i <= gridSize; i++) {
    for (let j = 0; j <= gridSize; j++) {
      const nx = (i / gridSize) * 2 - 1, ny = (j / gridSize) * 2 - 1
      const dist = Math.sqrt(nx * nx + ny * ny)
      if (dist > 1) continue
      const val = Math.sin(dist * 7 - t * 2) * Math.cos(nx * 4 + t * 0.5) * Math.cos(ny * 4 - t * 0.7)
      if (Math.abs(val) < 0.1) {
        ctx.fillStyle = rgba(pal.outer, (0.3 + level * 0.5) * (1 - dist))
        ctx.beginPath(); ctx.arc(i * cellSize, j * cellSize, 1.2 + level * 2, 0, Math.PI * 2); ctx.fill()
      }
    }
  }
  ctx.restore()
  const cg = ctx.createRadialGradient(cx, cy, 0, cx, cy, r * 0.14)
  cg.addColorStop(0, '#ffffff'); cg.addColorStop(1, 'rgba(0,0,0,0)')
  ctx.fillStyle = cg; ctx.beginPath(); ctx.arc(cx, cy, r * 0.14, 0, Math.PI * 2); ctx.fill()
}

const renderPrism: Renderer = (ctx, cx, cy, r, anim, pal) => {
  const { t, level } = anim
  const beamCount = 7, prismAngle = t * 0.3
  ctx.strokeStyle = 'rgba(255,255,255,0.8)'; ctx.lineWidth = 2 + level * 2
  ctx.beginPath(); ctx.moveTo(cx - r * 0.9, cy); ctx.lineTo(cx - r * 0.09, cy); ctx.stroke()
  const triR = r * 0.16
  ctx.strokeStyle = rgba(pal.outer, 0.8); ctx.lineWidth = 1.5; ctx.beginPath()
  for (let v = 0; v <= 3; v++) {
    const a = prismAngle + (v / 3) * Math.PI * 2
    v === 0 ? ctx.moveTo(cx + triR * Math.cos(a), cy + triR * Math.sin(a)) : ctx.lineTo(cx + triR * Math.cos(a), cy + triR * Math.sin(a))
  }
  ctx.stroke()
  const hues = [0, 30, 60, 120, 180, 240, 280]
  for (let i = 0; i < beamCount; i++) {
    const spread = ((i / (beamCount - 1)) - 0.5) * 0.6
    const angle = spread + prismAngle * 0.2
    const beamLen = r * (0.65 + level * 0.18)
    const ex = cx + r * 0.09 + beamLen * Math.cos(angle), ey = cy + beamLen * Math.sin(angle)
    const hue = hues[i] || 0
    const bg = ctx.createLinearGradient(cx, cy, ex, ey)
    bg.addColorStop(0, `hsla(${hue},100%,60%,0.9)`); bg.addColorStop(1, `hsla(${hue},100%,60%,0)`)
    ctx.strokeStyle = bg; ctx.lineWidth = 1 + level * 2
    ctx.beginPath(); ctx.moveTo(cx + r * 0.09, cy); ctx.lineTo(ex, ey); ctx.stroke()
  }
}

const renderHelixShape: Renderer = (ctx, cx, cy, r, anim, pal) => {
  const { t, level } = anim
  const turns = 4, steps = 120, helixR = r * 0.35, helixH = r * 1.75
  const topY = cy - helixH / 2
  for (let s = 0; s < 3; s++) {
    const phase = (s / 3) * Math.PI * 2; ctx.beginPath()
    for (let i = 0; i <= steps; i++) {
      const frac = i / steps
      const angle = frac * Math.PI * 2 * turns + t * 0.5 + phase
      const y = topY + frac * helixH, x = cx + helixR * Math.cos(angle) * (1 + level * 0.2)
      i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y)
    }
    ctx.strokeStyle = rgba(s % 2 === 0 ? pal.outer : pal.particle2, 0.75)
    ctx.lineWidth = 2 + level * 2; ctx.stroke()
  }
}

const renderSupernova: Renderer = (ctx, cx, cy, r, anim, pal) => {
  const { t, level } = anim
  const shockRadius = ((t * 0.08) % 1.0) * r * 1.1
  for (let ring = 0; ring < 3; ring++) {
    const rr = (shockRadius + ring * r * 0.14) % (r * 1.1)
    const alpha = (1 - rr / (r * 1.1)) * (0.6 + level * 0.4)
    ctx.strokeStyle = rgba(pal.outer, alpha); ctx.lineWidth = 2 - rr / (r * 1.1) * 1.5
    ctx.beginPath(); ctx.arc(cx, cy, rr, 0, Math.PI * 2); ctx.stroke()
  }
  for (let i = 0; i < 12; i++) {
    const angle = (i / 12) * Math.PI * 2 + t * 0.1
    const len = r * (0.35 + (i % 3) * 0.18 + level * 0.25)
    const bg = ctx.createLinearGradient(cx, cy, cx + Math.cos(angle) * len, cy + Math.sin(angle) * len)
    bg.addColorStop(0, rgba(pal.mid, 0.9)); bg.addColorStop(1, 'rgba(0,0,0,0)')
    ctx.strokeStyle = bg; ctx.lineWidth = 1 + level * 1.5
    ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(cx + Math.cos(angle) * len, cy + Math.sin(angle) * len); ctx.stroke()
  }
  const cf = ctx.createRadialGradient(cx, cy, 0, cx, cy, r * (0.16 + level * 0.08))
  cf.addColorStop(0, '#ffffff'); cf.addColorStop(0.5, pal.mid); cf.addColorStop(1, 'rgba(0,0,0,0)')
  ctx.fillStyle = cf; ctx.beginPath(); ctx.arc(cx, cy, r * (0.16 + level * 0.08), 0, Math.PI * 2); ctx.fill()
}

const renderTesseract: Renderer = (ctx, cx, cy, r, anim, pal) => {
  const { t, level } = anim
  const angle4D = t * 0.4
  const vertices4D: [number,number,number,number][] = []
  for (let i = 0; i < 16; i++) vertices4D.push([(i&1)?1:-1,(i&2)?1:-1,(i&4)?1:-1,(i&8)?1:-1])
  const project = ([x,y,z,w]: [number,number,number,number]): [number,number] => {
    const cosA=Math.cos(angle4D),sinA=Math.sin(angle4D)
    const x2=x*cosA-w*sinA,w2=x*sinA+w*cosA
    const cosB=Math.cos(angle4D*0.7),sinB=Math.sin(angle4D*0.7)
    const y2=y*cosB-z*sinB,z2=y*sinB+z*cosB
    const wProj=2/(3-w2*0.5)
    const x3=x2*wProj,y3=y2*wProj,z3=z2*wProj
    const ang3=anim.rotY
    return [cx+(x3*Math.cos(ang3)-z3*Math.sin(ang3))*r*0.38,cy+y3*r*0.38]
  }
  const pts=vertices4D.map(project)
  const edges:[number,number][]=[]
  for(let i=0;i<16;i++)for(let j=i+1;j<16;j++){const d=i^j;if(d&&!(d&(d-1)))edges.push([i,j])}
  edges.forEach(([a,b])=>{
    const[ax,ay]=pts[a],[bx,by]=pts[b]
    ctx.strokeStyle=rgba(pal.outer,0.4+level*0.4);ctx.lineWidth=1+level
    ctx.beginPath();ctx.moveTo(ax,ay);ctx.lineTo(bx,by);ctx.stroke()
  })
  pts.forEach(([px,py])=>{
    ctx.fillStyle=rgba(pal.mid,0.9);ctx.beginPath();ctx.arc(px,py,2.5+level*1.5,0,Math.PI*2);ctx.fill()
  })
}

const renderAuroraShape: Renderer = (ctx, cx, cy, r, anim, pal) => {
  const { t, level } = anim
  const bands = 6
  for (let b = 0; b < bands; b++) {
    const frac = b / bands, yOff = -r * 0.55 + frac * r * 1.1
    const amplitude = r * (0.18 + (b % 3) * 0.09) * (1 + level * 0.5)
    const hue = (b / bands) * 180 + 120
    ctx.beginPath()
    for (let i = 0; i <= 100; i++) {
      const frac2 = i / 100, x = cx - r * 0.9 + frac2 * r * 1.8
      const y = cy + yOff + Math.sin(frac2 * Math.PI * (2 + b * 0.4) + t * (0.5 + b * 0.1)) * amplitude
      i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y)
    }
    const alpha = (0.3 + (1 - frac) * 0.5) * (0.5 + level * 0.5)
    ctx.strokeStyle = `hsla(${hue},100%,65%,${alpha})`; ctx.lineWidth = 2 + (bands - b) * 0.5; ctx.stroke()
  }
}

const renderStarburst: Renderer = (ctx, cx, cy, r, anim, pal) => {
  const { t, level } = anim
  const spikes = 16
  for (let i = 0; i < spikes; i++) {
    const angle = (i / spikes) * Math.PI * 2 + t * 0.2
    const len = r * (0.35 + (Math.sin(t * 2 + i * 0.7) * 0.5 + 0.5) * 0.5) * (1 + level * 0.4)
    const width = r * 0.035 * (1 + level * 0.3), perp = angle + Math.PI / 2
    const x1=cx+Math.cos(perp)*width,y1=cy+Math.sin(perp)*width
    const x2=cx-Math.cos(perp)*width,y2=cy-Math.sin(perp)*width
    const tipX=cx+Math.cos(angle)*len,tipY=cy+Math.sin(angle)*len
    const sg=ctx.createLinearGradient(cx,cy,tipX,tipY)
    sg.addColorStop(0,rgba(pal.mid,(0.4+(i%3)*0.2+level*0.3)*0.9));sg.addColorStop(1,rgba(pal.outer,0))
    ctx.fillStyle=sg;ctx.beginPath();ctx.moveTo(x1,y1);ctx.lineTo(tipX,tipY);ctx.lineTo(x2,y2);ctx.closePath();ctx.fill()
  }
  const cg=ctx.createRadialGradient(cx,cy,0,cx,cy,r*0.16)
  cg.addColorStop(0,'#ffffff');cg.addColorStop(0.5,pal.mid);cg.addColorStop(1,'rgba(0,0,0,0)')
  ctx.fillStyle=cg;ctx.beginPath();ctx.arc(cx,cy,r*0.16,0,Math.PI*2);ctx.fill()
}

const renderCymatics: Renderer = (ctx, cx, cy, r, anim, pal) => {
  const { t, level } = anim
  const mode1 = 3 + Math.floor(level * 2), mode2 = 2 + Math.floor(level * 1.5)
  ctx.beginPath()
  for (let i = 0; i <= 300; i++) {
    const theta = (i / 300) * Math.PI * 2
    const val = Math.cos(mode1 * theta + t) + Math.cos(mode2 * theta - t * 0.7)
    const rr = r * (0.38 + val * 0.13 * (1 + level * 0.5))
    const x = cx + rr * Math.cos(theta), y = cy + rr * Math.sin(theta)
    i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y)
  }
  ctx.closePath()
  const fill=ctx.createRadialGradient(cx,cy,0,cx,cy,r*0.65)
  fill.addColorStop(0,rgba(pal.outer,0.15+level*0.2));fill.addColorStop(1,rgba(pal.mid,0.05))
  ctx.fillStyle=fill;ctx.fill()
  ctx.strokeStyle=rgba(pal.outer,0.75+level*0.25);ctx.lineWidth=1.5+level*1.5;ctx.stroke()
  const cg=ctx.createRadialGradient(cx,cy,0,cx,cy,r*0.09)
  cg.addColorStop(0,'#ffffff');cg.addColorStop(1,'rgba(0,0,0,0)')
  ctx.fillStyle=cg;ctx.beginPath();ctx.arc(cx,cy,r*0.09,0,Math.PI*2);ctx.fill()
}

const renderWormhole: Renderer = (ctx, cx, cy, r, anim, pal) => {
  const { t, level } = anim
  const rings = 20
  for (let i = 0; i < rings; i++) {
    const frac = i / rings, perspective = 1 / (1 + frac * 3)
    const tunnelR = r * frac * (1 + level * 0.2)
    const alpha = (1 - frac) * (0.6 + level * 0.4)
    const spin = frac * Math.PI * 4 + t * (1 - frac) * 2
    ctx.save(); ctx.translate(cx, cy); ctx.rotate(spin); ctx.scale(perspective, perspective)
    ctx.strokeStyle=rgba(frac<0.5?pal.outer:pal.particle1,alpha);ctx.lineWidth=1+(1-frac)*2;ctx.beginPath()
    for(let j=0;j<=48;j++){
      const a=(j/48)*Math.PI*2
      const x=tunnelR*Math.cos(a)*(1+Math.sin(a*2+t)*0.1)
      const y=tunnelR*Math.sin(a)*0.5*(1+Math.cos(a*3+t*0.7)*0.1)
      j===0?ctx.moveTo(x,y):ctx.lineTo(x,y)
    }
    ctx.stroke(); ctx.restore()
  }
}

const renderMagnetosphere: Renderer = (ctx, cx, cy, r, anim, pal) => {
  const { t, level } = anim
  const lines = 12
  for (let i = 0; i < lines; i++) {
    const rAngle = (i / lines) * Math.PI * 2 + t * 0.15; ctx.beginPath()
    for (let j = 0; j <= 50; j++) {
      const frac = j / 50, phi = frac * Math.PI
      const rr = r * 0.85 * Math.sin(phi) ** 2
      const x = cx + rr * Math.cos(phi * 2 - Math.PI / 2 + rAngle) * Math.cos(rAngle)
      const y = cy + rr * Math.sin(phi * 2 - Math.PI / 2 + rAngle)
      j === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y)
    }
    ctx.strokeStyle=rgba(pal.outer,(0.3+(i%2)*0.2)*(0.5+level*0.5));ctx.lineWidth=0.8+level;ctx.stroke()
  }
  for (let pole = -1; pole <= 1; pole += 2) {
    const py = cy + pole * r * 0.14
    const pg=ctx.createRadialGradient(cx,py,0,cx,py,r*0.11)
    pg.addColorStop(0,rgba(pal.mid,0.9+level*0.1));pg.addColorStop(1,'rgba(0,0,0,0)')
    ctx.fillStyle=pg;ctx.beginPath();ctx.arc(cx,py,r*0.11,0,Math.PI*2);ctx.fill()
  }
}

const renderRadial: Renderer = (ctx, cx, cy, r, anim, pal) => {
  const { t, level } = anim
  const sweepAngle = (t * 0.8) % (Math.PI * 2)
  for (let ring = 1; ring <= 4; ring++) {
    ctx.strokeStyle=rgba(pal.outer,0.15);ctx.lineWidth=0.8
    ctx.beginPath();ctx.arc(cx,cy,r*(ring/4),0,Math.PI*2);ctx.stroke()
  }
  ctx.strokeStyle=rgba(pal.outer,0.15);ctx.lineWidth=0.8
  ctx.beginPath();ctx.moveTo(cx-r*0.9,cy);ctx.lineTo(cx+r*0.9,cy);ctx.stroke()
  ctx.beginPath();ctx.moveTo(cx,cy-r*0.9);ctx.lineTo(cx,cy+r*0.9);ctx.stroke()
  ctx.save(); ctx.translate(cx,cy); ctx.rotate(sweepAngle)
  const arcGrad=ctx.createRadialGradient(0,0,0,0,0,r*0.9)
  arcGrad.addColorStop(0,rgba(pal.outer,0.6+level*0.4));arcGrad.addColorStop(1,rgba(pal.outer,0))
  ctx.fillStyle=arcGrad;ctx.beginPath();ctx.moveTo(0,0);ctx.arc(0,0,r*0.9,-0.4,0);ctx.closePath();ctx.fill()
  ctx.restore()
  for (let i = 0; i < 6; i++) {
    const pingAngle=(sweepAngle-i*0.15+Math.PI*2)%(Math.PI*2)
    const pingR=r*(0.18+(i*0.13)%0.65)
    const alpha=(1-i/6)*(0.4+level*0.5)
    const px=cx+pingR*Math.cos(pingAngle),py=cy+pingR*Math.sin(pingAngle)
    ctx.fillStyle=rgba(pal.mid,alpha);ctx.beginPath();ctx.arc(px,py,3-i*0.3,0,Math.PI*2);ctx.fill()
  }
  ctx.fillStyle=rgba(pal.outer,1);ctx.beginPath();ctx.arc(cx,cy,3+level*2,0,Math.PI*2);ctx.fill()
}

function lerp(a: number, b: number, t: number) { return a + (b - a) * t }
const renderFractal: Renderer = (ctx, cx, cy, r, anim, pal) => {
  const { t, level } = anim
  function drawKoch(x1: number, y1: number, x2: number, y2: number, d: number) {
    if (d === 0) { ctx.beginPath();ctx.moveTo(x1,y1);ctx.lineTo(x2,y2);ctx.stroke();return }
    const qx1=lerp(x1,x2,1/3),qy1=lerp(y1,y2,1/3)
    const qx2=lerp(x1,x2,2/3),qy2=lerp(y1,y2,2/3)
    const angle=Math.atan2(y2-y1,x2-x1)-Math.PI/3
    const len=Math.hypot(x2-x1,y2-y1)/3
    const topX=qx1+Math.cos(angle)*len,topY=qy1+Math.sin(angle)*len
    drawKoch(x1,y1,qx1,qy1,d-1);drawKoch(qx1,qy1,topX,topY,d-1)
    drawKoch(topX,topY,qx2,qy2,d-1);drawKoch(qx2,qy2,x2,y2,d-1)
  }
  const baseR = r * 0.72 * (1 + level * 0.08), rot = t * 0.15
  const pts: [number,number][] = Array.from({length:3},(_,i)=>{
    const a=(i/3)*Math.PI*2+rot-Math.PI/6
    return [cx+baseR*Math.cos(a),cy+baseR*Math.sin(a)]
  })
  ctx.strokeStyle=rgba(pal.outer,0.75+level*0.25);ctx.lineWidth=0.8
  if(pts[0]&&pts[1]&&pts[2]){
    drawKoch(pts[0][0],pts[0][1],pts[1][0],pts[1][1],3)
    drawKoch(pts[1][0],pts[1][1],pts[2][0],pts[2][1],3)
    drawKoch(pts[2][0],pts[2][1],pts[0][0],pts[0][1],3)
  }
  const cg=ctx.createRadialGradient(cx,cy,0,cx,cy,r*0.16)
  cg.addColorStop(0,'#ffffff');cg.addColorStop(0.6,pal.mid);cg.addColorStop(1,'rgba(0,0,0,0)')
  ctx.fillStyle=cg;ctx.beginPath();ctx.arc(cx,cy,r*0.16,0,Math.PI*2);ctx.fill()
}

const renderNeural: Renderer = (ctx, cx, cy, r, anim, pal) => {
  const { t, level } = anim
  const nodeCount = 18
  const nodes: { x: number; y: number; phase: number }[] = []
  for (let i = 0; i < nodeCount; i++) {
    const seed = i * 137.5, rr = r * (0.09 + ((i * 73) % 100) / 100 * 0.75)
    const angle = seed + t * (0.1 + (i % 5) * 0.02)
    nodes.push({ x: cx + rr * Math.cos(angle), y: cy + rr * Math.sin(angle), phase: seed })
  }
  for (let i = 0; i < nodeCount; i++) {
    for (let j = i + 1; j < nodeCount; j++) {
      const a = nodes[i], b = nodes[j], dist = Math.hypot(a.x - b.x, a.y - b.y)
      if (dist < r * 0.55) {
        const pulse = Math.sin(t * 2 + (a.phase + b.phase) * 0.01) * 0.5 + 0.5
        const alpha = (1 - dist / (r * 0.55)) * pulse * (0.4 + level * 0.5)
        ctx.strokeStyle=rgba(pal.outer,alpha);ctx.lineWidth=0.5+pulse*1.5
        ctx.beginPath();ctx.moveTo(a.x,a.y);ctx.lineTo(b.x,b.y);ctx.stroke()
        const pf=(t*0.5+(i+j)*0.1)%1
        const sigX=a.x+(b.x-a.x)*pf,sigY=a.y+(b.y-a.y)*pf
        ctx.fillStyle=rgba(pal.mid,alpha*1.5);ctx.beginPath();ctx.arc(sigX,sigY,2+level*1.5,0,Math.PI*2);ctx.fill()
      }
    }
  }
  nodes.forEach((n,i)=>{
    const activation=Math.abs(Math.sin(t*(1.5+i*0.3)+n.phase))
    const nr=3+activation*4*(1+level)
    const ng=ctx.createRadialGradient(n.x,n.y,0,n.x,n.y,nr*2)
    ng.addColorStop(0,rgba(pal.mid,0.8+activation*0.2));ng.addColorStop(1,'rgba(0,0,0,0)')
    ctx.fillStyle=ng;ctx.beginPath();ctx.arc(n.x,n.y,nr*2,0,Math.PI*2);ctx.fill()
    ctx.fillStyle=i===0?'#ffffff':rgba(pal.outer,0.9)
    ctx.beginPath();ctx.arc(n.x,n.y,nr,0,Math.PI*2);ctx.fill()
  })
}

// ─── Renderer map ────────────────────────────────────────────────────────────
const RENDERERS: Record<NucleusType, Renderer> = {
  stellar: renderStellar, pulsar: renderPulsar, vortex: renderVortex,
  crystal: renderCrystal, plasma: renderPlasma, dna: renderDNA,
  mandala: renderMandala, nebula: renderNebula, torus: renderTorus,
  blackhole: renderBlackhole, quantum: renderQuantum, atom: renderAtom,
  resonance: renderResonance, prism: renderPrism, helix: renderHelixShape,
  supernova: renderSupernova, tesseract: renderTesseract, aurora: renderAuroraShape,
  starburst: renderStarburst, cymatics: renderCymatics, wormhole: renderWormhole,
  magnetosphere: renderMagnetosphere, radial: renderRadial, fractal: renderFractal,
  neural: renderNeural,
}

// ─── Component ───────────────────────────────────────────────────────────────
export const HelixNucleus: React.FC<HelixNucleusProps> = ({
  state,
  audioLevel,
  size = 460,
  className,
  accentColor = '#ee6018',
  nucleusType = 'stellar',
  colorScheme = 'default',
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const animFrameRef = useRef<number | null>(null)
  const stateRef = useRef<VoiceState>(state)
  const targetLevelRef = useRef(0)
  stateRef.current = state
  targetLevelRef.current = Math.max(0, Math.min(1, audioLevel))
  const animRef = useRef<AnimState>({ t: 0, rotY: 0, rotX: 0.2, pulse: 0, level: 0, morph: 0, speed: 1 })

  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas) return
    const ctx = canvas.getContext('2d', { alpha: true })
    if (!ctx) return

    const dpr = window.devicePixelRatio || 1
    canvas.width = Math.round(size * dpr)
    canvas.height = Math.round(size * dpr)
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)

    // radius = slightly less than half so clip circle has padding
    const r = size * 0.46

    const render = () => {
      const anim = animRef.current
      const currentState = stateRef.current
      const targetLevel = targetLevelRef.current

      anim.level += (targetLevel - anim.level) * 0.22

      const voiceDetected = currentState === 'LISTENING' && targetLevel >= 0.2
      anim.morph += ((voiceDetected ? 1 : 0) - anim.morph) * (voiceDetected ? 0.18 : 0.12)

      let speed = 1.0
      if (currentState === 'THINKING' || currentState === 'PROCESSING') speed = 2.4
      else if (currentState === 'SPEAKING') speed = 1.3
      else if (currentState === 'MUTED') speed = 0.35
      else if (currentState === 'ERROR') speed = 0.5
      else if (currentState === 'AWAITING_CONFIRMATION') speed = 0.7
      anim.speed = speed

      anim.t += 0.016 * speed
      anim.rotY += 0.005 * speed
      anim.pulse += 0.035 * speed

      const W = size, H = size, cx = W / 2, cy = H / 2
      ctx.clearRect(0, 0, W, H)
      ctx.save()

      // ── CLIP TO CIRCLE — eliminates rectangular background ───────────────
      ctx.beginPath()
      ctx.arc(cx, cy, r, 0, Math.PI * 2)
      ctx.clip()

      // build palette
      let pal: Palette = colorScheme === 'default'
        ? { ...COLOR_SCHEMES.default, outer: accentColor, haze: rgba(accentColor, 0.3), particle1: accentColor }
        : { ...COLOR_SCHEMES[colorScheme] }

      // per-state palette overrides
      if (currentState === 'MUTED') {
        pal = { center: '#eceff1', mid: '#90a4ae', outer: '#455a64', haze: 'rgba(69,90,100,0.3)', particle1: '#90a4ae', particle2: '#cfd8dc' }
      } else if (currentState === 'ERROR') {
        pal = { center: '#fff', mid: '#ff8a80', outer: '#d50000', haze: 'rgba(213,0,0,0.3)', particle1: '#ff5252', particle2: '#ff8a80' }
      } else if (currentState === 'LISTENING') {
        // tint towards green but keep identity
        pal = { ...pal, mid: '#a5d6a7', particle2: '#c8e6c9' }
      } else if (currentState === 'THINKING' || currentState === 'PROCESSING') {
        pal = { ...pal, mid: '#ffe57f' }
      }

      // 1. State background haze
      drawStateBackground(ctx, cx, cy, r, anim, currentState)

      // 2. Main nucleus renderer
      const renderer = RENDERERS[nucleusType] ?? RENDERERS.stellar
      renderer(ctx, cx, cy, r, anim, pal)

      // 3. State overlay effects
      drawStateOverlay(ctx, cx, cy, r, anim, currentState)

      // 4. Voice threshold waveform (LISTENING + audio)
      if (anim.morph > 0.001) {
        ctx.save()
        ctx.globalAlpha = anim.morph
        ctx.globalCompositeOperation = 'screen'
        const lineWidth = Math.min(W * 0.78, r * 2.1)
        const lineH = Math.max(2, 2 + anim.level * 13)
        const left = cx - lineWidth / 2
        const lineGrad = ctx.createLinearGradient(left, cy, left + lineWidth, cy)
        lineGrad.addColorStop(0, 'rgba(160,202,146,0)')
        lineGrad.addColorStop(0.18, 'rgba(160,202,146,0.82)')
        lineGrad.addColorStop(0.5, '#f4fff0')
        lineGrad.addColorStop(0.82, 'rgba(160,202,146,0.82)')
        lineGrad.addColorStop(1, 'rgba(160,202,146,0)')
        ctx.strokeStyle = lineGrad; ctx.lineWidth = lineH; ctx.lineCap = 'round'
        ctx.beginPath()
        for (let idx = 0; idx <= 48; idx++) {
          const prog = idx / 48, x = left + prog * lineWidth
          const env = Math.sin(prog * Math.PI) ** 0.7
          const wave = Math.sin(prog * Math.PI * 8 + anim.pulse * 1.8)
          const y = cy + wave * lineH * 1.8 * env
          idx === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y)
        }
        ctx.stroke()
        ctx.restore()
      }

      ctx.restore() // end clip
      animFrameRef.current = requestAnimationFrame(render)
    }

    render()
    return () => {
      if (animFrameRef.current) { cancelAnimationFrame(animFrameRef.current); animFrameRef.current = null }
    }
  }, [size, accentColor, nucleusType, colorScheme])

  return (
    <div
      className={className}
      style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', position: 'relative', width: size, height: size }}
    >
      <canvas ref={canvasRef} style={{ width: size, height: size, display: 'block' }} aria-hidden="true" />
    </div>
  )
}

export const NUCLEUS_TYPES: NucleusType[] = [
  'stellar','pulsar','vortex','crystal','plasma','dna','mandala','nebula','torus','blackhole',
  'quantum','atom','resonance','prism','helix','supernova','tesseract','aurora','starburst',
  'cymatics','wormhole','magnetosphere','radial','fractal','neural',
]

export const NUCLEUS_COLOR_SCHEMES: NucleusColorScheme[] = [
  'default','fire','ice','emerald','violet','gold','rose','storm','neon','aurora',
]

export const NUCLEUS_META: Record<NucleusType, { label: string; description: string }> = {
  stellar:       { label: 'Stellar',        description: 'Esfera wireframe con anillos orbitales' },
  pulsar:        { label: 'Pulsar',          description: 'Pulsar con beam energético' },
  vortex:        { label: 'Vortex',          description: 'Espiral hiperbólica convergente' },
  crystal:       { label: 'Crystal',         description: 'Poliedro facetado 3D giratorio' },
  plasma:        { label: 'Plasma',          description: 'Plasma blobby fluido' },
  dna:           { label: 'DNA',             description: 'Doble hélice molecular' },
  mandala:       { label: 'Mandala',         description: 'Flor geométrica de capas' },
  nebula:        { label: 'Nebula',          description: 'Nube estelar de partículas' },
  torus:         { label: 'Torus',           description: 'Toroide wireframe 3D' },
  blackhole:     { label: 'Black Hole',      description: 'Singularidad con disco de acreción' },
  quantum:       { label: 'Quantum',         description: 'Nube cuántica con interferencia' },
  atom:          { label: 'Atom',            description: 'Átomo con electrones orbitales' },
  resonance:     { label: 'Resonance',       description: 'Patrones de Chladni acústicos' },
  prism:         { label: 'Prism',           description: 'Refracción de prisma multicolor' },
  helix:         { label: 'Helix',           description: 'Hélice triple flotante' },
  supernova:     { label: 'Supernova',       description: 'Onda de choque expansiva' },
  tesseract:     { label: 'Tesseract',       description: 'Hipercubo 4D proyectado' },
  aurora:        { label: 'Aurora',          description: 'Aurora boreal sinusoidal' },
  starburst:     { label: 'Starburst',       description: 'Destellos de estrella fracturados' },
  cymatics:      { label: 'Cymatics',        description: 'Figura de Chladni reactiva al audio' },
  wormhole:      { label: 'Wormhole',        description: 'Túnel espiral con perspectiva' },
  magnetosphere: { label: 'Magnetosphere',   description: 'Campo magnético dipolar' },
  radial:        { label: 'Radial',          description: 'Radar/sonar pulsante' },
  fractal:       { label: 'Fractal',         description: 'Copo de nieve fractal (Koch)' },
  neural:        { label: 'Neural',          description: 'Red neuronal viva con pulsos' },
}
