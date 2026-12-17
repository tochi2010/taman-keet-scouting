# Hermes Bridge para Gemini Web Local - Guía de Instalación y Uso

## Resumen

Este documento describe la implementación del modo **GEMINI_WEB_LOCAL** para el sistema Tamán Keet Scouting. Este modo permite analizar videos MP4 locales usando **Gemini Web** (la interfaz web de Google Gemini) sin subir archivos a Google Drive ni usar Gmail.

### Flujo de trabajo

```
MP4 local → Cola local (READY) → Usuario copia instrucciones → Abre Gemini Web
→ Adjunta MP4 manualmente → Pega prompt → Envía → Copia JSON respuesta
→ Pega en panel local → Validación automática → Dashboard
```

## Requisitos previos

- Python 3.11+
- Node.js 22+ con npm
- FFmpeg instalado y en PATH
- Cuenta de Google con **Gemini AI Pro** (necesario para subir videos a Gemini Web)
- Navegador web (Opera, Chrome, Edge, Firefox)

## Instalación

### 1. Clonar y configurar el repositorio

```powershell
cd C:\Users\tobia\Documents\Codex\2026-11-25\actualiza-mi-repositorio-tochi2010-taman-keet\work\taman-keet-scouting
```

### 2. Crear entorno virtual e instalar dependencias

```powershell
python -m venv .venv
.\.venv\Scripts\activate
pip install -e .[test]
```

### 3. Instalar dependencias del frontend

```powershell
cd frontend
npm install
npm run build
cd ..
```

### 4. Configurar modo local

Crear o editar el archivo `.env` en la raíz del proyecto:

```env
ANALYSIS_MODE=GEMINI_WEB_LOCAL
```

**Nota:** No se requieren credenciales de Google Drive, Gmail, ni API keys para este modo.

### 5. Verificar instalación

```powershell
.\.venv\Scripts\python.exe -m pytest tests/ -v
```

Deberían pasar **43 tests** (29 originales + 14 nuevos para la cola local).

## Inicio del sistema

### Opción 1: Inicio completo (backend + frontend)

```powershell
# Terminal 1 - Backend
.\.venv\Scripts\python.exe -m uvicorn backend.app:app --host 127.0.0.1 --port 8000

# Terminal 2 - Frontend (opcional, si no usas el build estático)
cd frontend
npm run dev
```

### Opción 2: Usar el ejecutable incluido

```powershell
.\Iniciar Scouting.exe
```

El primer inicio instalará dependencias automáticamente.

## Uso del panel "Cola Gemini Web Local"

1. Abre http://127.0.0.1:8000 en tu navegador
2. Verás el panel **"Cola Gemini Web Local"** (se muestra automáticamente en modo GEMINI_WEB_LOCAL)
3. Haz clic en **"Añadir partido MP4 a la cola local"** y selecciona tu archivo .mp4
4. El partido aparecerá en la cola con estado **READY**

### Flujo manual paso a paso

Para cada partido en la cola:

1. **Copiar instrucciones** → Copia al portapapeles el prompt completo con schema JSON
2. **Abrir Gemini Web** → Se abre https://gemini.google.com/app en nueva pestaña
3. En Gemini Web:
   - Inicia un chat nuevo
   - Selecciona modelo **Gemini 2.5 Pro** (o el mejor disponible)
   - **Cargas y herramientas** → **Subir archivos** → Selecciona el mismo MP4
   - Espera a que procese el video
   - Pega el prompt (Ctrl+V) y presiona Enter
4. Cuando Gemini responda:
   - Copia **solo el JSON** de la respuesta (sin markdown, sin texto extra)
4. **Volver al panel local** → **Pegar resultado** → Pega el JSON (Ctrl+V)
5. El sistema valida automáticamente → Estado **VALIDATED** → Aparece en dashboard

## Estados de la cola

| Estado | Significado | Acción requerida |
|--------|-------------|------------------|
| `QUEUED` | MP4 recibido, procesando | Esperar |
| `READY` | MP4 listo, prompt generado | Copiar instrucciones, abrir Gemini Web |
| `AWAITING_USER` | Instrucciones copiadas | Adjuntar MP4 en Gemini Web, pegar prompt |
| `WAITING` | Prompt enviado a Gemini | Esperar respuesta |
| `RECEIVED` | JSON recibido, validando | Esperar validación |
| `VALIDATED` | ✅ JSON válido | Ver en dashboard |
| `INVALID` | ❌ JSON inválido | Revisar error, reintentar |
| `EXPIRED` | ⏰ Timeout (default 10 min) | Reintentar |

## Validación automática

El sistema valida **estrictamente** el JSON recibido usando el schema real del repositorio (`integrations/drive_bridge.py`):

- Estructura completa del match (equipos, puntuaciones, robots, evidencia)
- Coherencia entre alianzas y robots
- Evidencia temporal dentro de la duración del video
- Schema de robots con todos los campos requeridos
- Trayectorias (track) con coordenadas válidas

Si el JSON no pasa la validación → estado **INVALID** con mensaje de error específico.

## Configuración avanzada

Variables de entorno en `.env`:

```env
# Modo de análisis (OBLIGATORIO para modo local)
ANALYSIS_MODE=GEMINI_WEB_LOCAL

# Límite de trabajos simultáneos en espera de respuesta (default: 15)
GEMINI_MAX_INFLIGHT=15

# Segundos entre sondeos de la cola (default: 10)
GEMINI_RESULT_POLL_SECONDS=10

# Timeout para respuesta de Gemini en segundos (default: 600 = 10 min)
GEMINI_RESULT_TIMEOUT_SECONDS=600
```

## Solución de problemas

### "El JSON no cumple el esquema en..."
- El JSON pegado no tiene la estructura esperada
- Verifica que copiaste **solo el JSON** (sin texto extra, sin ```json``` markdown)
- Revisa el error específico en el panel (ej: "en robots.0", "en scoreboardEvidence.redScore")

### "Gemini no devolvió un JSON dentro del tiempo configurado"
- Aumenta `GEMINI_RESULT_TIMEOUT_SECONDS`
- O el partido es muy largo y Gemini tarda más

### "El MP4 supera el máximo de 2 GB"
- Los videos de FTC no deberían exceder 2 GB
- Verifica el archivo con ffprobe: `ffprobe -v error -show_entries format=duration archivo.mp4`

### El panel no aparece
- Verifica que `.env` tenga `ANALYSIS_MODE=GEMINI_WEB_LOCAL`
- Reinicia el backend después de cambiar `.env`

### Gemini Web no deja subir el video
- Necesitas cuenta **Google AI Pro** (suscripción de pago)
- Verifica que el modelo seleccionado soporte video (Gemini 2.5 Pro sí)
- Límite: 2 GB por video, 1 hora total

## Limitaciones conocidas

### Automatización NO implementada
El sistema **NO** automatiza actualmente:
- Subida del MP4 a Gemini Web (requiere interacción manual en UI)
- Envío del prompt
- Extracción de la respuesta JSON
- Manejo de login/autenticación de Google

**Razón:** Gemini Web no tiene API oficial para este flujo. La automatización requeriría:
- Manejo de sesión autenticada (cookies, OAuth)
- Interacción con UI dinámica (dropdown de subida, botones)
- Parsing de respuesta variable (bloques de código, texto plano)
- Cumplimiento de anti-bot/rate limits de Google

### Workflow actual: ASISTIDO MANUAL
El usuario **debe** realizar los pasos en Gemini Web manualmente. El sistema:
✅ Genera prompt + schema exacto
✅ Valida JSON recibido
✅ Maneja cola, timeouts, reintentos
✅ Actualiza dashboard automáticamente

## Tests

```powershell
# Todos los tests
.\.venv\Scripts\python.exe -m pytest tests/ -v

# Solo tests de la cola local
.\.venv\Scripts\python.exe -m pytest tests/test_web_queue_local.py -v
```

### Tests incluidos (14 nuevos)
- `test_enqueue_creates_web_job` - Encolado crea job web
- `test_enqueue_idempotent` - Encolado idempotente
- `test_write_state_updates_analysis_stage` - Estados actualizan stage
- `test_jobs_yields_only_local_reports` - Solo reportes modo local
- `test_accept_pending_validates_and_marks_validated` - Validación exitosa
- `test_accept_pending_invalid_json_marks_invalid` - JSON inválido → INVALID
- `test_prompt_returns_instructions` - Prompt incluye matchId, token, schema
- `test_mark_submitted_moves_to_waiting` - Marcar enviado → WAITING
- `test_mark_awaiting_user_moves_to_awaiting` - Marcar adjuntado → AWAITING_USER
- `test_store_result_saves_to_inbox` - Guardar resultado → RECEIVED
- `test_retry_job_resets_to_queued` - Reintentar → QUEUED
- `test_tick_processes_queued` - Worker procesa QUEUED → READY
- `test_snapshot_returns_job_state` - Snapshot devuelve estado
- `test_is_web_report_detects_local_mode` - Detección correcta de modo

## Archivos modificados/creados

### Nuevos
- `integrations/web_queue_local.py` - Cola durable local
- `backend/web_bridge_local.py` - Endpoints API /api/gemini-web-local/*
- `frontend/gemini-web-local.js` - Panel frontend
- `integrations/hermes_bridge.py` - Bridge (modo manual actual)
- `tests/test_web_queue_local.py` - 14 tests unitarios

### Modificados
- `backend/config.py` - Property `gemini_web_local`, bloqueo legacy
- `backend/app.py` - Router local, startup/shutdown, providers, reports
- `frontend/app.js` - Integración panel local + polling `local_web_only`

## Verificación rápida

```powershell
# 1. Verificar modo
.\.venv\Scripts\python.exe -c "from backend.config import settings; print(settings.analysis_mode, settings.gemini_web_local)"

# 2. Iniciar backend
.\.venv\Scripts\python.exe -m uvicorn backend.app:app --host 127.0.0.1 --port 8000

# 3. Probar endpoints
curl http://127.0.0.1:8000/api/health
curl http://127.0.0.1:8000/api/providers
curl http://127.0.0.1:8000/api/gemini-web-local/setup

# 4. Abrir frontend
# http://127.0.0.1:8000
```

## Próximos pasos (automatización futura)

Para implementar automatización completa se necesita:

1. **Sesión persistente**: Mantener cookies/autenticación de Google entre ejecuciones
2. **UI interaction robusta**: Usar `computer_use` o `browser_exec` con selectores estables
3. **Response parsing**: Extraer JSON de último mensaje (bloque código o texto)
4. **Error handling**: Reintentar en rate limits, detectar CAPTCHA/bloqueos
5. **Testing**: Probar con videos reales de diferentes duraciones

---

**Estado actual:** ✅ Funcional para workflow manual asistido
**Automatización:** 🚧 Pendiente - documentada en `integrations/hermes_bridge.py`
