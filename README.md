# Tamán Keet Scouting para Windows

1. Descarga `TamanKeet-Scouting-Windows.zip` desde Releases y extrae el ZIP completo en una carpeta.
2. Abre `API_KEYS.txt` y pega tus claves después de cada signo igual. Si descargaste el código fuente, copia `API_KEYS.example.txt` con el nombre `API_KEYS.txt`.
3. Abre `Iniciar Scouting.exe`. El primer inicio instala las dependencias. Después abre Captura AI y Scouting en el navegador.

El equipo necesita Python 3.11 o posterior, Node.js 22 o posterior con npm y FFmpeg. La instalación inicial necesita acceso a internet y también instala Streamlink. Si aparece un error de inicio, consulta `%LOCALAPPDATA%\TamanKeetScouting\logs`.

Captura AI usa `127.0.0.1:8000` y Scouting usa `127.0.0.1:5173`. Los recortes nuevos se guardan en la carpeta `recordings` de la copia extraída. Puedes cambiar el destino con `RECORDINGS_DIR` en un archivo `.env` local.

`API_KEYS.txt` y `.env` se ignoran en Git. Cada usuario aporta sus propias claves. Conserva juntos el ejecutable, los scripts y las dos apps.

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
