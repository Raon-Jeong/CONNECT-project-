"""실제 화염 판별 (요구사항 FR-AI-005) — 사진·영상 속 불을 화점 후보에서 뺍니다.

근거: 실제 불꽃은 계속 모양이 바뀌고(Töreyin 외 2006), 같은 모양이 똑같이 되풀이되지 않습니다.
  ① 사진 속 불   : 프레임 사이 변화가 거의 없음            → "PHOTO"
  ② 영상 속 불   : 예전 장면이 똑같이 다시 나옴(반복 재생)  → "VIDEO"
  ③ 화면·인쇄물 : 열화상에 고온부가 없음                    → "NO_HEAT"
  셋 다 아니면 "REAL", 아직 자료가 모자라면 "UNKNOWN"
"""
from collections import deque

import cv2
import numpy as np


def roi_signature(frame_bgr: np.ndarray, box, size: int = 24) -> np.ndarray:
    """박스 안 영상을 작은 흑백(size×size)으로 줄인 '지문'."""
    h, w = frame_bgr.shape[:2]
    x1, y1, x2, y2 = [int(round(v)) for v in box]
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w, max(x1 + 2, x2)), min(h, max(y1 + 2, y2))
    roi = cv2.cvtColor(frame_bgr[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY)
    return cv2.resize(roi, (size, size), interpolation=cv2.INTER_AREA).astype(np.float32)


class FlameVerifier:
    def __init__(self, static_p90: float = 6.0, repeat_diff: float = 2.5, min_lag: int = 6,
                 history: int = 90, min_samples: int = 5, min_samples_no_thermal: int = 30, use_thermal: bool = True):
        self.static_p90 = static_p90      # 연속 프레임 차이의 90% 값이 이보다 작으면 '안 움직임'
        self.repeat_diff = repeat_diff    # 예전 지문과 평균 차이가 이보다 작으면 '같은 장면 반복'
        self.min_lag = min_lag            # 이만큼 떨어진 프레임부터 반복 여부를 봄
        self.min_samples = min_samples
        self.min_samples_no_thermal = min_samples_no_thermal   # 열화상이 없으면 반복 여부를 보려고 더 오래 지켜봄
        self.use_thermal = use_thermal
        self.sigs: deque = deque(maxlen=history)
        self.motion: deque = deque(maxlen=history)
        self.heat: deque = deque(maxlen=history)
        self.last = {"motion_p90": 0.0, "repeat_min": 99.0, "heat_ratio": 0.0}

    def reset(self) -> None:
        self.sigs.clear()
        self.motion.clear()
        self.heat.clear()

    def update(self, sig: np.ndarray, has_heat: bool) -> str:
        if self.sigs:
            self.motion.append(float(np.percentile(np.abs(sig - self.sigs[-1]), 90)))
        repeat_min = 99.0
        if len(self.sigs) > self.min_lag:
            old = list(self.sigs)[:-self.min_lag]
            repeat_min = min(float(np.mean(np.abs(sig - o))) for o in old)
        self.sigs.append(sig)
        self.heat.append(bool(has_heat))
        n = len(self.sigs)
        heat_ratio = sum(self.heat) / n
        motion = float(np.median(self.motion)) if self.motion else 0.0
        self.last = {"motion_p90": round(motion, 2), "repeat_min": round(repeat_min, 2),
                     "heat_ratio": round(heat_ratio, 2)}
        if n < self.min_samples:
            return "UNKNOWN"
        if self.use_thermal and heat_ratio < 0.5:
            return "NO_HEAT"
        if motion < self.static_p90:
            return "PHOTO"
        if n > self.min_lag + 3 and repeat_min < self.repeat_diff:
            return "VIDEO"
        if not self.use_thermal and n < self.min_samples_no_thermal:
            return "UNKNOWN"
        return "REAL"
