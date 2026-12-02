# Matriz de pruebas

| Área | Prueba | Estado inicial |
|---|---|---|
| Dart | `flutter analyze` | Verificado localmente: sin issues |
| Dominio | encode/decode de envelopes y errores | Verificado: tests Flutter pasan |
| Sesión | correlación, timeout, reconexión y deduplicación | Correlación/timeout cubiertos; reconexión E2E pendiente |
| WebSocket | handshake con token válido/inválido y pairing temporal | Verificado: 8 tests Python + proceso real con token de pairing |
| SSH | túnel, fingerprint, caída y cierre | Implementado con `dartssh2`; prueba con OpenSSH real pendiente |
| UI | targets táctiles, lector de pantalla, reduced motion | Stepper de conexión implementado; validación visual en dispositivo pendiente |
| Seguridad | no filtrar tokens en logs/telemetría | Tests comprueban que motivos de cierre con cadenas token-like se redactan; verificación en dispositivo pendiente |
| E2E | móvil → SSH/relay → desktop → agente → móvil | Verificado localmente con procesos reales vía Relay; dispositivo físico/TLS pendientes |

Resultados de esta iteración (23-10-2026): `flutter analyze` sin issues,
`flutter test` 4/4, `flutter build web --release` correcto (con advertencias de
Wasm de `flutter_secure_storage_web`), typecheck y 41 tests de Desktop correctos,
9 tests de Relay/auth Python correctos, smoke `PAIRING_WS_OK` por WebSocket local
y smoke `RELAY_E2E_OK` con Relay + Desktop + agente. El APK local no se pudo
compilar porque esta máquina no tiene Android SDK.

La existencia de los tests del agente/desktop no demuestra paridad móvil. Cada resultado deberá separar simulador, dispositivo físico, red local, túnel SSH y relay.

Verificación móvil para `0.10.0` (2026-11-30): `flutter analyze` sin issues y
suite completa `flutter test` correcta; incluye pruebas de código de cierre y
redacción del motivo en transporte y pairing. No se ha comprobado el stepper ni
la conexión con un teléfono físico. El release añade diagnóstico para localizar
la fase que falla; no demuestra por sí mismo que el problema de reconexión esté
resuelto.
