import { execFile } from 'child_process'
import { promisify } from 'util'

const execFileAsync = promisify(execFile)

export interface ElevationStatus {
  platform: NodeJS.Platform
  isElevated: boolean
  canElevate: boolean
}

export interface RelaunchElevatedResult {
  ok: boolean
  cancelled?: boolean
  error?: string
}

function psSingleQuote(value: string): string {
  return `'${value.replace(/'/g, "''")}'`
}

export async function getElevationStatus(
  platform: NodeJS.Platform = process.platform,
): Promise<ElevationStatus> {
  if (platform !== 'win32') {
    const isRoot = typeof process.getuid === 'function' ? process.getuid() === 0 : false
    return { platform, isElevated: isRoot, canElevate: false }
  }

  try {
    await execFileAsync('net', ['session'], { windowsHide: true, timeout: 4000 })
    return { platform, isElevated: true, canElevate: true }
  } catch {
    return { platform, isElevated: false, canElevate: true }
  }
}

export function buildElevatedRelaunchCommand(
  execPath: string,
  args: string[],
  workingDir: string,
): string {
  const quotedExe = psSingleQuote(execPath)
  const quotedCwd = psSingleQuote(workingDir)
  const cleanArgs = args.filter((arg) => arg.length > 0)
  if (cleanArgs.length === 0) {
    return `Start-Process -FilePath ${quotedExe} -WorkingDirectory ${quotedCwd} -Verb RunAs`
  }
  const argArray = cleanArgs.map(psSingleQuote).join(', ')
  return `Start-Process -FilePath ${quotedExe} -ArgumentList @(${argArray}) -WorkingDirectory ${quotedCwd} -Verb RunAs`
}

export async function launchElevatedInstance(
  execPath: string = process.execPath,
  args: string[] = process.argv.slice(1),
  workingDir: string = process.cwd(),
  platform: NodeJS.Platform = process.platform,
): Promise<RelaunchElevatedResult> {
  if (platform !== 'win32') {
    return {
      ok: false,
      error: 'El relanzamiento como Administrador solo está disponible en Windows.',
    }
  }

  const command = buildElevatedRelaunchCommand(execPath, args, workingDir)
  try {
    await execFileAsync(
      'powershell.exe',
      ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-WindowStyle', 'Hidden', '-Command', command],
      { windowsHide: true, timeout: 60000 },
    )
    return { ok: true }
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error)
    const lower = message.toLowerCase()
    if (lower.includes('1223') || lower.includes('canceled') || lower.includes('cancelled')) {
      return {
        ok: false,
        cancelled: true,
        error: 'Elevación cancelada en el aviso de control de cuentas (UAC).',
      }
    }
    return {
      ok: false,
      error: message || 'No se pudo relanzar HELIX como Administrador.',
    }
  }
}
