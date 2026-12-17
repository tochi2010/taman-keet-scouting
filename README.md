# Tamán Keet Scouting para Windows

> Esta rama incluye la app unificada y el analizador automático **experimental**. Hay fallos pendientes en la detección de algunos videos y en la recepción de respuestas de Gemini. Consulta [estado actual e instrucciones del nuevo ejecutable](docs/AUTOMATED_SCOUTING.md) antes de usarlo.

1. Descarga `TamanKeet-Scouting-Windows.zip` desde Releases y extrae el ZIP completo en una carpeta.
2. Abre `Iniciar Scouting.exe`. El primer inicio instala las dependencias de Python y de la interfaz web.
3. Usa la pestaña **Captura** para empezar. También puedes iniciar la app con `.\start-all.ps1`.

El equipo necesita Python 3.11 o posterior, Node.js 22 o posterior con npm y FFmpeg. La instalación inicial necesita acceso a internet y también instala Streamlink. Si aparece un error de inicio, consulta `%LOCALAPPDATA%\TamanKeetScouting\logs`.

Captura AI usa `127.0.0.1:8000` y Scouting usa `127.0.0.1:5173`. Los recortes nuevos se guardan en la carpeta `recordings` de la copia extraída. Puedes cambiar el destino con `RECORDINGS_DIR` en un archivo `.env` local.

`API_KEYS.txt` y `.env` se ignoran en Git. Cada usuario aporta sus propias claves. Conserva juntos el ejecutable, los scripts y las dos apps.

## Gemini Web con archivos locales

Las instalaciones nuevas usan `GEMINI_WEB_LOCAL` con `ALLOW_PAID_API_FALLBACK=false` por defecto. El lanzador abre [Scouting → Captura](http://127.0.0.1:5173/?vista=captura).

1. Graba un directo o añade un MP4 en **Captura**. Los recortes aparecen numerados y se pueden reproducir desde la pestaña.
2. Copia el prompt del video seleccionado y adjunta ese mismo MP4 en Gemini Web. El análisis visual se hace en la sesión de Gemini del navegador.
3. Crea la carpeta `C:\Scouting` si todavía no existe y guarda ahí los cuatro JSON de equipo o usa **Pegar JSON de Gemini**. La app reúne y valida los archivos, y muestra el resultado en **Partidos** con el juego **FTC BIOBUZZ**. Puedes cambiar la bandeja con `GEMINI_MANUAL_INBOX`.

La bandeja funciona mientras Captura AI esté en ejecución. Los archivos con errores se guardan en **Por revisar** con una explicación. Este modo funciona sin Drive, Gmail ni claves de inteligencia artificial.

Para ingresar credenciales de Twitch, abre **Captura → Configurar Twitch** y pega el `Client ID` y `Client Secret`. El servidor local los verifica con Twitch y guarda únicamente esos dos campos en `API_KEYS.txt`.

## Gemini Web con Drive y Gmail

Para usar este modo, configura `ANALYSIS_MODE=GEMINI_WEB_DRIVE` en tu `.env` y sigue la [guía de autorización](docs/GEMINI_WEB_BRIDGE.md).

Captura AI sube los partidos automáticamente a Drive y avisa por Gmail. El análisis visual se realiza al adjuntar el MP4 en Gemini Web. Captura AI recibe el JSON y lo valida para revisión de scouting.

## Visión híbrida local + NVIDIA NIM (beta)

La captura AI ahora puede generar observaciones **locales** de HIVE TIPs para clips de partidos, usando OpenCV y plantillas de cámara fija. Se necesita calibrar los dos estados de cada HIVE antes de utilizarla. La importación de estas observaciones a fichas individuales NO es automática: los cambios de estado no determinan por sí solos qué equipo los provocó.

En el centro de captura: **Visión local** analiza un recorte existente y **NIM: revisar TIPs** solicita una segunda interpretación puntual (requiere NVIDIA_API_KEY, confirmación y cuota disponible). Los eventos permanecen pendientes de revisión; no se suman automáticamente como puntos oficiales. Los resultados se guardan en el JSON del partido.

Guía de calibración, pruebas y limitaciones: [docs/LOCAL_HYBRID_SCOUTING.md](docs/LOCAL_HYBRID_SCOUTING.md).

## Ventanas de procesamiento por partido

En **Captura AI** (http://127.0.0.1:8000) aparece la sección
**Ventanas por partido**. Cada recorte de video obtiene una tarjeta
individual. Pulsa **Abrir ventana** para ver, en su propia ventana:

- Etapa exacta del pipeline: OpenCV, identificación, fases y NVIDIA.
- Fotograma del clip visitado realmente por OpenCV y contornos de los HIVE
  configurados (solo **zonas calibradas**, no detección de robots).
- Segundos y fotogramas visitados con un indicador de progreso local real.
- Video reproducible, eventos HIVE para saltar a la marca de tiempo.
- Alianzas, puntuaciones identificadas como oficiales o estimadas,
  campos pendientes y revisiones que exigen aprobación humana.

Abrir la ventana NO genera llamadas de IA; solo consulta el reporte local cada
~1.7 segundos. El video se habilita **después de terminar el partido y guardar
su recorte**; mientras está en curso, Captura AI muestra la vista general en
directo. Se puede abrir más de una ventana, pero hay que hacerlo mediante clic
para respetar los bloqueos de popups del navegador.

El botón **Ver historial completo** muestra recortes antiguos si hay más de
veinte partidas. La detección de HIVE TIPS exige las plantillas A/B de
[calibración local](docs/LOCAL_HYBRID_SCOUTING.md); sin ellas se muestra
«sin calibrar», **no cero TIPs**. LEAVE, PARK, tracking de robots y CELL/FLOWERS
aún requieren modelos visuales entrenados y pruebas reales.

## Visualizador Python local (OpenCV)
En Windows, con un modo anterior seleccionado, **Iniciar Scouting.exe** o `start-all.ps1` abre
una ventana adicional **TAMÁN KEET / OPEN CV LIVE**.

- **Directo:** muestra los fotogramas obtenidos de la vista previa de Captura AI
  cuando se inicia Twitch/YouTube; solo utiliza el backend local.
- **Abrir video:** usa cualquier video de un match guardado en la PC.
- **Contornos de movimiento:** en amarillo, son diferencias visuales en la
  imagen; no se deben confundir con robots detectados.
- **Wireframes / puntos ópticos:** escribe el número del equipo y dibuja un
  rectángulo sobre su robot con el mouse; OpenCV rastrea sus puntos de textura
  y muestra su trayectoria. La etiqueta de equipo la introdujo el humano.
  **No son los huesos mecánicos ni el verdadero pose/skeleton del robot**.
- **HIVE:** si existen cuatro plantillas calibradas A/B para ambas alianzas
  en `config/local_vision.json`, se muestran el estado y las transiciones
  visibles. Es una estimación que necesita revisión, no puntos oficiales.

No se envían imágenes a Gemini/NVIDIA en esta ventana. Los resultados de
seguimiento manual son diagnósticos y **no se importan automáticamente como
puntuación en el formulario de scouting**. Un corte de cámara suspende el
tracking; marca nuevamente los robots cuando vuelvan a aparecer.

Para iniciar solo la ventana:
```powershell
.\.venv\Scripts\python.exe -m desktop.monitor
```

Para abrir un video:
```powershell
.\.venv\Scripts\python.exe -m desktop.monitor --file "C:\ruta\partido.mp4"
```

Para ejecutar el proyecto sin la ventana Python:
```powershell
.\start-all.ps1 -NoDesktop
```

En Windows, instala Python con Tkinter (incluido normalmente en el instalador
oficial de python.org). `opencv-python-headless` funciona porque la
interfaz usa Tkinter, no `cv2.imshow`. Para **detección automática real de
robots, sus chasis o su geometría** hace falta entrenar un detector de
objetos/pose y probarlo con videos BIOBUZZ.
