import assert from 'node:assert/strict'
import { test } from 'node:test'
import { getUserFacingError } from './userError'

test('maps common technical failures to clear user-facing guidance', () => {
  assert.match(
    getUserFacingError(new Error('ETIMEDOUT in internalCall()'), 'Fallback'),
    /tardó demasiado/,
  )
  assert.match(
    getUserFacingError(new Error('ECONNREFUSED internal_module.run'), 'Fallback'),
    /Comprueba tu conexión/,
  )
})

test('does not expose raw exception text or code symbols', () => {
  const message = getUserFacingError(
    new Error('internal_module.run failed at C:\\agent\\private.py:42'),
    'No se pudo completar la operación. Revisa la configuración e inténtalo de nuevo.',
  )

  assert.equal(
    message,
    'No se pudo completar la operación. Revisa la configuración e inténtalo de nuevo.',
  )
  assert.doesNotMatch(message, /internal_module|private\.py|run failed/)
})

test('computer-use failures return the caller fallback instead of raw backend text', () => {
  assert.equal(
    getUserFacingError(
      new Error('desktop_backend docker_guest is not available'),
      'No se pudo completar la acción en el escritorio.',
    ),
    'No se pudo completar la acción en el escritorio.',
  )
})
