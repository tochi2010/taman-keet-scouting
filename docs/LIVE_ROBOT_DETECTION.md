# Detección de robots durante el partido (BIOBUZZ)

## Qué funciona ya sin entrenar un modelo
La captura detecta la trompeta y la pantalla de resultados con su perfil calibrado.
Ahora **procesa los segmentos cerrados de FFmpeg mientras se está jugando**,
en una cola de un segmento como máximo. La primera vista se actualiza cuando
se confirma que el partido empezó y el primer segmento queda disponible.
Esto introduce al menos la latencia de segmentación (aproximadamente 2 segundos)
más el tiempo de inferencia; no equivale a video instantáneo.

En **Captura AI**, sección *Visión local durante el match*, verás:
- Imagen de video anotada, fotogramas analizados, segundo estimado del match
- Tiempo de inferencia por fotograma y cantidad de segmentos descartados
- Si no hay pesos reales, **solo contornos de movimiento**; no se inventan robots
- Si hay pesos válidos, cajas de robots, identificadores temporales de tracking
  y trayectorias (sin asignar números de equipo)
- La ventana Tkinter de Python preferirá también esta vista procesada

No se envían fotogramas a servicios externos en el trabajador local.
La fase de scouting posterior al partido mantiene la integración existente
con Gemini/NVIDIA y su consumo independiente.

## Estado de entrenamiento
**No existe en este repositorio un dataset etiquetado de robots BIOBUZZ ni
pesos entrenados.** Por tanto, tras actualizar, el modo por defecto sigue
siendo `MOTION_ONLY`. No se ha entrenado ni validado un detector real sobre
transmisiones de competencia. Prohibido etiquetar contornos de movimiento
como robots.

Hay datos públicos relacionados, NO suficientes para afirmar un detector válido
de los cuatro robots del partido:
- [BioBuzz Pollen Detection (FTC 11093)](https://universe.roboflow.com/biobuzz/biobuzz-pollen-detection/dataset/6)
  contiene imágenes etiquetadas de POLLEN; no sirve para *robot* sin
  nuevas etiquetas de robot.
- [FTC Robot Detection](https://universe.roboflow.com/ftc-iuzkh/robodetection-zjnwm):
  revisar su contenido y condiciones antes de reutilizarlo. Es de otro contexto.
- [ScoutingDataset](https://universe.roboflow.com/la-salle-bot-2024/scoutingdataset)
  es de FRC y **no sustituye** al entrenamiento de robots FTC BIOBUZZ.

## Cómo crear un dataset útil
1. Usa videos de partido con derechos de uso adecuados, preferiblemente cámaras
   completas de torneo, de **varios eventos y ángulos diferentes**.
2. Extrae muestras espaciadas desde Windows:

   ```powershell
   .\.venv\Scripts\python.exe -m training.extract_frames recordings\partido_ejemplo.mp4 --spacing 1.5 --max-images 700
   ```

3. Anota **todos** los robots visibles con cajas (un solo nombre de clase: `robot`)
   en Roboflow, CVAT o Label Studio. No anotes elementos del juego como robots.
   Mantén splits independientes por **partido** para evitar fuga entre entrenamiento
   y validación. Reserva partidos completos de distintas competencias para test.
4. Exporta a formato Ultralytics YOLO a:
   `training/data/ftc_robot/` con `data.yaml`, `images/`, `labels/`.
5. En máquina con GPU para entrenamiento (NVIDIA CUDA o CPU si no hay alternativa):

   ```powershell
   .\.venv\Scripts\python.exe -m pip install -e ".[training]"
   .\.venv\Scripts\python.exe -m training.train_robot --data training/data/ftc_robot/data.yaml --epochs 35 --imgsz 640 --device cpu
   ```

   El ejemplo usa CPU por portabilidad; en tu RX 6600 Windows no asumir soporte
   CUDA/ROCm para entrenamiento. Entrenar en GPU de nube será normalmente
   más práctico. `--device 0` solo cuando PyTorch detecte una GPU compatible.
   **NO ENTRENAR** sin revisar etiquetas reales.

6. El script valida y exporta un YOLO26 de salida `[1,N,6]` a
   `models/ftc_robot.onnx`, con `models/ftc_robot.names.json`.
   Reinicia Captura AI. Solo entonces pasará a `YOLO26_ONNX`.
   Compara el detector con el test de partidos completamente distintos:
   precisión, recall, falsos positivos, errores por oclusión, y capacidad de
   mantener el ID. Una sola mAP alta no acredita scouting individual.

## Rendimiento
El objetivo inicial es **4 muestras de video por segundo**, inferencia a
resolución 640×640 y visualización redimensionada a 840 píxeles. No es una
garantía de FPS sobre tu RX 6600.

En Windows se instala ONNX Runtime **DirectML**. Si no está disponible,
se usa CPU con indicación explícita. Segundos de video, latencia y segmentos
perdidos son medidos y visibles. Cuando el procesamiento tarda, se descartan
segmentos antiguos: nunca se acumulan 12 horas de imágenes en RAM.

DirectML requiere entrada ONNX estática y ejecución secuencial. Debe
comprobarse que el modelo no usa operadores no soportados. El resultado
`MOTION_ONLY` no puede utilizarse para atribuir puntuación o identidad.

## Pruebas
```powershell
.\.venv\Scripts\python.exe -m pytest
.\start-all.ps1
```

Se prueba el comportamiento con video **sintético** y sin pesos: no confundir
pruebas de integración con validación de exactitud BIOBUZZ real.
