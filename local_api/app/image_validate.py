from __future__ import annotations
import io
from dataclasses import dataclass
from typing import Optional
from PIL import Image

@dataclass
class ImageValidation:
    ok: bool
    reason: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    format: Optional[str] = None
    faces_detected: Optional[int] = None

def validate_image_bytes(img_bytes: bytes, detect_face: bool = False) -> ImageValidation:
    try:
        im = Image.open(io.BytesIO(img_bytes))
        im.verify()
    except Exception as e:
        return ImageValidation(ok=False, reason=f"Arquivo de imagem inválido: {e}")

    im = Image.open(io.BytesIO(img_bytes))
    fmt = (im.format or "").upper()
    w, h = im.size

    if fmt not in {"JPEG", "JPG", "PNG"}:
        return ImageValidation(ok=False, reason="Formato inválido (use JPG/JPEG/PNG).", width=w, height=h, format=fmt)

    if w < 200 or h < 200:
        return ImageValidation(ok=False, reason="Imagem muito pequena (mínimo 200x200).", width=w, height=h, format=fmt)

    ar = w / max(h, 1)
    if ar < 0.4 or ar > 2.5:
        return ImageValidation(ok=False, reason="Aspect ratio estranho (recorte ruim).", width=w, height=h, format=fmt)

    faces = None
    if detect_face:
        try:
            import cv2
            import numpy as np
            arr = np.frombuffer(img_bytes, dtype=np.uint8)
            img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            if img is None:
                return ImageValidation(ok=False, reason="Não consegui decodificar a imagem (OpenCV).", width=w, height=h, format=fmt)
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
            det = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(80, 80))
            faces = int(len(det))
            if faces == 0:
                return ImageValidation(ok=False, reason="Nenhum rosto detectado (pré-validação).", width=w, height=h, format=fmt, faces_detected=faces)
            if faces > 1:
                return ImageValidation(ok=False, reason="Mais de um rosto detectado (pré-validação).", width=w, height=h, format=fmt, faces_detected=faces)
        except ImportError:
            faces = None

    return ImageValidation(ok=True, width=w, height=h, format=fmt, faces_detected=faces)
