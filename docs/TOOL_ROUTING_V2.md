# HELIX Tool Routing V2

V2 es el motor predeterminado de selección eficiente de herramientas. Reduce
el catálogo que recibe el proveedor LLM sin reemplazar su decisión final.

## Flujo

1. El router local analiza señales baratas: URLs, rutas, código, adjuntos,
   contexto reciente y familias activas.
2. `Capability Registry` traduce esas señales a familias candidatas.
3. `ToolRegistry` entrega únicamente los schemas de esas familias y un grupo
   mínimo de herramientas globales.
4. El set de familias permanece sticky durante la tarea para evitar cambios
   innecesarios del prefijo de contexto.
5. Si falta una capacidad, el proveedor puede llamar `request_capability` una
   vez para añadir la familia al siguiente paso.
6. El proveedor LLM configurado selecciona la herramienta concreta.
7. Permisos, allowlists, confirmaciones, ejecución y recuperación permanecen
   en capas independientes.

## Investigación

- `background_search`: búsqueda factual ligera sin abrir el navegador.
- `browser_control`: investigación extensa, varias fuentes, interacción web o
  páginas dinámicas.

Las búsquedas ligeras pueden usar dispatch directo; las tareas ambiguas o
profundas pasan por el ciclo normal del proveedor.

## Caché y observabilidad

Los schemas normalizados se cachean localmente y se invalidan cuando cambia
una herramienta. El modo sombra compara V2 con V1 sin cambiar la selección y
publica métricas de herramientas omitidas. La primera ejecución de cada motor
por sesión publica:

- tiempo de router;
- tiempo de preparación de schemas;
- tiempo del proveedor;
- llamadas al proveedor;
- herramientas ofrecidas;
- herramientas únicas frente al catálogo registrado;
- porcentaje de reducción del catálogo;
- tokens de entrada, salida y total reportados por el proveedor;
- tiempo total.

## Seguridad y límites

- El filtrado nunca concede permisos.
- Las acciones se validan por herramienta y parámetros.
- Solo se permite una expansión de capacidades por tarea.
- No se repiten automáticamente mutaciones inciertas.
- Las métricas de latencia son observadas, no supuestas.

## Proveedores

V2 es independiente del modo de credencial. El mismo proveedor lógico puede
funcionar con API key o keyless. El adaptador del proveedor determina el
formato del schema, soporte de tool calling, imágenes, caché de prefijo y
expansión dinámica disponible.
