const assert = require('node:assert/strict')
const { test } = require('node:test')
const { buildElevatedRelaunchCommand, getElevationStatus } = require('./windows-elevation')

test('buildElevatedRelaunchCommand quotes executable, args, and workingDir with Verb RunAs', () => {
  const cmd = buildElevatedRelaunchCommand(
    "C:\\Program Files\\HELIX\\HELIX.exe",
    ["--flag", "C:\\Users\\O'Brien\\app"],
    "C:\\Users\\TG computer\\Documents\\Helix Assitant",
  )
  assert.match(cmd, /Start-Process -FilePath 'C:\\Program Files\\HELIX\\HELIX\.exe'/)
  assert.match(cmd, /-ArgumentList @\('--flag', 'C:\\Users\\O''Brien\\app'\)/)
  assert.match(cmd, /-WorkingDirectory 'C:\\Users\\TG computer\\Documents\\Helix Assitant'/)
  assert.match(cmd, /-Verb RunAs$/)
})

test('getElevationStatus reports canElevate=false on non-Windows platforms', async () => {
  const status = await getElevationStatus('linux')
  assert.equal(status.platform, 'linux')
  assert.equal(status.canElevate, false)
})
