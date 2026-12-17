# Tamán Keet — ejecutable de scouting

> **Estado experimental — 17 de diciembre de 2026.** El código y el ejecutable se conservan para continuar el desarrollo. La última comprobación del VOD de Tulsa (`EhVrHhs5sEM`) recorrió el video completo, generó un clip y terminó sin partidos guardados: Gemini agotó el plazo de respuesta y el puente quedó en pausa. La detección no garantiza encontrar todos los partidos. Las pruebas automatizadas y la compilación no equivalen a una verificación completa del análisis de una transmisión. Twitch no se probó con una captura real.

La interfaz principal integra **Captura automática**, **Captura manual**, **Partidos** y **Análisis**. Los registros validados se proyectan desde SQLite al formato de la página y se guardan también en IndexedDB, conservando correcciones manuales. La revisión de Gemini exige evidencia, explica valores desconocidos y permite hasta tres pasadas correctivas. Los valores desconocidos permanecen como `null`.

Para iniciar desde el código en Windows, instala Python 3.11+, Node.js, Chrome y FFmpeg, y ejecuta en la raíz:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[test,package]"
npm.cmd ci --prefix Scouts
npm.cmd run build --prefix Scouts
.\.venv\Scripts\python.exe -m desktop.automatic_launcher
```

El lanzador usa el puerto 8001 y la app empaquetada en `/app/`. Si ya existe una interfaz de Scouting en 5173, la utiliza. Copia `API_KEYS.example.txt` a `API_KEYS.txt` solo si necesitas configurar integraciones; ese archivo, las sesiones de navegador, las bases de datos y las grabaciones son privados y no se publican en Git.

Para generar el ejecutable, ejecuta `build-exe.ps1` después de compilar el frontend. El binario requiere conservar su carpeta externa `TamanKeetData` para mantener datos y sesión entre aperturas. Una instalación nueva comienza sin la sesión de Google de esta computadora.

## Historial de la primera prueba de YouTube

El texto siguiente describe una prueba anterior con `sDwerHJt-Xg`; no representa el estado del VOD de Tulsa ni una garantía de funcionamiento autónomo.


Abre `TamanKeet-Scouting.exe`, pega un enlace autorizado de YouTube y pulsa **Comenzar**. El programa abre el panel y el navegador dedicado de Gemini. No necesitas abrir terminales, instalar Python ni iniciar Node. Usa Chrome, que ya está instalado en esta computadora.

El ejecutable guarda sus datos junto a él en `TamanKeetData`. Conserva esa carpeta al mover el programa: contiene SQLite, grabaciones, copias de seguridad y la sesión dedicada de Gemini. La sesión iniciada durante esta prueba se conserva en esta computadora. En otra computadora debes iniciar sesión en Google.

La aplicación detecta si el enlace es un video o una transmisión, descarga o captura la fuente, busca el cronómetro y la información del marcador con OCR, genera MP4 por partido y los encola. Gemini recibe los videos a través del navegador. Cada JSON pasa por el esquema original; solamente después de confirmar la transacción se informa que está guardado en SQLite.

El panel tiene Live Control Center, Match Monitor, Team Analytics y Database Manager. Muestra progreso de descarga, tiempo de captura y de análisis local, cola, errores, cobertura por métrica y exportaciones CSV/JSON. Gemini no proporciona un porcentaje de análisis; la interfaz muestra espera y tiempo transcurrido. Se pueden corregir los intervalos y cargar JSON manualmente.

Para detener la captura usa **Detener captura**. Para detener el envío a Gemini usa **Detener Gemini**. Para cerrar el servidor, cierra la ventana de consola del ejecutable. El programa elige otro puerto cuando la instalación anterior ocupa 8000; no termina procesos ajenos.

## Resultado real de la prueba

Video autorizado: https://www.youtube.com/watch?v=sDwerHJt-Xg

- Detección y recorte automático del partido 3: segundos 3574–3742 del video original; MP4 de 168 segundos.
- Gemini identificó rojo: 417 y 23849; azul: 37028 y 9880.
- Se validó y guardó 1 partido y sus 4 robots en SQLite.
- Los lanzamientos autónomos devueltos fueron 2, 0, 0 y 1, respectivamente, con sus evidencias en el resultado.
- Las puntuaciones finales y los conteos individuales de TeleOp no confirmables quedaron en null. No se sustituyeron por cero.
- Integridad de SQLite: ok.
- La fuente completa descargada se conserva para continuar detectando los demás partidos. Esa detección y la cola de Gemini pueden tardar; tener un primer partido guardado no significa que se haya procesado todo el evento.

La detección usa señales visibles y puede pedir revisión cuando una transmisión oculta o cambia el marcador. No se inventan límites o equipos para forzar un resultado. El modo manual sigue disponible.

## FIRST y pruebas

FIRST es opcional. Para usarlo, configura FIRST_API_USERNAME, FIRST_API_TOKEN, FIRST_API_BASE_URL y FIRST_SEASON en el archivo `.env` de TamanKeetData. Sin credenciales se conserva el flujo local. Las rutas se verificaron contra el esquema oficial https://ftc-events.firstinspires.org/swagger/v2.0/swagger.json. La consulta autenticada y una transmisión real en directo no se probaron en esta sesión.

Pasaron 61 pruebas automatizadas con bases temporales. También se verificaron la compilación del frontend, descarga autorizada, OCR sobre video real, recorte, envío real a Gemini, validación JSON, persistencia y consultas de estadísticas. El ejecutable entregado pasó su autoprueba de Python, OCR y FFmpeg. Se verificaron sus endpoints reales en 8001, la interfaz manual empaquetada y el acceso a su API; la sesión de Gemini quedó disponible sin otro inicio de sesión.

## Código y arquitectura

Repositorio local:
C:\Users\tobia\Documents\Codex\2026-11-25\actualiza-mi-repositorio-tochi2010-taman-keet\work\taman-keet-scouting

Rama: feat/automated-scouting. No se publicó en GitHub. Se conservaron los cambios previos del usuario en MatchList.tsx, ScoutingSchedule.tsx y sus archivos de Hermes.

Flujo: enlace → capture_jobs en SQLite → yt-dlp/FFmpeg → OCR selectivo y límites → MP4/reporte → cola local en disco y espejo analysis_jobs → navegador dedicado Gemini → esquema original → transacción gemini_matches + gemini_robots → estadísticas SQLite. Las revisiones anteriores quedan en analysis_revisions. Los JSON históricos se reconcilian al inicio. Los estados de SQLite fallidos conservan los archivos y se reintentan. Los tokens de correlación no salen en los endpoints públicos nuevos.

Módulos principales añadidos: capture/automated.py, capture/scoreboard_ocr.py, capture/encoding.py, backend/scouting_store.py, backend/scouting_api.py, integrations/first_api.py, integrations/official_compare.py, integrations/browser_manager.py, integrations/gemini_browser_agent.py, desktop/automatic_launcher.py y frontend/control.html. También se añadieron el panel SQLite a React, pruebas, esquema exportado y build-exe.ps1. Se adaptaron backend/app.py, backend/config.py, backend/db.py, capture/service.py, integrations/web_queue_local.py, pyproject.toml y start-all.ps1.

El codificador AMD AMF se prueba antes de usarlo; si falla se vuelve a CPU. La autoprueba de esta máquina eligió libx264. No se usa CUDA.

Para trabajar desde el código:

```powershell
.\.venv\Scripts\python.exe -m desktop.automatic_launcher
```

Para compilar de nuevo, después de construir Scouts con npm run build:

```powershell
.\build-exe.ps1
```

El esquema original de integrations/drive_bridge.py y la importación de cuatro archivos por robot se conservan. El nuevo panel principal calcula sus métricas desde SQLite; el enlace «Scouting manual» mantiene disponible la interfaz anterior y su funcionamiento offline.
