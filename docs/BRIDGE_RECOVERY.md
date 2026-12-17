# Puente supervisado — v3.2 experimental

Esta actualización corrige dos fallos observados en las instancias locales: `TargetClosedError` al cerrarse/perderse Chrome y navegación interrumpida por una redirección al inicio de sesión institucional. Antes esos fallos detenían todo el puente. Se conserva el detector rápido de v3.1 y el resto del scouting.

## Recuperación

- Supervisor del proceso: reinicia el puente si termina inesperadamente, con pausas crecientes. Detener Gemini desactiva expresamente ese supervisor.
- Reinicio de la sesión de navegador tras un cierre o error de Playwright. Se conserva el perfil dedicado y se reutilizan sus pestañas.
- Identidad persistente del worker y reclamación recuperable: un reinicio puede recuperar su trabajo activo sin esperar a que expire el lease.
- Checkpoint local y en la cola antes de enviar: fase, conversación Gemini y estado del envío. El puente recupera respuestas de la conversación existente en lugar de adjuntar/enviar de nuevo a ciegas.
- Bandeja de salida persistente y archivo de las respuestas originales. Si el guardado local pierde una confirmación, se reintenta la entrega; la recepción reconoce el mismo claim y contenido y evita una segunda importación.
- Heartbeat y renovación de lease. La interfaz muestra el estado, la última señal y el número de reinicios del supervisor.
- Reintentos limitados para conexión HTTP local, navegación y corrección de JSON incompleto. La revisión de evidencia mantiene su límite anterior de tres correcciones.
- Un trabajo que falla repetidamente queda pendiente y los demás pueden continuar. Archivos de cola dañados o MP4 ausentes no ocultan el resto de trabajos.
- Un reintento manual o una nueva revisión crea una generación nueva; no reutiliza como nuevo un resultado viejo de la bandeja de salida. Se conservan sus archivos originales.
- Los mensajes diagnósticos nuevos eliminan los parámetros de consultas de las URL, incluidos los de las redirecciones SAML.

## Acceso a Google

El puente no introduce credenciales ni resuelve verificaciones. Si Google o el acceso institucional piden login, muestra `LOGIN_REQUIRED` y espera en esa ventana con la cola guardada. Si detecta una verificación, muestra `USER_ACTION_REQUIRED`. El usuario completa ese paso; el programa puede continuar al volver a Gemini.

Esto no elimina las restricciones de Gemini Web ni garantiza funcionamiento continuo frente a cambios de su interfaz, límites de servicio o falta de conexión. Si un envío se interrumpe antes de guardar una URL de conversación recuperable, ese partido queda pendiente para evitar un reenvío ambiguo. No se declara terminado ni se inventan datos.

## Pruebas

Las pruebas nuevas inyectan caída de navegador, pérdida de confirmación HTTP, respuestas incompletas, reinicio del worker, caducidad/propiedad del checkpoint, reintentos, cambio de generación, cola dañada y espera durante acceso institucional. Incluyen un recorrido del worker que reabre una sesión y entrega el mismo partido después de una caída simulada.

La prueba local de Chrome usa un perfil temporal y una página sintética para verificar dos pestañas, carga de archivo, editor y extracción de JSON. No utiliza cookies personales, no inicia sesión ni envía videos a Google.

El archivo de resultados de la Release detalla las cifras finales. La recuperación frente a errores se valida con inyección de fallos y pruebas locales; no equivale a certificar todos los estados posibles del servicio Gemini.
