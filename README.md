# Tamán Keet Scouting para Windows

1. Descarga `TamanKeet-Scouting-Windows.zip` desde Releases y extrae el ZIP completo en una carpeta.
2. Abre `API_KEYS.txt` y pega tus claves después de cada signo igual. Si descargaste el código fuente, copia `API_KEYS.example.txt` con el nombre `API_KEYS.txt`.
3. Abre `Iniciar Scouting.exe`. El primer inicio instala las dependencias. Después abre Captura AI y Scouting en el navegador.

El equipo necesita Python 3.11 o posterior, Node.js 22 o posterior con npm y FFmpeg. La instalación inicial necesita acceso a internet y también instala Streamlink. Si aparece un error de inicio, consulta `%LOCALAPPDATA%\TamanKeetScouting\logs`.

Captura AI usa `127.0.0.1:8000` y Scouting usa `127.0.0.1:5173`. Los recortes nuevos se guardan en la carpeta `recordings` de la copia extraída. Puedes cambiar el destino con `RECORDINGS_DIR` en un archivo `.env` local.

`API_KEYS.txt` y `.env` se ignoran en Git. Cada usuario aporta sus propias claves. Conserva juntos el ejecutable, los scripts y las dos apps.
