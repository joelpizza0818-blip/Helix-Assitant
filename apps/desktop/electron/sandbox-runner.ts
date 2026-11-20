import { spawn } from 'child_process'
import fs from 'fs'
import os from 'os'
import path from 'path'

export interface SandboxExecutionResult {
  exitCode: number
  stdout: string
  stderr: string
  durationMs: number
  language: string
  timedOut: boolean
  error?: string
}

export interface SandboxExecutionOptions {
  language: string
  code: string
  timeoutMs?: number
}

export async function executeSandboxScript(
  languageOrOptions: string | SandboxExecutionOptions,
  codeParam?: string,
  optionsParam?: { timeoutMs?: number },
): Promise<SandboxExecutionResult> {
  let language = ''
  let code = ''
  let timeoutMs = 30_000

  if (typeof languageOrOptions === 'object') {
    language = languageOrOptions.language || ''
    code = languageOrOptions.code || ''
    timeoutMs = languageOrOptions.timeoutMs ?? 30_000
  } else {
    language = languageOrOptions
    code = codeParam || ''
    timeoutMs = optionsParam?.timeoutMs ?? 30_000
  }

  const normalized = (language || '').trim().toLowerCase()
  const exts: Record<string, string> = {
    powershell: 'ps1',
    pwsh: 'ps1',
    python: 'py',
    py: 'py',
    javascript: 'js',
    js: 'js',
    node: 'js',
    typescript: 'ts',
    ts: 'ts',
    bash: 'sh',
    sh: 'sh',
    cmd: 'cmd',
    bat: 'bat',
  }
  const ext = exts[normalized] ?? 'txt'
  const tempDir = fs.mkdtempSync(path.join(os.tmpdir(), 'helix-sandbox-'))
  const scriptPath = path.join(tempDir, `script.${ext}`)

  try {
    fs.writeFileSync(scriptPath, code, 'utf8')
  } catch (err) {
    fs.rmSync(tempDir, { recursive: true, force: true })
    return {
      exitCode: 1,
      stdout: '',
      stderr: `Failed to write script file: ${String(err)}`,
      durationMs: 0,
      language: normalized,
      timedOut: false,
      error: String(err),
    }
  }

  let cmd = ''
  let args: string[] = []

  if (normalized === 'python' || normalized === 'py') {
    cmd = process.platform === 'win32' ? 'python' : 'python3'
    args = [scriptPath]
  } else if (normalized === 'powershell' || normalized === 'pwsh') {
    cmd = process.platform === 'win32' ? 'powershell.exe' : 'pwsh'
    args = ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', scriptPath]
  } else if (normalized === 'node' || normalized === 'javascript' || normalized === 'js') {
    cmd = 'node'
    args = [scriptPath]
  } else if (normalized === 'typescript' || normalized === 'ts') {
    cmd = 'npx'
    args = ['ts-node', scriptPath]
  } else if (normalized === 'bash' || normalized === 'sh') {
    cmd = 'bash'
    args = [scriptPath]
  } else if (normalized === 'cmd' || normalized === 'bat') {
    cmd = 'cmd.exe'
    args = ['/c', scriptPath]
  } else {
    fs.rmSync(tempDir, { recursive: true, force: true })
    return {
      exitCode: 1,
      stdout: '',
      stderr: `Unsupported sandbox language: ${language}`,
      durationMs: 0,
      language: normalized,
      timedOut: false,
      error: `Unsupported sandbox language: ${language}`,
    }
  }

  const startTime = Date.now()
  return new Promise<SandboxExecutionResult>((resolve) => {
    try {
      const proc = spawn(cmd, args, { cwd: tempDir, windowsHide: true })
      let stdout = ''
      let stderr = ''
      let timedOut = false

      proc.stdout?.on('data', (d) => {
        stdout += d.toString()
      })
      proc.stderr?.on('data', (d) => {
        stderr += d.toString()
      })

      const timer = setTimeout(() => {
        timedOut = true
        try {
          proc.kill()
        } catch {
          // ignore
        }
        resolve({
          exitCode: -1,
          stdout,
          stderr: stderr
            ? `${stderr}\n[Execution timed out after ${timeoutMs / 1000}s]`
            : `[Execution timed out after ${timeoutMs / 1000}s]`,
          durationMs: Date.now() - startTime,
          language: normalized,
          timedOut: true,
        })
      }, timeoutMs)

      proc.on('close', (code) => {
        clearTimeout(timer)
        if (timedOut) return
        try {
          fs.rmSync(tempDir, { recursive: true, force: true })
        } catch {
          // ignore
        }
        resolve({
          exitCode: code ?? 0,
          stdout: stdout.trim(),
          stderr: stderr.trim(),
          durationMs: Date.now() - startTime,
          language: normalized,
          timedOut: false,
        })
      })

      proc.on('error', (err) => {
        clearTimeout(timer)
        if (timedOut) return
        try {
          fs.rmSync(tempDir, { recursive: true, force: true })
        } catch {
          // ignore
        }
        resolve({
          exitCode: 1,
          stdout,
          stderr: String(err),
          durationMs: Date.now() - startTime,
          language: normalized,
          timedOut: false,
          error: String(err),
        })
      })
    } catch (err) {
      try {
        fs.rmSync(tempDir, { recursive: true, force: true })
      } catch {
        // ignore
      }
      resolve({
        exitCode: 1,
        stdout: '',
        stderr: String(err),
        durationMs: Date.now() - startTime,
        language: normalized,
        timedOut: false,
        error: String(err),
      })
    }
  })
}
