"""검출기: 영상 1장 → Detection 목록.

모든 검출기는 detect(bgr) 하나만 약속합니다(계약). 그래서 판단부는 어떤 모델이 들어와도 바꿀 것이 없습니다.
  ColorDetector : 모델이 준비되기 전 임시용. 주황·노랑 밝은 덩어리를 불꽃으로 봄(오탐 많음)
  YoloDetector  : Ultralytics YOLO26 가중치(.pt) 또는 TensorRT 엔진(.engine)
"""
import time

import cv2
import numpy as np

from common.schemas import Detection


class ColorDetector:
    name = "color"

    def __init__(self, min_area: int = 18):
        self.min_area = min_area

    def detect(self, bgr: np.ndarray) -> list[Detection]:
        hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
        m = cv2.inRange(hsv, (4, 110, 170), (36, 255, 255))
        m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
        cs, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        out = []
        for c in cs:
            a = cv2.contourArea(c)
            if a < self.min_area:
                continue
            x, y, w, h = cv2.boundingRect(c)
            out.append(Detection("fire", float(min(0.95, 0.55 + a / 1500.0)), x, y, x + w, y + h))
        return sorted(out, key=lambda d: -d.conf)[:5]


class YoloDetector:
    """classes: 모델의 클래스 번호 → 우리 이름. 예) {0: "fire", 1: "smoke"}"""

    def __init__(self, weights: str, conf: float = 0.25, imgsz: int = 640, classes: dict | None = None):
        from ultralytics import YOLO  # 설치: pip install ultralytics

        self.model = YOLO(weights)
        self.conf, self.imgsz = conf, imgsz
        self.name = str(weights)
        names = self.model.names if isinstance(self.model.names, dict) else dict(enumerate(self.model.names))
        self.classes = classes or {int(k): str(v) for k, v in names.items()}

    def detect(self, bgr: np.ndarray) -> list[Detection]:
        r = self.model.predict(bgr, conf=self.conf, imgsz=self.imgsz, verbose=False)[0]
        out = []
        for b in r.boxes:
            x1, y1, x2, y2 = [float(v) for v in b.xyxy[0].tolist()]
            out.append(Detection(self.classes.get(int(b.cls[0]), "fire"), float(b.conf[0]), x1, y1, x2, y2))
        return out


def load_detector(weights: str | None = None, **kw):
    """weights 가 없거나 'color' 면 임시 색상 검출기, 있으면 YOLO."""
    if not weights or weights == "color":
        return ColorDetector()
    return YoloDetector(weights, **kw)


def measure_fps(det, bgr: np.ndarray, n: int = 30) -> float:
    det.detect(bgr)                       # 첫 1회는 준비 시간이 들어가 빼고 잼
    t = time.perf_counter()
    for _ in range(n):
        det.detect(bgr)
    return n / (time.perf_counter() - t)
