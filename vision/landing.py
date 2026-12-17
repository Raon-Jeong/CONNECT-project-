"""착수점(물이 바닥에 닿은 곳) 찾기 (요구사항 FR-AI-007).

두 가지 방법을 같은 모양으로 제공합니다.
  DiffLandingDetector : 분사 직전 영상과 지금 영상의 '차이'에서 새로 생긴 밝은 얼룩을 찾음(학습 불필요, 기본)
  from_detections     : 착수점 검출 모델(YOLO, 클래스 landing)의 결과를 그대로 씀(모델이 준비되면 교체)
근거: Zhu 외(2019) 분사 궤적 영상 계측, McNeil·Lattimer(2017) 영상 피드백 자율 소화
"""
import cv2
import numpy as np


class DiffLandingDetector:
    def __init__(self, thresh: int = 28, min_area: int = 12, max_blobs: int = 2):
        self.thresh = thresh
        self.min_area = min_area
        self.max_blobs = max_blobs
        self.ref = None

    def set_reference(self, frame_bgr: np.ndarray) -> None:
        """분사 직전에 한 번 부릅니다."""
        self.ref = cv2.GaussianBlur(cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY), (5, 5), 0)

    def detect(self, frame_bgr: np.ndarray, exclude_boxes=()) -> list[tuple[float, float]]:
        """새로 생긴 얼룩의 화면 좌표 [(u, v), ...] (큰 것부터, 최대 max_blobs 개).
        exclude_boxes: 불꽃 박스처럼 무시할 영역 [(x1,y1,x2,y2), ...]"""
        if self.ref is None:
            return []
        gray = cv2.GaussianBlur(cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY), (5, 5), 0)
        diff = cv2.subtract(gray, self.ref)                # 더 밝아진 곳만 (물보라·젖은 반사)
        _, m = cv2.threshold(diff, self.thresh, 255, cv2.THRESH_BINARY)
        for (x1, y1, x2, y2) in exclude_boxes:
            m[max(0, int(y1) - 6):int(y2) + 6, max(0, int(x1) - 6):int(x2) + 6] = 0
        m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        n, _, stats, cents = cv2.connectedComponentsWithStats(m, connectivity=8)
        blobs = [(stats[i, cv2.CC_STAT_AREA], cents[i]) for i in range(1, n) if stats[i, cv2.CC_STAT_AREA] >= self.min_area]
        blobs.sort(key=lambda b: -b[0])
        return [(float(c[0]), float(c[1])) for _, c in blobs[:self.max_blobs]]


def from_detections(dets, conf_min: float = 0.3, max_n: int = 2) -> list[tuple[float, float]]:
    """검출 모델 결과에서 landing 클래스의 중심 좌표만 뽑습니다."""
    ds = sorted([d for d in dets if d.cls == "landing" and d.conf >= conf_min], key=lambda d: -d.conf)
    return [d.center for d in ds[:max_n]]


def assign_to_nozzles(landings_xy: list, predicted: dict) -> dict:
    """찾은 착수점(바닥 좌표)들을 노즐에 짝지음: 각 노즐이 '떨어질 것으로 예상한 점'에 가장 가까운 것.
    predicted = {"N1": (x, y), "N2": (x, y)} → {"N1": (x, y) 또는 None, ...}"""
    out = {k: None for k in predicted}
    if not landings_xy:
        return out
    for name, p in predicted.items():
        best = min(landings_xy, key=lambda q: (q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2)
        out[name] = best
    return out
