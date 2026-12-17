# Búsqueda rápida de partidos — v3.1 experimental

La búsqueda de VOD usa muestras separadas hasta 30 segundos para atravesar inspección y esperas. Un marcador contextual con reloj activa un retroceso alrededor del inicio estimado y una comprobación cada 2 segundos. Solo las observaciones repetidas de cuenta regresiva de `Boundaries` confirman un partido; el hallazgo de una muestra no crea un recorte por sí solo. El recorte conserva el video desde el inicio confirmado, incluido AUTO.

Tras confirmar el inicio, la búsqueda de límites pasa cerca del final del partido. Esto evita ejecutar OCR durante toda la fase de juego; Gemini y el tracking reciben el MP4 completo del intervalo, no únicamente las muestras del detector. La captura en directo conserva su procesamiento por segmentos.

El OCR limita la dimensión máxima del detector a 960 en vez de ampliar el lado corto de cada franja a 736. Se reutiliza brevemente la clasificación de inspección solo cuando la imagen permanece prácticamente igual; los cambios de pantalla invalidan esa clasificación y se fuerza una nueva lectura como máximo tras tres aciertos de caché. Las pantallas reconocidas de inspección no aportan contexto de reloj o partido. Se reconocen etiquetas de práctica y nombres de partido en portugués, además de los anteriores.

La interfaz muestra el modo de búsqueda, la velocidad efectiva en segundos de video por segundo y el número de muestras de inspección saltadas. Reanudar una sesión con un VOD ya descargado no vuelve a descargar ni consulta innecesariamente su metadata remota.

## Validación

- 128 pruebas de backend aprobadas: incluyen inspección, invalidación de caché, reloj detenido, retroceso desde TeleOp, conservación del inicio de AUTO y reanudación sin otra descarga.
- 3 pruebas de frontend aprobadas y compilación de producción correcta.
- En 600 segundos del VOD local que estaba procesando el usuario: 20,803 segundos de ejecución, 24 muestras y 32 invocaciones del motor OCR; 13 muestras clasificadas como inspección. Es una medición de ese tramo, no una promesa para cualquier video o PC.
- En tres MP4 reales anteriores: límites [0,168] detectados en 22 muestras cada uno; tiempos de 6,964 s, 7,401 s y 6,498 s. Los recortes de prueba conservaron el inicio del archivo. Esta comprobación evalúa detección de límites, no la exactitud del scouting de Gemini.

La búsqueda sigue dependiendo de que el video muestre un reloj y contexto legibles. No se garantiza encontrar partidos cuya señal de inicio esté ausente ni clasificar correctamente cualquier diseño de transmisión. Se conservan las limitaciones experimentales de v3 para Gemini Web y tracking.
