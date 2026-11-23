"""Export spaced images from your own recordings for manual BIOBUZZ annotation."""
import argparse
from pathlib import Path
import cv2

def extract(path: Path, output: Path, spacing=1.0, max_images=700):
    if spacing<0.5 or max_images<1 or max_images>3000:
        raise ValueError("Intervalo o cantidad inválidos")
    capture=cv2.VideoCapture(str(path))
    if not capture.isOpened():
        raise ValueError("No se pudo abrir el video")
    fps=capture.get(cv2.CAP_PROP_FPS)
    if not fps or fps<=0:
        capture.release()
        raise ValueError("Video con FPS desconocidos")
    output.mkdir(parents=True,exist_ok=True)
    count=0
    frame_index=0
    stride=max(1,round(spacing*fps))
    try:
        while count<max_images:
            ok,frame=capture.read()
            if not ok:
                break
            if frame_index%stride==0:
                file=output/f"{path.stem}_{count:05d}.jpg"
                if cv2.imwrite(str(file),frame,[int(cv2.IMWRITE_JPEG_QUALITY),92]):
                    count+=1
            frame_index+=1
    finally:
        capture.release()
    return count

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("video",type=Path)
    p.add_argument("--output",type=Path,default=Path("training/data/to_label"))
    p.add_argument("--spacing",type=float,default=1.0)
    p.add_argument("--max-images",type=int,default=700)
    args=p.parse_args()
    print(f"Fotogramas exportados: {extract(args.video,args.output,args.spacing,args.max_images)}")
