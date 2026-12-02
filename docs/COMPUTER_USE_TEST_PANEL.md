# Banco de Pruebas de Computer Use — Documentación y Manual Técnico

El script `e2e_computer_use_test.py` proporciona un banco de pruebas interactivo (*Test Bench*) y una suite de validación automatizada para el subsistema de **Computer Use** de HELIX en Windows. Permite inspeccionar ventanas, árbol de accesibilidad (UI Automation), capturas de pantalla con escalado DPI, ejecución de acciones físicas y sintéticas, inmovilización del hardware del mouse, y validación visual mediante el overlay Electron.

---

## 1. Arquitectura del Panel

El panel está desarrollado en Python utilizando `tkinter` y `ttk` con un diseño en dos columnas divididas por un separador redimensionable (*PanedWindow*):

```
+-------------------------------------------------------------+-------------------------------------------------------+
| PANEL IZQUIERDO (Control, Diagnóstico y Herramientas)       | PANEL DERECHO (Sandbox Interactivo en Vivo)           |
+-------------------------------------------------------------+-------------------------------------------------------+
| 1. Control, Overlay y Bloqueo de Mouse                      | Banner de Estado Reactivo                             |
|    - allow_physical_input (Check)                           |                                                       |
|    - Overlay visual naranja (Check)                         | [ Botón Prueba (Clics: N) ]  [X] Checkbox de Prueba   |
|    - Inmovilizar mouse al actuar (Check)                    |                                                       |
|    - [Probar 3s] [Liberar mouse] [Limpiar cancelación]      | Campo de texto: [ Texto inicial                     ] |
|                                                             |                                                       |
| 2. Abrir Apps y Elegir Ventana Objetivo                     | Área con Scroll real (45 líneas numeradas)            |
|    - [Bloc de notas] [Calculadora] [Paint] [Edge] [Explorador] | [ Línea 01 · Contenido desplazable ...            ^ ] |
|    - Combo de ventanas [ Refrescar ] [ Este Panel ]         | [ Línea 02 · Contenido desplazable ...            | ] |
|                                                             | [ ...                                             v ] |
| 3. Parámetros de Función (element_id, query, role, texto)   |                                                       |
|                                                             | Zona de Arrastre / Drag Canvas (Dibuja trazo A -> B)  |
| 4. Botonera con 18 Herramientas de Computer Use              | +---------------------------------------------------+ |
|    [get_windows]     [get_screen]      [inspect_window]     | |  (Lienzo interactivo con flechas vectoriales)    | |
|    [find_element]    [get_elem_props]  [click_element]      | +---------------------------------------------------+ |
|    [double_click]    [right_click]     [set_value]          |                                                       |
|    [type_text]       [press_key]       [scroll down]        |                                                       |
|    [scroll up]       [drag]            [read_text]          |                                                       |
|    [verify_action]   [cancel_task]                          |                                                       |
|                                                             |                                                       |
| 5. Elementos Detectados (Lista interactiva de UIA)          |                                                       |
| 6. Registro de Resultados en Vivo ([OK], [FAIL], [ERR])     |                                                       |
+-------------------------------------------------------------+-------------------------------------------------------+
```

---

## 2. Modos de Ejecución

### Modo Interactivo (GUI)
Abre la interfaz gráfica completa con el sandbox y la consola de control:
```powershell
.\.venv\Scripts\python.exe e2e_computer_use_test.py
```

### Modo Automatizado (Headless / Suite E2E)
Ejecuta la suite autónoma sobre Bloc de notas, validando observación, árbol UIA, fallback físico, selección y verificación:
```powershell
.\.venv\Scripts\python.exe e2e_computer_use_test.py --auto
```

---

## 3. Componentes del Panel Izquierdo

### Sección 1: Control, Overlay y Bloqueo de Mouse
- **`allow_physical_input`**: Conmuta si el motor tiene permiso para enviar eventos reales de hardware (`SendInput` para mouse y teclado). Si está desactivado, cualquier acción que no pueda resolverse exclusivamente por patrones de accesibilidad (`InvokePattern`, `ValuePattern`) fallará de forma segura con `UnsafeAction`.
- **`Overlay visual (naranja)`**: Inicia o detiene el proceso Electron (`computer-runtime-overlay-harness.cjs`), que proyecta en tiempo real el marco naranja de ventana/monitor, el cursor virtual animado y la tarjeta con el atajo de emergencia.
- **`Inmovilizar mouse al actuar`**: Activa el hook de Windows de bajo nivel (`WH_MOUSE_LL`). Cuando está marcado, cada acción física oculta el cursor del sistema e intercepta los movimientos físicos de la mano del usuario, evitando que se desplace el puntero mientras HELIX hace clic o arrastra.
- **Botón `Probar inmovilización de mouse (3s)`**: Demuestra el aislamiento durante 3 segundos. El cursor del sistema desaparece y los movimientos físicos quedan bloqueados; finalizado el tiempo, se restablece automáticamente.
- **Botón `Liberar mouse/cursor`**: Botón de pánico de seguridad. Restaura inmediatamente los cursores normales y desinstala cualquier hook activo.
- **Botón `Reanudar / Limpiar cancelación`**: Reactiva el motor de Computer Use si una llamada previa a `cancel_task` dejó la sesión en estado cancelado, permitiendo ejecutar nuevas acciones inmediatamente. Auto-reanudación también se ejecuta de forma transparente al pulsar cualquier botón de acción.

### Sección 2: Abrir Apps y Selección de Ventana
- **Accesos Rápidos**:
  - `Bloc de notas`: Lanza `notepad.exe`.
  - `Calculadora`: Lanza `calc.exe`.
  - `Paint`: Lanza `mspaint.exe`.
  - `Navegador (Edge)``: Abre Microsoft Edge en `https://example.com`.
  - `Explorador`: Abre una ventana de `explorer.exe`.
- **Selector de Ventanas (`Combobox`)**: Despliega las ventanas visibles encontradas en el sistema en formato `<window_id> | <título> (<proceso>)`.
- **`Refrescar`**: Ejecuta `ComputerGetWindowsTool` para actualizar la lista.
- **`Este Panel`**: Selecciona automáticamente la ventana del propio panel interactivo (`Computer Use Test Bench`), permitiendo usar el Sandbox derecho como objetivo de prueba sin necesidad de abrir ventanas externas.

### Sección 3: Parámetros de Función
- **`element_id`**: Identificador único del elemento en el árbol de accesibilidad (por ejemplo, `win:590806:1:1`). Se puede escribir manualmente o autocompletar haciendo clic en la lista de elementos detectados.
- **`query`**: Filtro por texto o nombre del elemento (utilizado por `find_element`).
- **`role`**: Filtro por rol de interfaz (ej. `edit`, `button`, `checkbox`, `document`, `list`).
- **`texto`**: Cadena que se escribirá mediante `type_text` o se asignará con `set_value`.
- **`tecla`**: Atajo o tecla para `press_key` (ej. `ctrl+a`, `enter`, `tab`, `backspace`).
- **`verify kind`**: Criterio de verificación para `verify_action`:
  - `window_title`: Valida que el título contenga la subcadena indicada en `value`.
  - `tree_changed`: Valida que el árbol UIA haya cambiado tras la acción.
  - `screen_changed`: Valida que la región de píxeles haya sufrido variación.
  - `element_value`: Valida el texto interno del control.
  - `element_focused`: Valida que el control tenga el foco del teclado.
  - `element_exists`: Valida que el control siga existiendo en la ventana.
- **`value`**: Valor esperado para la regla de verificación.

### Sección 4: Catálogo de Herramientas (18 Acciones)

| Botón | Herramienta Subyacente | Descripción Operativa |
|---|---|---|
| `get_windows` | `ComputerGetWindowsTool` | Enumera ventanas visibles con HWND, PID, título, app y límites. |
| `get_screen (Ventana)` | `ComputerGetScreenTool` | Captura la ventana seleccionada, extrae árbol UIA y actualiza el overlay. |
| `get_screen (Monitor)` | `ComputerGetScreenTool` | Captura el escritorio/monitor completo (`SM_CXVIRTUALSCREEN`). |
| `inspect_window` | `ComputerInspectWindowTool` | Inspecciona estructura profunda del árbol de la ventana sin recapturar imagen. |
| `find_element` | `ComputerFindElementTool` | Busca controles por coincidencia semántica de `query` o `role`. |
| `get_element_props` | `ComputerGetElementPropertiesTool` | Consulta propiedades detalladas de accesibilidad del `element_id`. |
| `click_element` | `ComputerClickElementTool` | Hace clic. Intenta UIA InvokePattern; si no existe, cae automáticamente a clic físico en las coordenadas del elemento. |
| `double_click` | `ComputerExecuteActionTool(kind='double_click')` | Envía doble clic físico sobre el control objetivo. |
| `right_click` | `ComputerExecuteActionTool(kind='right_click')` | Envía clic secundario (derecho) sobre el control objetivo. |
| `set_value` | `ComputerExecuteActionTool(kind='set_value')` | Asigna texto directamente mediante UIA ValuePattern sin simular teclado. |
| `type_text` | `ComputerTypeTextTool` | Enfoca el control y escribe el texto simulando pulsaciones de teclado `SendInput`. |
| `press_key` | `ComputerPressKeyTool` | Envía una combinación de teclas al objetivo con el foco activo. |
| `scroll down` | `ComputerScrollTool(direction='down')` | Envía pulsos de rueda del ratón hacia abajo en la posición del cursor. |
| `scroll up` | `ComputerScrollTool(direction='up')` | Envía pulsos de rueda del ratón hacia arriba en la posición del cursor. |
| `drag` | `ComputerExecuteActionTool(kind='drag')` | Arrastre físico presionado desde coordenadas $A \rightarrow B$. Si el objetivo es "Este Panel", arrastra dentro del Canvas. |
| `read_text` | `ComputerExecuteActionTool(kind='read_text')` | Lee el texto del elemento mediante UIA TextPattern/ValuePattern. |
| `verify_action` | `ComputerVerifyActionTool` | Ejecuta la regla de verificación seleccionada y confirma si la acción tuvo efecto real. |
| `cancel_task` | `ComputerCancelTaskTool` | Cancela la sesión activa y limpia los recursos del motor. |

### Sección 5: Lista de Elementos Detectados
Muestra los controles extraídos tras ejecutar `get_screen`, `inspect_window` o `find_element`. Al hacer clic sobre cualquier línea de la lista, el campo `element_id` se rellena automáticamente con el identificador seleccionado.

### Sección 6: Registro de Resultados en Vivo
Consola con scroll y coloreado semántico:
- `[OK]` (Verde): Operación exitosa con resumen de la salida devuelta por el motor.
- `[FAIL]` (Rojo): Acción rechazada, validación no satisfecha o error de política de seguridad.
- `[ERR]` (Rojo claro): Excepción de comunicación o fallo inesperado.
- `[INFO]` (Azul cielo): Mensajes de estado y transiciones internas.

---

## 4. Componentes del Panel Derecho (Sandbox)

El área derecha funciona como un entorno de pruebas controlado y seguro dentro del propio proceso:
1. **Banner de Estado**: Muestra notificaciones reactivas (número de clics, estado de checkboxes, coordenadas de arrastre).
2. **Botón de Prueba**: Incrementa un contador visible en su etiqueta con cada clic físico o de accesibilidad recibido.
3. **Checkbox de Prueba**: Alterna entre seleccionado y deseleccionado; notifica su valor booleano.
4. **Campo de Texto**: Permite verificar la escritura mediante teclado físico (`type_text`) o asignación UIA (`set_value`).
5. **Área con Scroll Real**: 45 líneas de texto numeradas dentro de un contenedor con `Scrollbar` activo, ideal para probar que `scroll down` y `scroll up` desplazan el contenido adecuadamente.
6. **Lienzo de Arrastre (Canvas)**: Detecta eventos de `ButtonPress` y `ButtonRelease`, trazando una flecha vectorial naranja con punta direccional entre los puntos de inicio y fin.

---

## 5. Mecanismos de Robustez Implementados

1. **Escalado DPI Per-Monitor**: El puente `OverlayBridge` y el motor `ScreenBackend` detectan el factor de escala real (ej. 100%, 125%, 150%) para que las coordenadas lógicas de Electron coincidan exactamente con las coordenadas de píxeles nativas de Windows.
2. **Hook de Inmovilización de Mouse (`WH_MOUSE_LL`)**: A diferencia de simplemente ocultar el cursor, el hook filtra los eventos de hardware cuyo flag no tenga `LLMHF_INJECTED`. Esto permite que HELIX mueva el cursor mientras la mano del usuario reposa sobre el ratón físico sin causar interferencias.
3. **Fallback UIA a Clic Físico**: Cuando una aplicación estándar de Windows (como Bloc de notas o controles Win32 antiguos) no implementa `InvokePattern` o devuelve excepciones COM como `-2147220992`, el motor cambia fluidamente a clic físico por coordenadas si `allow_physical_input` está habilitado.
4. **Resiliencia ante Elementos Obsoletos (`SnapshotStore`)**: Cuando una ventana se refresca o invalida, el almacén de instantáneas conserva un registro de elementos retirados y resuelve su nueva posición antes de lanzar `ElementNotFound`.
