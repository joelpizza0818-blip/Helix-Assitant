import chalk from 'chalk';

export interface SidebarTelemetry {
  open: boolean;
  provider: string;
  model: string;
  promptTokens: number;
  completionTokens: number;
  totalTokens: number;
  providerRemaining: string;
  routingMode: 'v1' | 'v2';
  compactedCount: number;
  goalActive: boolean;
  goalPaused: boolean;
}

export function renderCollapsibleSidebar(telemetry: SidebarTelemetry): void {
  if (!telemetry.open || !process.stdout.isTTY) return;
  const cols = process.stdout.columns || 80;
  if (cols < 72) return;

  const width = 32;
  const startCol = Math.max(1, cols - width);
  const bg = chalk.bgHex('#141417');
  const pad = (text: string, visibleLen: number) =>
    `${text}${' '.repeat(Math.max(0, width - 2 - visibleLen))}`;

  const lines: string[] = [
    bg(` ${chalk.hex('#EE6018').bold(pad('⬡ HELIX PANEL', 13))} `),
    bg(` ${chalk.gray(pad('─'.repeat(28), 28))} `),
    bg(` ${chalk.hex('#EE6018')('Proveedor:')} ${chalk.white(pad(telemetry.provider.slice(0, 17), 11 + Math.min(17, telemetry.provider.length)))} `),
    bg(` ${chalk.hex('#EE6018')('Modelo:')}    ${chalk.white(pad(telemetry.model.slice(0, 17), 11 + Math.min(17, telemetry.model.length)))} `),
    bg(` ${chalk.hex('#EE6018')('Tokens:')}    ${chalk.white(pad(`${telemetry.totalTokens} (${telemetry.promptTokens}↑/${telemetry.completionTokens}↓)`.slice(0, 17), 11 + Math.min(17, `${telemetry.totalTokens} (${telemetry.promptTokens}↑/${telemetry.completionTokens}↓)`.length)))} `),
    bg(` ${chalk.hex('#EE6018')('Restante:')}  ${chalk.green(pad(telemetry.providerRemaining.slice(0, 17), 11 + Math.min(17, telemetry.providerRemaining.length)))} `),
    bg(` ${chalk.hex('#EE6018')('Motor:')}     ${chalk.white(pad(`${telemetry.routingMode.toUpperCase()} · compact:${telemetry.compactedCount}`, 11 + `${telemetry.routingMode.toUpperCase()} · compact:${telemetry.compactedCount}`.length))} `),
  ];

  if (telemetry.goalActive) {
    const goalText = telemetry.goalPaused ? 'PAUSADO (k reanuda)' : 'ACTIVO (k pausa/esc)';
    lines.push(bg(` ${chalk.bgHex('#EE6018').black.bold(pad(`*GOAL: ${goalText}`, 7 + goalText.length))} `));
  }

  lines.push(bg(` ${chalk.gray(pad('/sidebar para ocultar', 21))} `));

  let seq = '\x1b[s';
  for (let i = 0; i < lines.length; i++) {
    seq += `\x1b[${i + 1};${startCol}H${lines[i]}`;
  }
  seq += '\x1b[u';
  process.stdout.write(seq);
}
