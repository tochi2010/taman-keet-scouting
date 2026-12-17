# AUTONOMOUS SCOUTING v3 experimental

## Uso automático

1. Abre `TamanKeet-Scouting-Autonomo-v3.exe` y pega un enlace de YouTube o Twitch en Captura automática. Pulsa Comenzar.
2. Comenzar inicia la captura y el navegador dedicado de Gemini. En el primer uso, inicia sesión en Gemini en esa ventana si lo pide.
3. El programa detecta partidos, prepara MP4, adjunta cada video, solicita primero AUTO y recibe el JSON por localhost. Después solicita el scouting completo en la misma conversación y con el mismo adjunto.
4. Las rutas de Gemini aparecen en Autónomo. Cuando Gemini puede identificar esquinas y robots en un mismo fotograma, el programa encola OpenCV automáticamente para obtener más muestras. No hace falta marcar robots, calibrar ni copiar archivos JSON.
5. El análisis continúa en segundo plano mientras se captura el siguiente partido. Un video sin evidencia suficiente queda incompleto, no se rellena con suposiciones.

Las herramientas manuales anteriores siguen disponibles, incluida una calibración opcional en Avanzado. No forman parte del flujo automático normal.

## Integración y datos

- Se parte de la Release `experimental-scouting-037f7d7`, que incorpora captura automatizada, navegador Gemini, revisión de evidencia, integración en Partidos, SQLite y modos anteriores. No se sustituye por una aplicación nueva.
- `track` mantiene `second`, `phase`, `x`, `y`; el tiempo sigue referido al MP4, no al inicio del partido. `autoStartMp4Seconds` permite obtener el tiempo relativo 0–30. Las ampliaciones del contrato son opcionales y los JSON anteriores siguen siendo válidos.
- `autoCalibration` puede contener cuatro esquinas de cámara [0,1], segundo de referencia, confianza, evidencia y rectángulos de robots identificados. La correspondencia equipo/alianza se contrasta con el roster. Se exige confianza >=0.85 para iniciar el seguimiento local automático.
- El algoritmo local usa flujo óptico Lucas–Kanade hacia delante y atrás, homografía OpenCV, contacto inferior central como aproximación del robot y anclas de fondo para suspender una calibración tras desplazamiento de cámara. No estima la orientación del robot sin evidencia. Guarda dirección de movimiento, giros y detenciones geométricas como observaciones, no como puntuaciones oficiales.
- Las rutas, muestras y trabajos tienen tablas aditivas en SQLite. Un hash evita duplicar una misma revisión. Las revisiones anteriores siguen disponibles. Se conservan informes completos anteriores, JSON de Gemini y resultados locales en archivos separados.
- El importador `aiBridge.ts` y la proyección SQLite conservan las trayectorias. IndexedDB admite campos opcionales sin borrar registros existentes. Las estadísticas previas no se reemplazan.
- La ficha del equipo incluye Resumen, Autónomo, TeleOp, Endgame, Estadísticas, Historial y Videos. La ruta, el cursor y el reproductor usan el mismo desplazamiento del MP4.
- Se reutiliza la imagen de cancha de `startSpot` de la configuración BIOBUZZ activa. Si solo existe el recurso de ejemplo del repositorio, se muestra ese recurso; esta versión no certifica un plano oficial nuevo.
- Mapas de calor: tránsito, lanzamientos, inicio, final, detenciones y puntuación, con filtros de evento/partido/alianza. Los proveedores de un mismo partido no se cuentan como partidos independientes.
- Comparación táctica: observaciones con diferencia temporal <=0.125 s, radio configurable en coordenadas de cancha. No encontrar coincidencias no demuestra ausencia de interferencias. Normalización azul: rotación explícita de 180°, seleccionable, no una regla oficial inferida.
- Exportaciones: JSON, CSV, SVG, PNG y waypoints experimentales para adaptar a Road Runner/Pedro. Estos últimos NO son importadores nativos ni programas ejecutables de robot. Se bloquean unidades físicas sin calibración válida, dimensiones y unidad verificadas.

## Validación realizada

Se ejecutan las regresiones anteriores y pruebas nuevas de migración, persistencia, revisiones, tiempos MP4/AUTO, oclusiones, normalización, comparación temporal, exportación, conservación del importador y coordinación del flujo automático. Las pruebas del protocolo Gemini usan respuestas sintéticas identificadas como fixtures; no son partidos reales analizados por Gemini.

Antes de la aclaración de que el objetivo era entregar el programa, se inspeccionaron tres MP4 reales locales (partidos 15, 16 y 17). El OCR leyó sus cuatro equipos y un inicio aproximado en t=1 s del MP4. Se verificó localmente el seguimiento de dos robots con semillas manuales. Esas pruebas solo aportan evidencia del OCR y del algoritmo local: NO demuestran la identificación/calibración automática por Gemini. No se distribuyen esos videos ni se incluyen sus rutas de prueba en el ejecutable.

La prueba de navegador confirmó que mover el control a 14 s de AUTO posicionó el MP4 en 15 s cuando el inicio guardado era 1 s. Esto comprueba el desfase temporal del reproductor, no la exactitud espacial de todas las rutas.

## Limitaciones pendientes

- No se ha verificado en esta entrega el ciclo completo enlace real → respuesta real de Gemini → calibración automática → rutas. El programa implementa ese flujo y se han probado sus contratos con fixtures. La Release sigue siendo experimental.
- Gemini Web requiere internet, Chrome y una sesión del usuario. Cambios de su interfaz, límites, CAPTCHA o una sesión vencida pueden detener el navegador. No puede garantizarse autonomía ininterrumpida frente a esos bloqueos externos.
- No se incluye un detector local entrenado capaz de identificar por sí solo los cuatro dorsales. La identificación automática de esta versión depende de Gemini; OpenCV continúa las referencias obtenidas. No es una solución completamente offline.
- No se certifican precisión física, identidad perfecta, ausencia de deriva, o recuperación automática tras todas las oclusiones. Cuando se pierde seguimiento, se interrumpe la ruta; una nueva observación verificable puede requerir otra pasada de Gemini.
- Muestreo objetivo de 0.25 s, limitado por FPS y calidad. No se inventan puntos para cumplir la frecuencia.
- La estimación de estrategias usa celdas de 10×10 para inicio/punto medio/final de rutas completas; no es un clasificador entrenado. Observaciones incompletas no se consideran fallos.
- En el entorno de compilación ONNX Runtime expuso CPU/Azure; no había un proveedor CUDA/DirectML y detector de robots compatibles. El tracking usa CPU; se conserva la selección de codificador de video existente.
- El ejecutable no tiene firma de código. Conserva los datos en `TamanKeetData` junto al EXE y realiza una copia SQLite antes de abrirlos. Cierra la versión anterior antes de abrir esta actualización.

El informe entregado con la Release contiene los recuentos finales de pruebas y los resultados del ejecutable compilado.
