# Híbrido local + NVIDIA NIM (BIOBUZZ)

## Estado actual
El backend existente ya detecta intervalos de partidos mediante señal de audio,
recorta clips, analiza con Gemini/NIM y guarda reportes. Esta rama agrega una
**primera pasada local y conservadora** para detectar cambios visibles de estado
del HIVE, sin gastar solicitudes. NO incorpora todavía un modelo entrenado de
robots/pollen/nectar ni tracking por número de equipo. No afirmes que esas
funciones ya están automatizadas.

La primera pasada se añade a cada \`partido_*.json\` bajo \`local_vision\`.
No modifica ni sobreescribe observaciones de Gemini/NVIDIA, ni rellena valores
individuales en la ficha de un equipo. El usuario puede revisar los segundos
marcados y asignar manualmente la autoría de un TIP. Las transiciones de cámara
invalidan el estado anterior; un cambio observado tras un corte **no** se cuenta.

## Calibración para cámara fija
Es imprescindible disponer de muestras reales de la misma transmisión.
Para cada HIVE, selecciona dos segundos con estados mecánicos A/B estables, y
un rectángulo normalizado \`x1,y1,x2,y2\` entre 0 y 1:

\`\`\`powershell
python -m capture.local_vision recordings\partido_ABC.mp4 --calibrate A --alliance red --at 12 --roi 0.10,0.20,0.35,0.50
python -m capture.local_vision recordings\partido_ABC.mp4 --calibrate B --alliance red --at 27 --roi 0.10,0.20,0.35,0.50
python -m capture.local_vision recordings\partido_ABC.mp4 --calibrate A --alliance blue --at 12 --roi 0.65,0.20,0.90,0.50
python -m capture.local_vision recordings\partido_ABC.mp4 --calibrate B --alliance blue --at 27 --roi 0.65,0.20,0.90,0.50
\`\`\`

Son **coordenadas de ejemplo**, no zonas oficiales del campo.
El programa guarda el archivo \`config/local_vision.json\` y cuatro plantillas
en \`config/hive_templates/\`. **No compartas esas muestras como si fueran
datos calibrados**. La detección por plantillas presupone cámara fija, zoom
estable e iluminación similar. Cambios de perspectiva, movimientos y oclusiones
pueden generar falsos positivos y falsos negativos.

Opcionalmente configura \`auto_start_seconds\` en el JSON con el instante real
en que comienza autónomo dentro del clip. Si queda \`null\`, la fase no se
infieren; los eventos se clasifican como UNKNOWN.

\`\`\`powershell
python -m capture.local_vision recordings\partido_ABC.mp4
python -m pytest
\`\`\`

## API y presentación
- \`GET /api/local-vision/config\` devuelve estado general de calibración.
- \`POST /api/streams/reports/{id}/local-vision\` reanaliza un clip existente.
- \`GET /api/streams/reports/{id}\` incluye \`local_vision\`.
- Centro de captura muestra eventos locales, segundos y enlace al reporte.
- El informe conserva \`team_number: null\` y \`needs_review\` para los TIPs.

## Siguientes componentes a desarrollar
1. Detección de robots y elementos: modelo ONNX entrenado con etiquetas reales.
2. Tracking por equipo, detección de posesiones y medidas de ciclos con cobertura.
3. Reglas de LEAVE, PARK y transición de zona calibradas por cancha.
4. Cola NIM dirigida a eventos ambiguos con presupuesto y reintentos limitados.
5. Importación a los cinco pasos como *sugerencias revisables*, sin asignar
   puntos de alianza a cada robot.

Nunca inventar ceros por ausencia de evidencia. No enviar claves al repositorio.
