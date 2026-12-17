"""화면 좌표(픽셀) → 바닥 좌표(m) 변환 (요구사항 FR-AI-006).

카메라가 고정이므로, 설치할 때 바닥의 기준점 4개 이상을 화면에서 찍어 변환 행렬 H 를 한 번 구해 둡니다.
(평면 투영 변환 = 호모그래피. Zhang 2000, Hartley & Zisserman 2004)
"""
import json
from pathlib import Path

import cv2
import numpy as np


def fit_homography(pixels, floor_pts) -> np.ndarray:
    """pixels: [(u, v), ...] 화면 좌표, floor_pts: [(X, Y), ...] 바닥 좌표(m). 4쌍 이상."""
    p = np.asarray(pixels, dtype=np.float64)
    f = np.asarray(floor_pts, dtype=np.float64)
    if len(p) < 4 or len(p) != len(f):
        raise ValueError("기준점은 4쌍 이상, 개수가 같아야 합니다.")
    H, _ = cv2.findHomography(p, f, 0)
    if H is None:
        raise ValueError("변환을 구하지 못했습니다. 기준점이 한 줄로 늘어서 있지 않은지 확인하세요.")
    return H


def apply_h(H: np.ndarray, pts) -> np.ndarray:
    p = np.asarray(pts, dtype=np.float64).reshape(-1, 1, 2)
    return cv2.perspectiveTransform(p, np.asarray(H, dtype=np.float64)).reshape(-1, 2)


def pixel_to_floor(H: np.ndarray, u: float, v: float) -> tuple[float, float]:
    x, y = apply_h(H, [(u, v)])[0]
    return float(x), float(y)


def floor_to_pixel(H: np.ndarray, X: float, Y: float) -> tuple[float, float]:
    u, v = apply_h(np.linalg.inv(H), [(X, Y)])[0]
    return float(u), float(v)


def reprojection_error(H: np.ndarray, pixels, floor_pts) -> float:
    """기준점을 변환해 실제 바닥 좌표와 얼마나 다른지(평균, m). 0.03 이하면 양호."""
    est = apply_h(H, pixels)
    return float(np.mean(np.linalg.norm(est - np.asarray(floor_pts, dtype=np.float64), axis=1)))


def save_h(path, H, note: str = "") -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"H": np.asarray(H).tolist(), "note": note}, f, indent=1)


def load_h(path) -> np.ndarray | None:
    p = Path(path)
    if not p.exists():
        return None
    with open(p, encoding="utf-8") as f:
        return np.asarray(json.load(f)["H"], dtype=np.float64)
