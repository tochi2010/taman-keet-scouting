"""Time-labeled stills from the original clip for Work's image input."""
from pathlib import Path

import cv2
import numpy as np

JPG_BUDGET = 2 * 1024 * 1024


def work_images(path: Path, duration: float) -> list[tuple[str, bytes]]:
    video = cv2.VideoCapture(str(path))
    try:
        fps = video.get(cv2.CAP_PROP_FPS)
        count = int(video.get(cv2.CAP_PROP_FRAME_COUNT))
        if not video.isOpened() or not fps > 0 or count < 1:
            return []
        # The recorder includes roughly one second of lead-in before the horn.
        # Sample across the match, then more closely near the final scoreboard.
        timeline = min(158, duration)
        plans = (
            ("inicio", (0, 3, 10, 20, 29, 36)),
            ("partido", (timeline * n / 8 for n in range(2, 9))),
            ("marcador", (duration - offset for offset in (36, 20, 12, 6, 3, 0.25))),
        )
        sheets = []
        for label, offsets in plans:
            indices = sorted({min(count - 1, max(0, int(at * fps))) for at in offsets if at <= duration})
            frames = []
            for index in indices:
                video.set(cv2.CAP_PROP_POS_FRAMES, index)
                ok, frame = video.read()
                if not ok:
                    continue
                if frame.shape[1] > 854:
                    scale = 854 / frame.shape[1]
                    frame = cv2.resize(frame, (854, round(frame.shape[0] * scale)),
                                       interpolation=cv2.INTER_AREA)
                banner = np.full((30, frame.shape[1], 3), 20, dtype=np.uint8)
                cv2.putText(banner, f"{index / fps:.2f} s desde el inicio del MP4", (8, 21),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.60, (255, 255, 255), 1, cv2.LINE_AA)
                frames.append(np.vstack([banner, frame]))
            if not frames:
                continue
            if len(frames) % 2:
                frames.append(np.zeros_like(frames[-1]))
            rows = [np.hstack(frames[i:i + 2]) for i in range(0, len(frames), 2)]
            sheets.append((f"fotogramas-{label}.jpg", np.vstack(rows)))
        for quality in (90, 82, 72):
            attachments = []
            for filename, sheet in sheets:
                ok, image = cv2.imencode(".jpg", sheet, [cv2.IMWRITE_JPEG_QUALITY, quality])
                if ok:
                    attachments.append((filename, image.tobytes()))
            if sum(len(data) for _, data in attachments) <= JPG_BUDGET:
                return attachments
        return []
    finally:
        video.release()
