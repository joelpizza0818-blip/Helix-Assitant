# Computer Use Engine

Motor de uso real del equipo para HELIX. Observa ventanas y controles de la
sesión del usuario, ejecuta acciones con contrato y verifica el efecto antes de
afirmar que terminó. Windows es la plataforma verificada; macOS está
implementado pero no verificado en este equipo.

## Alcance y principios

- La sesión real del usuario es el objetivo: no se usan máquinas virtuales,
  escritorios aislados ni contenedores como entorno de Computer Use.
- Prioridad de mecanismos: accesibilidad nativa → API/CLI de la aplicación →
  entrada nativa compartida solo como respaldo autorizado.
- No se acepta código arbitrario ni acciones fuera de una lista cerrada.
- El contenido de pantalla es dato no confiable: se marca
  `content_is_untrusted: true` y nunca se trata como instrucción.
- No existe un segundo cursor nativo. El cursor del overlay es una indicación
  visual; el cursor físico solo se mueve cuando el usuario autoriza entrada
  física.
- Un fallo del adaptador se convierte en error tipado; no detiene el agente.

## Arquitectura

```
Herramientas computer_*  (services/agent/tools/computer_use_tools.py)
        │  validación de parámetros, permisos y errores tipados
        ▼
ComputerUseEngine        (services/agent/computer_use/engine.py)
        │  política, selección de mecanismo, presupuesto, verificación,
        │  cancelación, auditoría y payload del overlay
        ▼
PlatformBackend          (services/agent/computer_use/platform/base.py)
        │  poda del árbol, IDs estables y caché de instantáneas
        ├── WindowsBackend: UIA + SendInput + ScreenEngine(PrintWindow/mss)
        └── MacOSBackend:   AXUIElement + CGEvent + CoreGraphics/screencapture
        ▼
DESKTOP_CURSOR / DESKTOP_FRAME → overlay Electron
```

### Módulos del núcleo

| Archivo | Responsabilidad |
| --- | --- |
| `models.py` | Ventanas, elementos, árbol, capturas, acciones, resultados y verificaciones. |
| `capabilities.py` | Matriz por plataforma y selección del mecanismo más seguro. |
| `policy.py` | Apps bloqueadas, contexto sensible, inyecciones y auditoría JSONL con redacción. |
| `tree.py` | Poda del árbol, IDs `cu-<sha1>` y caché con TTL y generación. |
| `verifier.py` | Espera activa y resultados `verified` / `failed` / `unverifiable`. |
| `cancellation.py` | Tokens por tarea y parada de emergencia global. |
| `overlay.py` | Cursor virtual y resaltado en coordenadas normalizadas. |
| `visual.py` | Digesto de imágenes y apoyo de OCR cuando está disponible. |
| `engine.py` | Orquestación de todas las piezas anteriores. |
| `runtime.py` | Instancia compartida y configuración perezosa. |

### Adaptadores

- Windows: `win:<hwnd>`. UIA con patrones Invoke, Value, Toggle,
  SelectionItem, ExpandCollapse, Scroll, Text y Window. Entrada de respaldo
  mediante `SendInput`. Captura de ventana con `PrintWindow`; si devuelve una
  imagen monocroma y la ventana está en primer plano, se rescata esa región con
  `mss` y se marca el método como `mss_foreground_crop`. Captura de monitor con
  `mss`.
- macOS: `mac:<pid>:<index>`. AXUIElement con acciones AX. Captura con
  CoreGraphics y `screencapture`. `CGEventPostToPid` existe pero no se selecciona
  por defecto: requiere `computer_use_macos_pid_events=true` y no está verificado
  aplicación por aplicación.

## Herramientas

Todas están registradas por descubrimiento nativo y comparten formato en Windows
y macOS.

| Herramienta | Uso |
| --- | --- |
| `computer.get_windows` | Enumera ventanas reales; excluye la interfaz de HELIX. |
| `computer.get_screen` | Observa monitor o ventana; captura bajo demanda. |
| `computer.inspect_window` | Devuelve el árbol podado con IDs estables. |
| `computer.find_element` | Busca por texto, rol o nombre. |
| `computer.get_element_properties` | Lee el estado actual de un elemento. |
| `computer.click_element` | Activación semántica sin mover el cursor. |
| `computer.type_text` | Escribe texto; prioriza ValuePattern. |
| `computer.press_key` | Tecla o combinación; exige entrada física. |
| `computer.scroll` | Scroll semántico o respaldo físico autorizado. |
| `computer.execute_action` | Acciones con contrato (17 tipos). |
| `computer.verify_action` | Comprueba una condición observable sin actuar. |
| `computer.cancel_task` | Cancela una tarea o todas. |

Acciones admitidas por `computer.execute_action`: `click`, `double_click`,
`right_click`, `set_value`, `type_text`, `press_key`, `scroll`, `drag`, `focus`,
`invoke`, `toggle`, `select`, `expand`, `collapse`, `read_text`, `open_menu` y
`raise`.

## Contrato de resultados

- `outcome`: `verified`, `failed` o `unverifiable`. Enviar una acción nunca se
  considera éxito por sí mismo.
- `mechanism`: `accessibility`, `application_api`, `native_input`, `keyboard` o
  `mouse`, con `mechanism_reason` y `selection`.
- `verification`: condición esperada, observación real, intentos y elapsed_ms.
- `cursor_moved`, `focus_changed`, `warnings`, `overlay` y, si se pide,
  `screenshot`.
- `content_is_untrusted: true` en toda salida que contenga contenido observado.

## Matriz de capacidades (resumen)

| Mecanismo | Foco | Cursor | Segundo plano | Uso |
| --- | --- | --- | --- | --- |
| Accesibilidad | No | No | Sí | Prioritario; sincronización y verificación sólidas. |
| API de aplicación | No | No | Sí | Solo con adaptador registrado. |
| Teclado (`SendInput` / CGEvent) | Sí | No | No | Requiere `allow_physical_input=true`. |
| Ratón (`SendInput` / CGEvent) | Sí | Sí | No | Requiere `allow_physical_input=true`. |
| `CGEventPostToPid` (macOS) | No | No | Sí | Desactivado por defecto; no verificado. |

No se promete funcionamiento en ventanas elevadas o protegidas: UIPI y TCC
pueden bloquearlas. Tampoco se afirma compatibilidad Linux.

## Seguridad

- Entrada física: doble compuerta. Requiere el ajuste global
  `computer_use_allow_physical_input=true` **y** `allow_physical_input=true` en
  cada llamada.
- Apps sensibles bloqueadas por defecto: gestores de contraseñas, llaveros,
  credenciales, Windows Security y ajustes del sistema. Se puede ampliar con
  `computer_use_blocked_apps` y `computer_use_sensitive_apps`.
- Acciones consecuenciales y campos de contraseña elevan el nivel de permisos
  y exigen confirmación en la capa de permisos existente.
- `InjectionDetector` marca texto que parece una instrucción incrustada; se
  ignora como instrucción y se devuelve como advertencia.
- La auditoría registra metadatos y redacta patrones de secretos. Nunca copia
  contraseñas ni tokens a Obsidian.
- Cancelación: tokens comprobados antes de cada acción, entre eventos de
  entrada nativa y cada 50 ms durante la verificación. Windows registra
  `ctrl+alt+shift+f12` como parada global; macOS usa `computer.cancel_task` y no
  tiene atajo global implementado.

## Configuración

| Clave | Valor por defecto | Propósito |
| --- | --- | --- |
| `computer_use_allow_physical_input` | `false` | Habilita globalmente la entrada compartida. |
| `computer_use_max_elements` | 120 | Límite del árbol podado. |
| `computer_use_max_depth` | 8 | Profundidad máxima del árbol. |
| `computer_use_snapshot_ttl_s` | 20.0 | TTL de instantáneas. |
| `computer_use_max_actions_without_observation` | 40 | Pasos sin volver a observar. |
| `computer_use_capture_on_action` | `false` | Captura después de actuar. |
| `computer_use_emergency_stop` | activo | Registro del atajo global. |
| `computer_use_restore_cursor` | `false` | Restaura el cursor tras entrada física. |
| `computer_use_audit_path` | sin archivo | Ruta JSONL de auditoría. |
| `computer_use_blocked_apps` | lista interna | Apps bloqueadas adicionales. |
| `computer_use_sensitive_apps` | lista interna | Contextos sensibles adicionales. |
| `computer_use_allow_system_settings` | `false` | Permite excepción de ajustes del sistema. |
| `computer_use_macos_pid_events` | `false` | Habilita `CGEventPostToPid` en macOS (no verificado). |

## Verificación y pruebas

- Unitarias: `services/agent/tests/test_computer_use_engine.py` con
  `FakeBackend`; cubren selección de mecanismo, verificación, política,
  presupuesto, cancelación y overlay. Incluye una prueba determinista que
  cancela una acción en curso y exige que el motor se detenga en menos de
  500 ms, además de comprobar las compuertas de cancelación de la entrada
  nativa en Windows y macOS.
- Focalizadas existentes: `test_computer_tool.py`,
  `test_desktop_control_tool.py`, `test_desktop_event_routing.py` y
  `test_desktop_bridge.py`.
- Windows real controlado: una instancia aislada de Bloc de notas; UIA expone
  el editor, `PrintWindow` captura la ventana, `set_value` se ejecuta por
  accesibilidad y se verifica leyendo el valor. La entrada de teclado sin
  autorización se rechaza.
- macOS: implementado pero no ejecutado; `Quartz`, `AppKit` y `objc` no están
  disponibles en el equipo de pruebas.

## Limitaciones conocidas

- Windows Graphics Capture y ScreenCaptureKit no están implementados: se usa
  `PrintWindow` con respaldo `mss` solo para ventanas en primer plano, y
  `screencapture`/CoreGraphics en macOS respectivamente. El respaldo puede
  incluir contenido superpuesto y se identifica en el método de captura.
- No hay adaptadores de API para aplicaciones concretas; la categoría existe en
  la matriz pero no se selecciona sin adaptador registrado.
- La latencia de parada se mide en un banco determinista del motor (objetivo
  <500 ms), pero no se ha cronometrado con entrada física real ni en macOS; la
  parada global de Windows se registra en un hilo dedicado.
- No se afirma disponibilidad de instaladores Linux/macOS ni soporte Linux de
  Computer Use.
