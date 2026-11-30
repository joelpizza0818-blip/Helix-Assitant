export function getUserFacingError(error: unknown, fallback: string): string {
  const detail = error instanceof Error
    ? error.message.toLowerCase()
    : typeof error === 'string'
      ? error.toLowerCase()
      : ''

  // Keyless providers (GitHub Copilot, OpenCode, Claude Code, Codex)
  if (/slow_down|slow down/.test(detail)) {
    return 'GitHub pidió reducir la frecuencia de comprobación. HELIX esperará el intervalo indicado y volverá a intentarlo automáticamente.'
  }
  if (/unknown_flow|device code.*(expired|expiró)|código caducó|codigo caduco/.test(detail)) {
    return 'La solicitud de inicio de sesión caducó o ya no está activa. Genera un código nuevo para continuar.'
  }
  if (/model_not_supported|requested model is not supported|no incluye el modelo/.test(detail)) {
    return 'Tu suscripción no incluye ese modelo. HELIX probará automáticamente con uno compatible; si persiste, elige otro modelo en el selector.'
  }
  if (/opencode.*(not installed|no está instalado|no esta instalado)|opencode-ai/.test(detail)) {
    return 'OpenCode no está instalado. Instálalo con: npm install -g opencode-ai y vuelve a intentarlo.'
  }
  if (/claude code.*(bridge|puente)|claude_code_api_url/.test(detail)) {
    return 'Claude Code no expone una API HTTP. Configura un puente OpenAI-compatible y define CLAUDE_CODE_API_URL, o usa Copilot/Codex.'
  }
  if (/insufficient permissions|api\.model\.read|plan.*(chatgpt|codex).*(no|sin)/.test(detail)) {
    return 'La cuenta de OpenAI no tiene permisos para esta operación. Abre Codex Desktop e inicia sesión de nuevo o usa otro proveedor.'
  }
  if (/timeout|timed ?out|deadline exceeded/.test(detail)) {
    return 'La operación tardó demasiado. Comprueba tu conexión e inténtalo de nuevo.'
  }
  if (/network|fetch failed|econn|enotfound|socket|connection refused/.test(detail)) {
    return 'No se pudo conectar con el servicio. Comprueba tu conexión e inténtalo de nuevo.'
  }
  if (/rate.?limit|quota|resource_exhausted|too many requests/.test(detail)) {
    return 'Se alcanzó el límite de solicitudes. Espera un momento o prueba otro proveedor.'
  }
  if (/unauthori[sz]ed|invalid credentials|authentication failed|token expired/.test(detail)) {
    return 'No se pudo verificar el acceso. Vuelve a iniciar sesión y comprueba la configuración.'
  }
  if (/permission denied|access denied|not allowed/.test(detail)) {
    return 'No tienes permisos para completar esta acción. Revisa los permisos y vuelve a intentarlo.'
  }

  return fallback
}
