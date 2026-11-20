import React from 'react'
import { Blobatar } from '@blobatar/react'
import { _layout } from 'blobatar'

export function getSubagentColor(nameOrSeed: string, explicitColor?: string): string {
  if (explicitColor && /^#[0-9a-fA-F]{3,8}$/.test(explicitColor)) {
    return explicitColor
  }
  try {
    const layout = _layout(nameOrSeed || 'agent')
    return layout.palette?.head || '#ee6018'
  } catch {
    return explicitColor || '#ee6018'
  }
}

interface SubagentAvatarProps {
  name: string
  color?: string
  size?: number
  className?: string
  animate?: 'hover' | 'always'
}

export function SubagentAvatar({
  name,
  color,
  size = 32,
  className = '',
  animate = 'hover',
}: SubagentAvatarProps) {
  const effectiveColor = getSubagentColor(name, color)

  return (
    <div
      className={`subagent-blobatar-avatar ${className}`}
      style={{
        width: size,
        height: size,
        display: 'inline-flex',
        alignItems: 'center',
        justifyContent: 'center',
        borderRadius: Math.round(size * 0.28),
        overflow: 'hidden',
        background: `color-mix(in srgb, ${effectiveColor} 15%, transparent)`,
        border: `1px solid color-mix(in srgb, ${effectiveColor} 40%, transparent)`,
        flexShrink: 0,
      }}
      title={name}
    >
      <Blobatar
        name={name || 'subagent'}
        size={size}
        palette={{ head: effectiveColor }}
        animate={animate}
      />
    </div>
  )
}

export default SubagentAvatar
