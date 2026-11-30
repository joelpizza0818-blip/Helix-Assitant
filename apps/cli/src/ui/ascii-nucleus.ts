export type NucleusType =
  | 'stellar' | 'pulsar' | 'vortex' | 'crystal' | 'plasma'
  | 'dna' | 'mandala' | 'nebula' | 'torus' | 'blackhole'
  | 'quantum' | 'atom' | 'resonance' | 'prism' | 'helix'
  | 'supernova' | 'tesseract' | 'aurora' | 'starburst' | 'cymatics'
  | 'wormhole' | 'magnetosphere' | 'radial' | 'fractal' | 'neural';

export type NucleusColorScheme =
  | 'default' | 'fire' | 'ice' | 'emerald' | 'violet'
  | 'gold' | 'rose' | 'storm' | 'neon' | 'aurora';

export type NucleusState =
  | 'IDLE' | 'LISTENING' | 'SPEAKING' | 'THINKING' | 'PROCESSING'
  | 'AWAITING_CONFIRMATION' | 'MUTED' | 'ERROR' | 'INTERRUPTED';

export interface AsciiNucleus {
  id: string;
  aliases: string[];
  type: NucleusType;
  colorScheme: NucleusColorScheme;
  state: NucleusState;
  audioLevel: number;
}

export interface CollaborationAgent {
  id: string;
  name: string;
}

interface Palette {
  center: string;
  mid: string;
  outer: string;
}

type NucleusForm =
  | 'shell' | 'beam' | 'spiral' | 'facets' | 'cloud' | 'helix'
  | 'radial' | 'torus' | 'blackhole' | 'orbit' | 'curtain' | 'network';

interface Pattern {
  form: NucleusForm;
  rings: number;
  arms: number;
  spokes: number;
  warp: number;
  density: number;
  speed: number;
}

const PALETTES: Record<NucleusColorScheme, Palette> = {
  default: { center: '#ffffff', mid: '#ffea79', outer: '#ee6018' },
  fire: { center: '#fff8e1', mid: '#ff6d00', outer: '#d50000' },
  ice: { center: '#e3f2fd', mid: '#40c4ff', outer: '#0091ea' },
  emerald: { center: '#f1f8e9', mid: '#69f0ae', outer: '#00c853' },
  violet: { center: '#f3e5f5', mid: '#ea80fc', outer: '#aa00ff' },
  gold: { center: '#fffde7', mid: '#ffd740', outer: '#ff6f00' },
  rose: { center: '#fce4ec', mid: '#ff80ab', outer: '#e91e63' },
  storm: { center: '#eceff1', mid: '#90a4ae', outer: '#455a64' },
  neon: { center: '#f9ffe7', mid: '#ccff00', outer: '#76ff03' },
  aurora: { center: '#ffffff', mid: '#40ffaa', outer: '#7c4dff' },
};

const STATE_TINTS: Partial<Record<NucleusState, string>> = {
  LISTENING: '#00c853',
  SPEAKING: '#ee6018',
  THINKING: '#00bcd4',
  PROCESSING: '#00bcd4',
  AWAITING_CONFIRMATION: '#ffb400',
  ERROR: '#d50000',
  INTERRUPTED: '#aa00ff',
};

const PATTERNS: Record<NucleusType, Pattern> = {
  stellar: { form: 'shell', rings: 11, arms: 1, spokes: 7, warp: 0.4, density: 0.11, speed: 0.7 },
  pulsar: { form: 'beam', rings: 15, arms: 0, spokes: 2, warp: 0.2, density: 0.09, speed: 1.4 },
  vortex: { form: 'spiral', rings: 12, arms: 3, spokes: 4, warp: 0.7, density: 0.1, speed: 1.1 },
  crystal: { form: 'facets', rings: 9, arms: 0, spokes: 6, warp: 0.2, density: 0.1, speed: 0.45 },
  plasma: { form: 'cloud', rings: 8, arms: 2, spokes: 5, warp: 1.2, density: 0.19, speed: 1.5 },
  dna: { form: 'helix', rings: 9, arms: 2, spokes: 3, warp: 0.8, density: 0.08, speed: 0.8 },
  mandala: { form: 'radial', rings: 10, arms: 5, spokes: 12, warp: 0.5, density: 0.1, speed: 0.6 },
  nebula: { form: 'cloud', rings: 6, arms: 4, spokes: 3, warp: 1.5, density: 0.23, speed: 0.55 },
  torus: { form: 'torus', rings: 12, arms: 2, spokes: 4, warp: 0.3, density: 0.08, speed: 0.8 },
  blackhole: { form: 'blackhole', rings: 16, arms: 3, spokes: 2, warp: 0.2, density: 0.09, speed: 1.2 },
  quantum: { form: 'cloud', rings: 14, arms: 2, spokes: 8, warp: 0.9, density: 0.14, speed: 1.7 },
  atom: { form: 'orbit', rings: 8, arms: 3, spokes: 3, warp: 0.4, density: 0.07, speed: 1.05 },
  resonance: { form: 'radial', rings: 13, arms: 4, spokes: 6, warp: 0.9, density: 0.1, speed: 0.7 },
  prism: { form: 'facets', rings: 7, arms: 0, spokes: 3, warp: 0.5, density: 0.13, speed: 0.65 },
  helix: { form: 'helix', rings: 11, arms: 3, spokes: 2, warp: 1.1, density: 0.08, speed: 0.95 },
  supernova: { form: 'radial', rings: 16, arms: 1, spokes: 9, warp: 0.6, density: 0.13, speed: 1.35 },
  tesseract: { form: 'facets', rings: 6, arms: 0, spokes: 4, warp: 0.8, density: 0.09, speed: 0.75 },
  aurora: { form: 'curtain', rings: 7, arms: 2, spokes: 4, warp: 1.3, density: 0.13, speed: 0.9 },
  starburst: { form: 'beam', rings: 10, arms: 0, spokes: 13, warp: 0.3, density: 0.1, speed: 1.1 },
  cymatics: { form: 'shell', rings: 17, arms: 2, spokes: 10, warp: 0.8, density: 0.08, speed: 0.5 },
  wormhole: { form: 'torus', rings: 18, arms: 4, spokes: 3, warp: 0.5, density: 0.09, speed: 1.4 },
  magnetosphere: { form: 'orbit', rings: 7, arms: 2, spokes: 6, warp: 1.0, density: 0.09, speed: 0.6 },
  radial: { form: 'radial', rings: 8, arms: 2, spokes: 16, warp: 0.3, density: 0.1, speed: 0.75 },
  fractal: { form: 'network', rings: 12, arms: 3, spokes: 5, warp: 1.1, density: 0.13, speed: 0.5 },
  neural: { form: 'network', rings: 7, arms: 5, spokes: 4, warp: 1.4, density: 0.16, speed: 0.85 },
};

const COLLAB_NUCLEI: NucleusType[] = [
  'pulsar', 'crystal', 'plasma', 'mandala', 'torus',
  'quantum', 'atom', 'supernova', 'neural', 'wormhole',
];

const COLLAB_SCHEMES: NucleusColorScheme[] = [
  'ice', 'violet', 'emerald', 'gold', 'rose',
  'neon', 'fire', 'storm', 'aurora', 'default',
];

const ANSI_RESET = '\u001b[0m';

function clamp(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, value));
}

function parseHex(hex: string): [number, number, number] {
  const value = hex.slice(1);
  return [
    parseInt(value.slice(0, 2), 16),
    parseInt(value.slice(2, 4), 16),
    parseInt(value.slice(4, 6), 16),
  ];
}

function mixHex(first: string, second: string, amount: number): string {
  const a = parseHex(first);
  const b = parseHex(second);
  const channel = (index: number) => Math.round(a[index] + (b[index] - a[index]) * amount);
  return `#${[0, 1, 2].map((index) => channel(index).toString(16).padStart(2, '0')).join('')}`;
}

function colorFor(energy: number, palette: Palette): string {
  if (energy > 0.68) {
    return mixHex(palette.mid, palette.center, (energy - 0.68) / 0.32);
  }
  return mixHex(palette.outer, palette.mid, energy / 0.68);
}

function statePalette(nucleus: AsciiNucleus): Palette {
  if (nucleus.state === 'MUTED') return PALETTES.storm;

  const base = PALETTES[nucleus.colorScheme];
  const tint = STATE_TINTS[nucleus.state];
  if (!tint) return base;

  return {
    center: mixHex(base.center, tint, 0.12),
    mid: mixHex(base.mid, tint, 0.48),
    outer: mixHex(base.outer, tint, 0.38),
  };
}

function randomAt(x: number, y: number, seed: number): number {
  const value = Math.sin(x * 127.1 + y * 311.7 + seed * 74.7) * 43758.5453;
  return value - Math.floor(value);
}

function matchesPattern(
  pattern: Pattern,
  nx: number,
  ny: number,
  radius: number,
  angle: number,
  time: number,
): boolean {
  const ring = Math.sin(
    radius * pattern.rings * Math.PI
      + Math.sin(angle * pattern.spokes + time * 0.45) * pattern.warp
      + time * pattern.speed,
  );
  const spiral = Math.sin(
    angle * pattern.arms - radius * pattern.rings * 2.2 + time * pattern.speed,
  );
  const spoke = Math.sin(
    angle * pattern.spokes + Math.sin(radius * 8 + time) * pattern.warp,
  );
  const facet = Math.sin(
    (Math.abs(nx) + Math.abs(ny) * 0.58) * pattern.rings * 2 + time * pattern.speed,
  );
  const orbit = Math.sin(
    (nx * nx + ny * ny * 0.34) * pattern.rings * 2.8 + time * pattern.speed,
  );
  const wave = Math.sin(
    nx * pattern.rings * 2 + Math.sin(ny * 6 + time * pattern.speed) * pattern.warp,
  );

  switch (pattern.form) {
    case 'beam':
      return Math.abs(Math.sin(angle * pattern.spokes)) < 0.11 || Math.abs(ring) < 0.2;
    case 'spiral':
      return Math.abs(spiral) < 0.24 || Math.abs(ring) < 0.13;
    case 'facets':
      return Math.abs(facet) < 0.18 || Math.abs(spoke) < 0.13;
    case 'cloud':
      return Math.abs(ring) < 0.16 || Math.abs(spiral) < 0.2;
    case 'helix':
      return Math.abs(nx - Math.sin(ny * pattern.rings + time * pattern.speed) * 0.45) < 0.07
        || Math.abs(nx + Math.sin(ny * pattern.rings + time * pattern.speed) * 0.45) < 0.07;
    case 'radial':
      return Math.abs(ring) < 0.17 || Math.abs(spoke) < 0.13;
    case 'torus':
      return Math.abs(radius - 0.56 - Math.sin(angle * pattern.arms + time) * 0.08) < 0.09;
    case 'blackhole':
      return radius > 0.27
        && (Math.abs(radius - 0.58 - Math.sin(angle * 2 + time) * 0.05) < 0.07
          || Math.abs(spiral) < 0.17);
    case 'orbit':
      return Math.abs(orbit) < 0.13 || Math.abs(spiral) < 0.18;
    case 'curtain':
      return Math.abs(wave) < 0.18 || Math.abs(ring) < 0.13;
    case 'network':
      return Math.abs(ring) < 0.14 || Math.abs(spiral) < 0.2 || randomAt(nx * 17, ny * 17, pattern.spokes) > 0.91;
    case 'shell':
      return Math.abs(ring) < 0.19 || Math.abs(orbit) < 0.13;
  }
}

function glyphFor(energy: number): string {
  if (energy > 0.9) return '@';
  if (energy > 0.76) return '#';
  if (energy > 0.61) return '%';
  if (energy > 0.46) return '*';
  if (energy > 0.31) return '+';
  if (energy > 0.19) return ':';
  return '.';
}

function drawNucleus(
  grid: Array<Array<{ glyph: string; color: string } | null>>,
  nucleus: AsciiNucleus,
  centerX: number,
  centerY: number,
  radiusY: number,
  time: number,
): void {
  const level = clamp(nucleus.audioLevel, 0, 1);
  const activeLevel = nucleus.state === 'SPEAKING' || nucleus.state === 'LISTENING'
    ? level
    : level * 0.25;
  const pulse = 1 + Math.sin(time * 2.5) * 0.012 + activeLevel * 0.035;
  const ry = Math.max(1, Math.round(radiusY * pulse));
  const rx = ry * 2;
  const pattern = PATTERNS[nucleus.type];
  const palette = statePalette(nucleus);
  let seed = 0;
  for (const character of nucleus.id) seed = (seed * 31 + character.charCodeAt(0)) >>> 0;

  for (let dy = -ry; dy <= ry; dy++) {
    const py = centerY + dy;
    if (py < 0 || py >= grid.length) continue;

    for (let dx = -rx; dx <= rx; dx++) {
      const px = centerX + dx;
      if (px < 0 || px >= grid[py].length) continue;

      const nx = dx / rx;
      const ny = dy / ry;
      const radius = Math.sqrt(nx * nx + ny * ny);
      if (radius > 1) continue;

      const angle = Math.atan2(ny, nx);
      const structured = matchesPattern(pattern, nx, ny, radius, angle, time);
      const depth = Math.sqrt(Math.max(0, 1 - radius * radius));
      const cloudChance = pattern.density + depth * 0.06 + activeLevel * 0.1;
      if (!structured && randomAt(dx, dy, seed) > cloudChance) continue;
      if (pattern.form === 'blackhole' && radius < 0.22) continue;

      const energy = clamp(
        0.17 + depth * 0.33 + (structured ? 0.34 : 0.08) + activeLevel * 0.16,
        0,
        1,
      );
      grid[py][px] = { glyph: glyphFor(energy), color: colorFor(energy, palette) };
    }
  }
}

function ansiColor(hex: string): string {
  const [red, green, blue] = parseHex(hex);
  return `\u001b[38;2;${red};${green};${blue}m`;
}

function renderRow(row: Array<{ glyph: string; color: string } | null>): string {
  let last = row.length - 1;
  while (last >= 0 && row[last] === null) last--;

  let output = '';
  let currentColor = '';
  for (let index = 0; index <= last; index++) {
    const cell = row[index];
    if (!cell) {
      if (currentColor) {
        output += ANSI_RESET;
        currentColor = '';
      }
      output += ' ';
      continue;
    }
    if (cell.color !== currentColor) {
      if (currentColor) output += ANSI_RESET;
      output += ansiColor(cell.color);
      currentColor = cell.color;
    }
    output += cell.glyph;
  }

  if (currentColor) output += ANSI_RESET;
  return `${output}\u001b[K`;
}

export function normalizeNucleusState(value: unknown): NucleusState {
  if (typeof value !== 'string') return 'IDLE';
  const state = value.toUpperCase();
  switch (state) {
    case 'LISTENING':
    case 'SPEAKING':
    case 'THINKING':
    case 'PROCESSING':
    case 'AWAITING_CONFIRMATION':
    case 'MUTED':
    case 'ERROR':
    case 'INTERRUPTED':
    case 'IDLE':
      return state;
    default:
      return 'IDLE';
  }
}

export function createCollaborationNuclei(agents: CollaborationAgent[]): AsciiNucleus[] {
  return [
    {
      id: 'user',
      aliases: ['user'],
      type: 'resonance',
      colorScheme: 'emerald',
      state: 'IDLE',
      audioLevel: 0,
    },
    {
      id: 'helix',
      aliases: ['helix'],
      type: 'stellar',
      colorScheme: 'default',
      state: 'IDLE',
      audioLevel: 0,
    },
    ...agents.map((agent, index) => ({
      id: agent.id,
      aliases: [agent.id, agent.name].filter(Boolean),
      type: COLLAB_NUCLEI[index % COLLAB_NUCLEI.length],
      colorScheme: COLLAB_SCHEMES[index % COLLAB_SCHEMES.length],
      state: 'IDLE' as const,
      audioLevel: 0,
    })),
  ];
}

export function renderNucleiFrame(
  nuclei: AsciiNucleus[],
  columns: number,
  rows: number,
  time = 0,
): string {
  const width = clamp(Math.floor(columns) || 80, 1, 300);
  const height = clamp(Math.floor(rows) || 24, 1, 120);
  const grid: Array<Array<{ glyph: string; color: string } | null>> =
    Array.from({ length: height }, () => Array(width).fill(null));

  if (nuclei.length === 1) {
    const radiusY = Math.max(1, Math.min(
      Math.floor((height - 2) * 0.43),
      Math.floor((width - 4) / 4),
    ));
    drawNucleus(grid, nuclei[0], Math.floor(width / 2), Math.floor(height / 2), radiusY, time);
  } else if (nuclei.length > 1) {
    const columnCount = Math.min(
      nuclei.length,
      Math.max(1, Math.ceil(Math.sqrt((nuclei.length * width) / Math.max(1, height * 2)))),
    );
    const rowCount = Math.ceil(nuclei.length / columnCount);
    const cellWidth = width / columnCount;
    const cellHeight = height / rowCount;
    const radiusY = Math.max(1, Math.floor(Math.min(
      (cellHeight - 2) / 2,
      (cellWidth - 2) / 4,
    )));

    nuclei.forEach((nucleus, index) => {
      const column = index % columnCount;
      const row = Math.floor(index / columnCount);
      drawNucleus(
        grid,
        nucleus,
        Math.floor((column + 0.5) * cellWidth),
        Math.floor((row + 0.5) * cellHeight),
        radiusY,
        time,
      );
    });
  }

  return grid.map(renderRow).join('\r\n');
}
