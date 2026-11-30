import { useEffect, useState } from 'react'
import type { HelixSettings, ToolRoutingKpi } from '../../../types/global'
import '../Toolbox.css'

interface Props {
  settings: HelixSettings
  onSave: (partial: Partial<HelixSettings>) => Promise<void>
}

export default function ExperimentalSection({ settings, onSave }: Props) {
  const mode = settings.tool_routing_mode ?? 'v2'
  const [history, setHistory] = useState<ToolRoutingKpi[]>(() => {
    try {
      const stored = JSON.parse(localStorage.getItem('helix_tool_routing_kpi_history') || '[]')
      return Array.isArray(stored) ? stored.slice(-24) : []
    } catch {
      return []
    }
  })
  const [kpis, setKpis] = useState<Partial<Record<'v1' | 'v2', ToolRoutingKpi>>>(() => {
    const latest: Partial<Record<'v1' | 'v2', ToolRoutingKpi>> = {}
    for (const item of history) {
      if (item && (item.engine === 'v1' || item.engine === 'v2')) {
        latest[item.engine] = item
      }
    }
    return latest
  })

  useEffect(() => {
    const cleanup = window.helix.onToolRoutingKpi((event) => {
      if (event.engine !== 'v1' && event.engine !== 'v2') return
      setKpis((current) => ({ ...current, [event.engine]: event }))
      setHistory((current) => {
        const next = [...current, event].slice(-24)
        try { localStorage.setItem('helix_tool_routing_kpi_history', JSON.stringify(next)) } catch { /* optional cache */ }
        return next
      })
    })
    return cleanup
  }, [])

  const formatMs = (value: number | undefined) => value === undefined ? '—' : `${Math.round(value)} ms`
  const formatTokens = (value: number | null | undefined) => value == null ? '—' : value.toLocaleString()
  const speedWinner = kpis.v1 && kpis.v2
    ? (kpis.v1.total_ms <= kpis.v2.total_ms ? 'v1' : 'v2')
    : null
  const efficiencyWinner = kpis.v1 && kpis.v2
    ? ((kpis.v1.schema_reduction_pct ?? 0) >= (kpis.v2.schema_reduction_pct ?? 0) ? 'v1' : 'v2')
    : null

  const renderChart = (title: string, value: (kpi: ToolRoutingKpi) => number, lowerIsBetter = false) => {
    const samples = (['v1', 'v2'] as const).map((engine) => ({
      engine,
      points: history.filter((item) => item.engine === engine).slice(-12),
    }))
    const all = samples.flatMap((sample) => sample.points.map(value)).filter(Number.isFinite)
    const min = all.length ? Math.min(...all) : 0
    const max = all.length ? Math.max(...all) : 1
    const range = Math.max(1, max - min)
    const color: Record<'v1' | 'v2', string> = { v1: '#ee6018', v2: '#a0ca92' }
    return (
      <div className="toolbox-card experimental-chart" key={title}>
        <div className="experimental-chart__title">{title} {lowerIsBetter ? '↓' : '↑'}</div>
        <svg viewBox="0 0 420 150" role="img" aria-label={title}>
          <line x1="28" y1="14" x2="28" y2="128" />
          <line x1="28" y1="128" x2="408" y2="128" />
          {samples.map(({ engine, points }) => {
            const coords = points.map((point, index) => {
              const x = 34 + (index * 366 / Math.max(1, points.length - 1))
              const y = 120 - ((value(point) - min) / range) * 96
              return `${x},${y}`
            }).join(' ')
            return points.length > 0 ? <polyline key={engine} points={coords} fill="none" stroke={color[engine]} strokeWidth="2.5" /> : null
          })}
        </svg>
        <div className="experimental-chart__legend"><span style={{ color: color.v1 }}>● V1</span><span style={{ color: color.v2 }}>● V2</span></div>
      </div>
    )
  }
  const renderKpi = (engine: 'v1' | 'v2', label: string) => {
    const kpi = kpis[engine]
    return (
      <div key={engine} className="toolbox-card" style={{ padding: 14 }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', gap: 10, marginBottom: 10 }}>
          <strong>{label}</strong>
          <span className="text-xs text-muted">Última ejecución observada</span>
        </div>
        {!kpi ? (
          <p className="text-xs text-muted" style={{ margin: 0 }}>Aún no hay una muestra de este motor.</p>
        ) : (
          <>
          <div className="experimental-kpi-grid">
            <div><span>Router</span><strong>{formatMs(kpi.phases_ms.router)}</strong></div>
            <div><span>Schemas</span><strong>{formatMs(kpi.phases_ms.schema)}</strong></div>
            <div><span>Proveedor</span><strong>{formatMs(kpi.phases_ms.provider)}</strong></div>
            <div><span>Total</span><strong>{formatMs(kpi.total_ms)}</strong></div>
            <div><span>Llamadas LLM</span><strong>{kpi.provider_calls}</strong></div>
            <div><span>Herramientas ofrecidas</span><strong>{kpi.offered_tools}</strong></div>
            <div><span>Reducción de catálogo</span><strong>{kpi.schema_reduction_pct === undefined ? '—' : `${kpi.schema_reduction_pct}%`}</strong></div>
            <div><span>Tokens entrada</span><strong>{formatTokens(kpi.tokens?.prompt)}</strong></div>
            <div><span>Tokens salida</span><strong>{formatTokens(kpi.tokens?.completion)}</strong></div>
            <div><span>Tokens total</span><strong>{formatTokens(kpi.tokens?.total)}</strong></div>
          </div>
          <div className="experimental-tools-offered">
            <span>Herramientas en la llamada</span>
            <div className="experimental-tools-offered__list">
              {(kpi.offered_tool_names ?? []).length > 0
                ? kpi.offered_tool_names!.map((tool) => <code key={tool}>{tool}</code>)
                : <em>Sin herramientas registradas</em>}
            </div>
          </div>
          </>
        )}
      </div>
    )
  }
  return (
    <section className="toolbox-section" aria-labelledby="experimental-routing-title">
      <div className="toolbox-section__header">
        <div>
          <p className="eyebrow">Experimental</p>
          <h2 id="experimental-routing-title">Tool routing engine</h2>
          <p className="text-muted">
            Elige cómo HELIX prepara las herramientas antes de entregárselas al proveedor LLM.
            El proveedor sigue tomando la decisión final.
          </p>
        </div>
        <span className="cap-badge" style={{ color: 'var(--orange)', borderColor: 'var(--orange)' }}>
          {mode === 'v2' ? 'V2 activo' : 'V1 activo'}
        </span>
      </div>

      <div className="toolbox-card" style={{ marginTop: 18 }}>
        <div style={{ display: 'grid', gap: 10 }}>
          <label className="form-label" htmlFor="tool-routing-mode">Motor de selección</label>
          <select
            id="tool-routing-mode"
            className="form-input"
            value={mode}
            onChange={(event) => void onSave({ tool_routing_mode: event.target.value as 'v1' | 'v2' })}
          >
            <option value="v2">V2 · Capabilities + set estable (recomendado)</option>
            <option value="v1">V1 · Selector actual (compatibilidad)</option>
          </select>
          <p className="text-xs text-muted" style={{ margin: 0 }}>
            V2 reduce schemas irrelevantes y conserva familias durante la tarea. V1 permanece disponible
            para comparar resultados y latencia; no cambia el proveedor, el modelo ni los permisos.
          </p>
        </div>
      </div>
      <div style={{ marginTop: 18 }}>
        <div className="toolbox-section__header" style={{ marginBottom: 10 }}>
          <div>
            <p className="eyebrow">KPIs observados</p>
            <p className="text-muted">Se registra cada ejecución de cada motor para comparar tiempo y eficiencia reales en tiempo real.</p>
          </div>
        </div>
        <div className="experimental-kpi-grid experimental-kpi-grid--cards">
          {renderKpi('v1', 'Motor V1')}
          {renderKpi('v2', 'Motor V2')}
        </div>
        <div className="experimental-winners">
          <div><span>Ganador en velocidad</span><strong>{speedWinner ? `Motor ${speedWinner.toUpperCase()}` : 'Pendiente de comparar'}</strong></div>
          <div><span>Ganador en eficiencia</span><strong>{efficiencyWinner ? `Motor ${efficiencyWinner.toUpperCase()}` : 'Pendiente de comparar'}</strong></div>
        </div>
        <div className="experimental-charts">
          {renderChart('Latencia total', (kpi) => kpi.total_ms, true)}
          {renderChart('Reducción de schemas', (kpi) => kpi.schema_reduction_pct ?? 0)}
        </div>
      </div>
    </section>
  )
}
