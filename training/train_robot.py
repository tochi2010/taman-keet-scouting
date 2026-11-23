"""Train an actual robot-only YOLO26n model on labeled FTC broadcast frames.

Usage:
  python -m training.train_robot --data training/data/ftc_robot/data.yaml

This cannot train until genuine, legally obtained annotated images exist. It
will not substitute a generic COCO model or infer labels from random motion.
"""
import argparse
import json
import shutil
from pathlib import Path
from backend.config import ROOT


def require_dataset(data_yaml: Path):
    if not data_yaml.is_file():
        raise SystemExit(
            "No hay dataset de robots BIOBUZZ etiquetado. "
            "Extrae fotogramas y anota cajas de robot antes de entrenar."
        )
    try:
        import yaml
    except ImportError as exc:
        raise SystemExit("Instala ultralytics y pyyaml: pip install -e '.[training]'") from exc
    config=yaml.safe_load(data_yaml.read_text(encoding="utf-8"))
    names=config.get("names")
    if isinstance(names,dict):
        ordered=[str(v).lower() for k,v in sorted(names.items(),key=lambda p:int(p[0]))]
    elif isinstance(names,list):
        ordered=[str(x).lower() for x in names]
    else:
        raise SystemExit("data.yaml debe declarar names")
    if "robot" not in ordered and "ftc_robot" not in ordered:
        raise SystemExit("data.yaml debe contener clase 'robot'; no usar etiquetas de personas")
    return ordered


def train(dataset: Path, epochs=35, imgsz=640, batch=8, device="cpu"):
    names=require_dataset(dataset)
    from ultralytics import YOLO
    model=YOLO("yolo26n.pt")
    model.train(data=str(dataset.resolve()),epochs=epochs,imgsz=imgsz,batch=batch,
                device=device,project=str(ROOT/"training"/"runs"),name="ftc_robot",
                exist_ok=True,patience=12,workers=2)
    best=Path(model.trainer.best)
    trained=YOLO(str(best))
    metrics=trained.val(data=str(dataset.resolve()),imgsz=imgsz,device=device)
    map50=float(metrics.box.map50)
    if not (0 <= map50 <= 1):
        raise SystemExit("Métricas inválidas: se suspende exportación")
    exported=Path(trained.export(format="onnx",imgsz=imgsz,dynamic=False,
                                 half=False,simplify=False,nms=False,opset=20))
    if not exported.is_file():
        raise SystemExit("Ultralytics no generó ONNX")
    # Verify actual model output has YOLO26 end-to-end shape expected by runtime.
    import onnxruntime as ort
    session=ort.InferenceSession(str(exported),providers=["CPUExecutionProvider"])
    output=session.get_outputs()
    shape=output[0].shape if len(output)==1 else None
    if not shape or shape[-1]!=6:
        raise SystemExit(f"Salida ONNX incompatible: {shape}; revisar export de YOLO26")
    output_file=ROOT/"models"/"ftc_robot.onnx"
    output_file.parent.mkdir(exist_ok=True)
    shutil.copy2(exported,output_file)
    (output_file.parent/"ftc_robot.names.json").write_text(
        json.dumps(names,ensure_ascii=False,indent=2),encoding="utf-8")
    results={"dataset":str(dataset),"epochs":epochs,"map50":round(map50,4),
             "model":str(output_file),"classes":names,
             "note":"La métrica de validación no sustituye una prueba en streaming real."}
    print(json.dumps(results,ensure_ascii=False,indent=2))
    return results


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--data",type=Path,default=ROOT/"training"/"data"/"ftc_robot"/"data.yaml")
    parser.add_argument("--epochs",type=int,default=35)
    parser.add_argument("--imgsz",type=int,default=640)
    parser.add_argument("--batch",type=int,default=8)
    parser.add_argument("--device",default="cpu")
    args=parser.parse_args()
    train(args.data,args.epochs,args.imgsz,args.batch,args.device)
