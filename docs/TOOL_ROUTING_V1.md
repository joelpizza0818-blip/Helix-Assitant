# HELIX Tool Routing V1

V1 es el selector de herramientas de compatibilidad que permanece disponible
para comparar comportamiento, latencia y regresiones frente al motor V2.

## Flujo

1. `ToolRegistry` conserva las herramientas registradas y su origen.
2. Las herramientas nativas se mantienen disponibles.
3. MCP, plugins y hooks externos se ordenan por coincidencia de términos con la
   solicitud y se limitan mediante `max_external_tools`.
4. El proveedor LLM recibe los schemas resultantes y decide qué herramienta
   llamar y con qué argumentos.
5. Allowlist, permisos, confirmaciones y ejecución se aplican después de la
   selección del modelo.

## Propiedades

- No usa clasificación por familias.
- No mantiene un set sticky por tarea.
- No usa `request_capability` para ampliar el catálogo.
- Conserva las herramientas nativas aunque no sean relevantes para la
  consulta.
- El proveedor sigue siendo el decisor final.
- Funciona igual con proveedores API key y keyless; solo cambian las
  capacidades del proveedor y su protocolo.

## Uso

V1 se selecciona en Toolbox → Experimental → Tool routing engine. Es un modo
de comparación y compatibilidad, no el motor predeterminado.

## Medición

Las sesiones pueden emitir KPIs de la primera ejecución del motor: tiempo del
router, preparación de schemas, tiempo del proveedor, llamadas al LLM,
herramientas ofrecidas y tiempo total. Una ausencia de muestra se representa
como `—`; no se deben interpretar valores estimados como resultados reales.
También se informa la reducción observada del catálogo frente a las
herramientas registradas, normalmente cercana a cero en V1.
Cuando el proveedor devuelve `Usage`, se muestran tokens de entrada, salida y
total; los proveedores que no reportan uso aparecen como `—`.
