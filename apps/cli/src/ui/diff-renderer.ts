import chalk from 'chalk';

export function formatCodeDiff(diffText: string, plain: boolean = false): string {
  const lines = diffText.replace(/\r\n/g, '\n').split('\n');
  return lines
    .map((line) => {
      if (plain) return `  ${line}`;
      if (line.startsWith('+++') || line.startsWith('---')) {
        return `  ${chalk.bold.gray(line)}`;
      }
      if (line.startsWith('@@')) {
        return `  ${chalk.cyan(line)}`;
      }
      if (line.startsWith('+')) {
        return `  ${chalk.bgHex('#122b1a').greenBright(line)}`;
      }
      if (line.startsWith('-')) {
        return `  ${chalk.bgHex('#2d1316').redBright(line)}`;
      }
      return `  ${chalk.gray(line)}`;
    })
    .join('\n');
}

export function extractDiffFromToolPayload(payload: Record<string, unknown>): string | null {
  const candidates = [payload.diff, payload.patch, payload.unified_diff];
  for (const candidate of candidates) {
    if (typeof candidate === 'string' && candidate.trim()) {
      return candidate;
    }
  }
  const output = payload.output;
  if (output && typeof output === 'object') {
    const record = output as Record<string, unknown>;
    for (const key of ['diff', 'patch', 'unified_diff']) {
      if (typeof record[key] === 'string' && (record[key] as string).trim()) {
        return record[key] as string;
      }
    }
  }
  return null;
}

export function summarizeLongPrompt(text: string, maxInlineLines = 3, maxInlineChars = 260): string {
  const normalized = text.replace(/\r\n/g, '\n');
  const lines = normalized.split('\n');
  if (lines.length >= maxInlineLines || normalized.length >= maxInlineChars) {
    return `[ ${lines.length} lines ]`;
  }
  return normalized;
}
