# Computer Use Engine

Motor de uso real del equipo para HELIX. Observa ventanas y controles de la
sesión del usuario, ejecuta acciones con contrato y verifica el efecto antes de
afirmar que terminó. Windows es la plataforma verificada; macOS está
implementado pero no verificado en este equipo.

## Runtime de escritorio independiente (Windows)

Además del motor heredado descrito en este documento, HELIX incluye un runtime
independiente de Browser Use, Playwright y Browser Companion en
`services/agent/computer_runtime/`. No consulta DOM, selectores ni snapshots del
navegador: observa píxeles de la sesión real, localiza objetivos con
accesibilidad/OCR opcionales y confirma cada acción con una captura posterior.
El overlay Electron (`apps/desktop/electron/computer-use-overlay.ts`) refleja el
cursor físico real con `#EE6018`, muestra un marco naranja no bloqueante y una
tarjeta `ESC para salir` con botón `Salir`.

- Capas: percepción, targeting, planificación, ejecución `SendInput`, verificación,
  feedback visual y cancelación/recuperación.
- IPC: eventos `COMPUTER_RUNTIME` y comandos WebSocket
  `COMPUTER_RUNTIME_START|PERFORM|CANCEL|STOP|STATUS|SCREENSHOT|OCR|ACCESSIBILITY_TREE`.
- Cancelación: primer `Esc` cancela la acción en curso; segundo `Esc` en menos de
  2,5 s detiene la sesión. La tarjeta ofrece la misma salida mediante `Salir`.
- Cobertura: con `window_hwnd=0` la percepción y el control cubren el escritorio
  virtual completo (todas las ventanas y monitores), no una ventana concreta.
- Apertura genérica: `launch` acepta cualquier nombre visible o ruta; busca en
  `PATH`, App Paths, menú Inicio, Program Files y carpetas del usuario.
  `list_directory` enumera una carpeta real sin leer contenidos y `open_path`
  abre cualquier archivo o carpeta por ruta con la app asociada, también cuando
  no existe acceso directo. No hay lista de aplicaciones soportadas.
- Cursor: al iniciar la sesión se sustituyen todos los cursores del sistema por
  uno transparente para que solo se vea el overlay naranja. Permanecen ocultos
  mientras la sesión sigue activa, incluso si se cancela una acción concreta;
  se restauran al detener la sesión (`stop()`, segundo `Esc` o botón `Salir`) y
  al salir del proceso (`atexit`).
- Percepción: captura `mss`/PIL del píxel pintado; OCR nativo de Windows mediante
  WinRT (`windows_ocr`) y UIA mediante un proceso PowerShell oculto con
  UI Automation de .NET (`uia-dotnet`). Comtypes queda solo como legado.
- Confirmación: las acciones consecuenciales devuelven
  `confirmation_required` con un `confirmation_token` HMAC-SHA256 emitido por la
  sesión, con TTL de ~30 s, un solo uso y huella canónica ligada a la acción,
  al objetivo y a la sesión. El fingerprint excluye `confirmation_token` y
  `allow_all`; un token forjado o de otra acción/sesión se rechaza. `ALLOW_ALL`
  solo eleva el riesgo, nunca sustituye al challenge. Tras la aprobación única
  de la sesión, el grant se propaga por una `ContextVar` interna y suprime el
  challenge de las acciones posteriores, incluidas las consecuenciales; el
  modelo no envía ni reenvía `session_authorized` ni tokens (el validador
  público rechaza ese parámetro).
- Verificación del scroll: se comparan firmas de gradiente alrededor del cursor
  y, cuando hay texto legible, se comprueban palabras únicas y ordinales
  visibles. El resultado registra `direction_source` y no declara dirección sin
  evidencia observable.
- Dependencias: `services/agent/requirements.txt` incluye los paquetes WinRT de
  OCR e imágenes para Windows, y `scripts/build-agent-runtime.ps1` recopila
  `services.agent.computer_runtime` y `winrt` en el bundle PyInstaller.
- Evidencia real: `python scripts/computer_runtime_e2e.py` ejecuta una app Tkinter
  con entrada/captura física y guarda capturas y `report.json` en
  `work/computer_runtime_e2e/<timestamp>/`.
- Estado demostrado: E2E real en Windows `20261126-091338` con veredicto
  `operativo E2E` y `failed_critical_checks=[]`. Se verificaron
  `ocr_backend=windows_ocr` (75 elementos), `uia_backend=uia-dotnet` (9
  elementos), `scroll_direction_verified=true` con
  `direction_source=ocr_ordered_values`, challenge emitido/aceptado y token
  forjado rechazado, tarjeta pintada y botón `Salir` notificado. La dirección del
  scroll sigue siendo `unverifiable` cuando no hay texto/gradientes inequívocos.
- Corrección de entrada: `release_all_modifiers()` ya no envía key-up de
  `VK_APPS` (0x5D). En Windows/Chrome ese key-up sintético abría el menú
  contextual, tapaba la página y hacía fallar pintado del cursor, escritura,
  scroll y clic de `Salir`. La prueba
  `test_release_all_modifiers_does_not_send_vk_apps` evita la regresión.
- Bundle: `powershell -File scripts/build-agent-runtime.ps1` terminó con
  `Build complete!` y generó
  `apps/desktop/agent-runtime/helix-agent/helix-agent.exe`. El spec incluye
  `services.agent.computer_runtime`, los módulos WinRT y los imports ocultos de
  OCR. El modo `--computer-runtime-e2e` expone el runtime por WebSocket para la
  E2E del bundle.
- E2E de navegador real desde bundle: `python
  scripts/computer_runtime_bundle_browser_e2e.py` usa el `helix-agent.exe`
  reconstruido, Chrome real y una página HTML local, sin DOM, selectores ni
  Playwright. Evidencia `work/computer_runtime_bundle_browser_e2e/20261126-101346/`
  con `verdict=operativo E2E` y `failed_critical_checks=[]`: sincronización del
  cursor físico, pintado del overlay, clic y efecto en la página, escritura y
  copia verificadas, OCR (`windows_ocr`, 45 elementos), UIA (`uia-dotnet`, 45
  elementos), scroll con cambio de píxeles y dirección por `gradient_rows`,
  tarjeta y botón `Salir`, doble `Esc` y texto escrito ausente del reporte. El
  clic de enfoque en un campo vacío se registra como `focus_click_not_claimed`:
  al no haber cambio visible, el runtime rehusó a declarar éxito.
- Retirada del entorno aislado: se eliminaron `DockerDesktopManager`, la imagen
  `computer-use-image`, el catálogo de apps Linux, los handlers IPC del
  guest/preview, el overlay legacy, el backend guest y el cliente `host` legacy
  sin uso (`services/agent/desktop_control/host/`). Ya no existen los ajustes
  `computer_use_mode` ni `computer_use_host_consent`. `computer.runtime` es la
  herramienta principal y `computer.desktop_control` queda como alias que
  traduce `host_*`, rechaza `guest_*` y delega en el mismo runtime.
- E2E tras la limpieza: `python scripts/computer_runtime_e2e.py` →
  `work/computer_runtime_e2e/20261126-141502/` con `verdict=operativo E2E`,
  `failed_critical_checks=[]` y `physical_cursor_restored=true`.
- E2E genérica de rutas: `python scripts/computer_runtime_paths_e2e.py`. Usa por
  defecto el **nombre visible con espacios** `Windows Notepad` (configurable con
  `HELIX_E2E_APPLICATION`) para reproducir el caso que antes fallaba con
  `Invalid parameters for tool computer.desktop_control`. Evidencia:
  `work/computer_runtime_paths_e2e/20261126-145059/` con
  `verdict=operativo E2E` y `failed_critical_checks=[]`. Verifica
  `visible_name_with_spaces=true`, `launch_resolved_to_shortcut=true`
  (`resolved=C:\ProgramData\Microsoft\Windows\Start Menu\Programs\Accessories\Notepad.lnk`,
  `method=shell`), `only_orange_cursor_visible=true`,
  `runtime_reports_cursor_hidden=true`, `runtime_reports_cursor_restored=true`,
  captura `1920x1080` igual a `SM_CXVIRTUALSCREEN/SM_CYVIRTUALSCREEN`,
  `directory_listed=true`, `directory_content_not_exposed=true`,
  `open_path_success=true`, `file_window_visible=true` y
  `test_windows_closed=true`. Las ventanas abiertas por la prueba se cierran con
  `WM_CLOSE` y `taskkill` solo como respaldo; al terminar no quedó ninguna
  ventana de prueba. La E2E anterior con `notepad.exe` quedó en
  `work/computer_runtime_paths_e2e/20261126-143036/`.
- Correcciones derivadas de la E2E: `runtime.py` aplana todas las razones de
  validación antes de formar el error; `_verify_click` amplía la comparación a una
  región de contexto enmascarando el cursor cuando el efecto aparece lejos del
  punto pulsado; el arnés refuerza el foco de Chrome con `AttachThreadInput` y
  eleva temporalmente la ventana de la fixture para evitar ventanas ajenas
  siempre arriba.
- E2E real de Word en blanco: `python scripts/computer_runtime_word_e2e.py`
  genera `work/computer_runtime_word_e2e/<timestamp>/report.json` con capturas
  reales. Evidencia final `20261126-155437` con `verdict=operativo E2E` y
  `failed_critical_checks=[]`. Comprueba `focus_action_verified=true`,
  `uia_set_focus_confirmed=true` con control `Document` (UIA `SetFocus()` y
  `HasKeyboardFocus` antes de escribir), `type_text_status=verified`,
  `typed_chars=len(text)`, `text_confirmed_ocr_in_word_region=true` y
  `only_orange_cursor_visible=true`, sin `confirmation_required` ni token. Usa
  `ENVIAR` como texto de prueba porque `_CONSEQUENTIAL_WORDS` incluye
  `enviar`: así se demuestra que la aprobación de sesión suprime el challenge
  HMAC incluso para texto consecuencial. Cuando Word está en la pantalla de
  inicio, el documento se abre con un clic por coordenada sobre el centro del
  control UIA `Documento en blanco`; el clic con `target_text` quedó
  `execution_failed` porque el runtime terminaba fuera del objetivo.
  `runtime.py` espera 0,35 s antes de la captura posterior en `TYPE_TEXT` y
  `PASTE`: Word pinta el texto unos milisegundos después y sin esa espera la
  escritura quedaba `unverifiable`. La E2E reutiliza un documento en blanco ya
  abierto en vez de crear otro y no cierra ni mata la instancia previa de Word;
  deshace el texto de prueba y verifica que el estado OCR vuelve al inicial.
- Límites de la evidencia: la ocultación/restauración visual de la UI flotante
  no se observa desde el script headless de Word; se cubre con los cambios y
  pruebas de Electron. `undo_success` puede ser `false` incluso cuando
  `text_restored_after_undo=true`; no es un check crítico. La E2E de navegador
  usa una página HTML local y un perfil de Chrome creado por la prueba, no un
  sitio público ni una descarga
  limpia del instalador. La dirección del scroll se declara solo cuando hay
  gradientes o texto inequívoco; si no, queda `unverifiable`.

### Verificación final con proveedor real (29 Nov 2026)

- Prueba de fuego con proveedor real (29 Nov 2026): `python scripts/computer_runtime_release_fire_test.py` ejecuta el `ReActLoop`, `KeyManager`, `ProviderRegistry`, `ModelRouter`, `FallbackManager`, `ComputerRuntimeTool` y `CopilotProvider` reales, sin mocks de proveedor. Con una instrucción de usuario real («abre el Bloc de notas y escribe exactamente `HELIX 10.13 - Computer Use verificado`»), Copilot (`gpt-4o`) usó `computer.runtime`; se registraron seis eventos de herramienta, incluido el preflight. El Bloc de notas quedó abierto con título `*Sin título: Bloc de notas`, es decir, con texto sin guardar. Evidencia `work/computer_runtime_fire_test/20261129-221725/` y `work/computer_runtime_release_fire_test.log`: `VERDICT: PASS` con `provider_called_tools`, `notepad_opened`, `text_verified`, `overlay_painted` (2936 píxeles naranjas) y `harness_alive` en verde. UIA confirmó el texto escrito; OCR no lo reconoció, pero no hizo falta. La prueba live previa (`scripts/live_computer_runtime_provider_test.py`, `work/live_computer_runtime_provider_test.log`) registró dos capturas reales de 6.220.800 bytes y verificó `provider_got_capture_notice` y `notice_without_image_bytes`: como Copilot elimina imágenes, recibe un aviso explícito de captura sin bytes de imagen.
- Corrección del aviso para proveedores sin visión: `react_loop.py` decide el mensaje usando `resp_provider`/`resp_model` de la respuesta real, no la variable local `candidate` de `provider_call`, que solo existía dentro de otra función y causaba `NameError`. La regresión vive en `test_react_loop_tool_errors.py`.
- Foco en editores WinUI: el Bloc de notas de Windows 11 expone el área editable como `Pane` con `automation_id="15"` y rechaza `UIA SetFocus()` con «El elemento de destino no puede recibir el foco». `execution.py` ahora hace un clic físico real sobre el control detectado cuando `SetFocus` falla y vuelve a comprobar el foco antes de escribir. La regresión está en `test_computer_runtime.py`.
- Doble clic sobre accesos directos: `verification.py` acepta el cambio legítimo de ventana activa cuando el objetivo está en el escritorio de Explorer y, tras el clic, aparece una ventana visible de otra aplicación (`desktop_launch_confirmed`). No relaja la verificación para clics dentro de ventanas normales.
- E2E de acceso directo y Explorer (29 Nov 2026): `python scripts/computer_runtime_shortcut_explorer_e2e.py` crea un `.lnk` temporal en el escritorio, lo localiza por OCR real (`HELIX`, `E2E`), hace doble clic físico en `[280, 190]`, verifica que se abre Notepad con estado `verified`, y después abre una carpeta real con `open_path` y confirma que Explorer queda visible. Evidencia `work/computer_runtime_shortcut_explorer_e2e/20261129-222726/` con siete checks en verde y `VERDICT: PASS`; overlay naranja de 2934 píxeles en el escritorio y 2973 en Explorer. El acceso directo temporal se eliminó y las ventanas creadas se cerraron.
- Verificación de esta ronda: `pytest test_computer_runtime.py test_react_loop_tool_errors.py test_tool_registry.py` → **51 passed**; `py_compile` de los archivos Python tocados y `git diff --check` sin errores nuevos.
- Límite de esta ronda: la prueba de fuego usa el agente y el overlay del checkout con un arnés Electron, no la ventana/chat de una instalación empaquetada; Copilot no recibió bytes de imagen, así que el razonamiento visual se apoya en OCR/UIA y avisos, no en visión remota. La versión 10.13 sigue sin publicar.

## Alcance y principios

- La sesión real del usuario es el objetivo: no se usan máquinas virtuales,
  escritorios aislados ni contenedores como entorno de Computer Use.
- Prioridad de mecanismos: accesibilidad nativa → API/CLI de la aplicación →
  entrada nativa compartida solo como respaldo autorizado.
- No se acepta código arbitrario ni acciones fuera de una lista cerrada.
- El contenido de pantalla es dato no confiable: se marca
  `content_is_untrusted: true` y nunca se trata como instrucción.
- Durante una sesión del runtime no se dibuja el cursor nativo del usuario: se
  oculta globalmente y se restaura al cerrar. El overlay naranja sigue el
  puntero físico real; el ratón solo se mueve cuando HELIX ejecuta una acción.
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

### Herramientas heredadas y selección automática

`computer.click_element` pertenece al motor: activa por `element_id` obtenido de
`computer.inspect_window` o `computer.find_element`. La herramienta heredada de
`tools/computer_tool.py`, que busca por etiqueta visible (UIA y luego OCR), se
registra como `computer.click_named_control` para no colisionar; el registro
sobrescribe por nombre sin avisar y el orden de `os.listdir` decidía cuál se
usaba.

Cuando `computer.runtime` está registrado, `select_v2_candidates` no ofrece
automáticamente los simuladores heredados de ratón/teclado
(`mouse_tool`, `keyboard.press_key`, `keyboard.hotkey`,
`computer.click_named_control`, `computer.click_text`, `computer.click_at`,
`computer.type_in_field`). Siguen registrados y se ofrecen si la petición los
nombra explícitamente (`preferred_tool_names`). Sin `computer.runtime` se
mantienen visibles como respaldo.

Los fallos de estas herramientas ya no se ocultan: `_tool_failure_output`
devuelve `Desktop action failed: <motivo>` para `computer.*` y
`Desktop input failed: <motivo>` para `mouse_tool` y `keyboard.*`.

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
- Runtime independiente: `services/agent/tests/test_computer_runtime.py` cubre
  geometría, estados, targeting, verificación, cancelación y el challenge HMAC;
  `test_computer_runtime_launch.py` cubre el acceso genérico a rutas,
  directorios, permisos y la coincidencia de nombres visibles con espacios. La E2E real se documenta arriba. La suite completa
  del agente terminó con `1027 passed, 3 skipped`; `npm test` con `111 pass,
  0 fail`; `npm run typecheck` y `compileall` correctos.
- Regresiones añadidas el 29 Nov 2026: `test_type_text_falls_back_to_physical_click_when_setfocus_fails` cubre el rechazo de `SetFocus` sobre un `Pane` editable; `test_desktop_shortcut_click_verified_when_it_opens_new_app` cubre el lanzamiento desde el escritorio; `test_react_loop_tool_errors.py` cubre el aviso sin `NameError` para proveedores que no aceptan imágenes. La ejecución final de `test_computer_runtime.py`, `test_react_loop_tool_errors.py` y `test_tool_registry.py` terminó con **51 passed**.
- Focalizadas existentes: `test_computer_tool.py`,
  `test_desktop_control_tool.py`, `test_desktop_event_routing.py` y
  `test_desktop_bridge.py`.
- Windows real controlado: una instancia aislada de Bloc de notas; UIA expone
  el editor, `PrintWindow` captura la ventana, `set_value` se ejecuta por
  accesibilidad y se verifica leyendo el valor. La entrada de teclado sin
  autorización se rechaza.
- Banco de pruebas interactivo y E2E: `e2e_computer_use_test.py` ofrece un panel
  de control gráfico de dos columnas con sandbox en vivo, inmovilización física
  del mouse (`WH_MOUSE_LL`), overlay Electron con ajuste de DPI y ejecución de
  las 18 herramientas de Computer Use, además del modo `--auto`. Documentación
  completa en [COMPUTER_USE_TEST_PANEL.md](file:///c:/Users/TG%20computer/Documents/Helix%20Assitant/docs/COMPUTER_USE_TEST_PANEL.md).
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
- Las herramientas heredadas dependen de `pyautogui` (y `pyscreeze`,
  `pygetwindow`). En el runtime empaquetado esos módulos viven en `PYZ.pyz`,
  dentro de `helix-agent.exe`, no como carpetas en `_internal`: comprobarlo
  listando `_internal` da un falso negativo. Verificado en el build del
  2026-11-29 con `PyInstaller.archive.readers`. Queda sin verificar que el
  import funcione dentro del ejecutable congelado.
