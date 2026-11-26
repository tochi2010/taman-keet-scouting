# Gemini Web con Drive y Gmail

El modo predeterminado es `GEMINI_WEB_DRIVE`. Captura AI detecta la trompeta y la presencia del marcador final con las referencias de la transmisión, recorta el partido y guarda su trabajo. La subida corre por separado de la grabación. Drive devuelve el ID y el tamaño del MP4 antes de que Gmail mande el aviso. Gemini Web recibe el video como adjunto en el chat y produce el análisis. El programa valida el JSON y conserva el original para revisión de scouting.

## Autorizar Drive y Gmail en Windows

1. En un proyecto propio de [Google Cloud](https://console.cloud.google.com/), habilita [Google Drive API](https://console.cloud.google.com/apis/library/drive.googleapis.com) y [Gmail API](https://console.cloud.google.com/apis/library/gmail.googleapis.com). Mantén el proyecto en **Standard Tier**, que Google ofrece sin cargos. [Cuotas de Google Workspace](https://developers.google.com/workspace/guides/quota-usage-tiers)
2. En **Google Auth Platform → Branding**, configura el nombre de la app y los correos de asistencia y contacto. En **Audience**, elige **External** para una cuenta personal. Si el proyecto está en **Testing**, agrega tu cuenta de Google a **Test users**. Google suele caducar después de siete días los tokens de actualización emitidos para apps externas en Testing con estos permisos. Si caducan, vuelve a autorizar desde el asistente. [Caducidad de tokens OAuth](https://developers.google.com/identity/protocols/oauth2#expiration)
3. En **Data Access**, agrega `https://www.googleapis.com/auth/drive.file` y `https://www.googleapis.com/auth/gmail.send`. El primer permiso permite operar sobre archivos autorizados para el cliente. El segundo solo permite enviar correo. [Permisos de Drive](https://developers.google.com/workspace/drive/api/guides/api-specific-auth) · [Permisos de Gmail](https://developers.google.com/workspace/gmail/api/auth/scopes)
4. En **Clients → Create client**, elige **Desktop app**, crea el cliente y descarga su JSON. Guárdalo fuera del repositorio.
5. Desde el repositorio, ejecuta una vez `.\install.ps1` para instalar o actualizar las dependencias. Ejecuta `.\configure-google.ps1`, selecciona el JSON e indica el correo que recibirá los avisos. Deja el ID vacío para que el asistente cree una carpeta privada de Drive. Pega un ID existente solo si ese mismo cliente OAuth tiene acceso a la carpeta.
6. Pulsa **Autorizar Google**, elige tu cuenta y acepta los dos permisos. El asistente guarda la configuración en `.env` y el token, por defecto, en `%LOCALAPPDATA%\TamanKeetScouting\google-oauth-token.json`. Reinicia Captura AI y revisa **Cola de Gemini Web**. El primer correo se envía cuando Drive confirma el primer MP4.

```dotenv
ANALYSIS_MODE=GEMINI_WEB_DRIVE
GOOGLE_DRIVE_PATH=
GOOGLE_DRIVE_FOLDER_ID=
GOOGLE_OAUTH_CLIENT_FILE=
GOOGLE_OAUTH_TOKEN_FILE=
GMAIL_SCOUTING_ADDRESS=
GEMINI_GMAIL_MONITOR_ENABLED=false
GEMINI_MAX_INFLIGHT=15
GEMINI_RESULT_POLL_SECONDS=10
GEMINI_RESULT_TIMEOUT_SECONDS=600
ALLOW_PAID_API_FALLBACK=false
```

`GOOGLE_DRIVE_PATH` es opcional. Configúralo si quieres que el programa lea los resultados que deposites en la subcarpeta local sincronizada `03_Resultados_JSON`. El MP4 se sube por Drive API. Los archivos de configuración, el cliente OAuth, el token y las grabaciones deben permanecer fuera de Git. Las variables de entorno del proceso tienen prioridad sobre `.env`.

## Analizar un partido en Gemini Web

1. Abre [Captura AI](http://127.0.0.1:8000) y graba un partido con YouTube o Twitch, o usa **Añadir partido MP4 a la cola** si ya tienes el recorte.
2. Cuando el partido esté listo, abre **MP4 en Drive** y descárgalo. Usa **Copiar instrucciones** para obtener el prompt y el JSON Schema vinculados al partido.
3. Abre [Gemini Web](https://gemini.google.com/app) con la cuenta que tiene Google AI Pro. Inicia un chat, selecciona el modelo Pro si está disponible y adjunta el MP4 con **Subidas y herramientas → Subir archivos**. Pega las instrucciones y envía el mensaje. En Captura AI, marca **Enviado a Gemini** para iniciar el plazo de espera.
4. Cuando Gemini responda, pulsa **Pegar resultado** en el partido y pega el objeto JSON sin el bloque Markdown. Si configuraste la ruta sincronizada, también puedes colocar `<id_del_partido>.json` en `03_Resultados_JSON`.
5. El panel muestra **JSON validado** cuando coinciden el ID, el identificador de solicitud, el esquema, las alianzas y las evidencias dentro del clip. La revisión humana sigue siendo necesaria para confirmar las jugadas y la puntuación. El dashboard de Scouts muestra los resultados en cuanto se validan. Usa la acción de importación desde Captura AI para agregarlos a las fichas.

Si el correo aparece como **Envío del aviso sin confirmar**, revisa Enviados antes de usar **Reenviar aviso**. La cola conserva el MP4 y acepta JSON tardíos. Un envío con resultado rechazado puede corregirse y volver a importarse.

## Configurar una Tarea experimental de Gemini Pro

1. En [Gemini Web](https://gemini.google.com/app), usa tu cuenta personal con AI Pro, la misma que recibirá los avisos. Activa el historial de Gemini y verifica que el selector muestre **Tarea**. Para el monitor de Gmail, autoriza Google Workspace desde **Configuración → Apps conectadas** de Gemini. Es un permiso de Gemini independiente del OAuth del asistente.
2. En Captura AI, abre **Conectar Google → Instrucciones de la tarea con monitor de Gmail**. Copia el texto en **Tarea**, identifica el remitente exacto que autorizaste en el asistente y pide a Gemini que confirme el filtro con ese remitente y el asunto `[Tamán Keet] MP4 disponible:`. Guarda el monitor en **Programado**. Usa un primer MP4 para comprobar el resultado en el hilo.
3. Marca **Incluir instrucciones para un monitor de Gmail ya configurado** en el asistente, o guarda `GEMINI_GMAIL_MONITOR_ENABLED=true` en `.env` y reinicia Captura AI. Los nuevos avisos incluirán enlace privado, instrucciones, esquema y los identificadores de correlación.
4. Cuando Gmail acepte el aviso, la cola mostrará que el inicio de la Tarea está por verificar. Si ves la ejecución en Gemini, puedes pulsar **Marcar enviado a Gemini**. Si la Tarea produce un archivo JSON, usa el resultado del hilo en el panel o deposítalo en `03_Resultados_JSON` de la ruta sincronizada. Para evaluar una devolución sin intervención, crea esa subcarpeta privada bajo la carpeta de scouting en Drive y apunta `GOOGLE_DRIVE_PATH` a su carpeta padre sincronizada. Si Gemini no puede leer el MP4 o escribir el archivo, debe indicar en el hilo cuál de los pasos falló.

[Monitores de Gmail y tareas](https://support.google.com/gemini/answer/17094710) · [Formatos de salida de Tareas](https://support.google.com/gemini/answer/17094507)

## Alcance de la automatización y límites

El monitor puede disparar una Tarea por correo. La conexión de Google Workspace documenta que Gemini no puede acceder a videos guardados en Drive. La documentación de Tareas describe la lectura de archivos de Drive y la generación de JSON, sin confirmar la lectura visual de MP4 privados enlazados en una ejecución desatendida ni la entrega automática del archivo a una carpeta. El flujo implementado acepta el resultado si llega, y mantiene disponible el envío manual del video. La función independiente de enviar directamente a `gemini@google.com` requiere una cuenta personal basada en Estados Unidos. [Conexión con Workspace](https://support.google.com/gemini/answer/15229592) · [Tareas por correo](https://support.google.com/gemini/answer/18745518)

Google publica un máximo de **15 Tareas en ejecución** y **50 programaciones activas** de Tareas con AI Pro o Ultra. Las ejecuciones pueden retrasarse y los límites de uso dependen de la carga. Las acciones programadas de chat son otra función, con un máximo de 10 agendas. Google publica hasta 2 GB por video y una hora total de video adjunto para AI Pro. `GEMINI_MAX_INFLIGHT` limita los trabajos activos de esta cola de manera experimental. No expresa solicitudes por minuto. Por omisión, la cola comprueba resultados cada 10 segundos y empieza el plazo de 600 segundos al registrar el envío manual o al confirmar Gmail el aviso experimental. Los JSON tardíos siguen siendo válidos. [Límites de Tareas](https://support.google.com/gemini/answer/17094710) · [Agendas del chat](https://support.google.com/gemini/answer/16316416) · [Límites de adjuntos](https://support.google.com/gemini/answer/14903178)

### Resultado de la prueba real

Se comprobó OAuth con los permisos de Drive y Gmail, la subida privada de un partido de 3 min 40 s y la recepción del aviso en Gmail. Para una carpeta preexistente que devuelve `404` con `drive.file`, el asistente puede crear una carpeta autorizada. Luego puedes mover esa carpeta desde Drive al destino con tu propia sesión.

Gemini Web no devolvió un análisis al recibir el enlace privado. Al adjuntar el MP4 original, Hydrogen y Neon informaron que no podían abrir sus fotogramas. Una copia del mismo partido grabada en H.264 Baseline a 30 fps con audio AAC sí devolvió el JSON al adjuntarla en un chat nuevo con Neon. Después de pegarla en Captura AI, la cola confirmó cuatro robots, trayectorias y evidencias según el esquema. Los datos siguen sujetos a revisión de scouting.

Si Gemini muestra el mismo error con el MP4 original, esta conversión solo cambia el formato de video y audio. Adjunta la copia y usa las instrucciones del partido original para conservar su identificador. La tarea con disparador y devolución automáticos sigue sin verificarse.

```powershell
ffmpeg -n -i partido.mp4 -vf "fps=30,scale=854:480,setsar=1" -c:v libx264 -preset ultrafast -profile:v baseline -pix_fmt yuv420p -crf 26 -c:a aac -ar 48000 -b:a 96k -map_metadata -1 -movflags +faststart partido_compatible.mp4
```

## Modos anteriores

Para volver al comportamiento anterior, selecciona explícitamente `ANALYSIS_MODE=LOCAL_ONLY` como en la configuración original y reinicia. Las funciones locales y de proveedores anteriores conservan su funcionamiento y sus propios requisitos en ese modo. Los trabajos de Gemini Web conservan su estado hasta volver a seleccionar el modo web.
