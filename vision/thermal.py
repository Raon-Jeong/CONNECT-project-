"""열화상 교차 확인 (요구사항 FR-AI-003).

RGB 영상의 불꽃 박스와 열화상의 고온부가 '같은 자리'에 있는지 봅니다.
열화상(32×24칸)의 칸 좌표를 RGB 화면 좌표로 옮기는 변환 H_ir2rgb 는 정합 표식판으로 구합니다
(vision.homography.fit_homography 에 [열화상 칸 좌표] → [RGB 픽셀 좌표] 4쌍 이상을 넣음).
"""
import numpy as np

from .homography import apply_h


def default_h_ir2rgb(rgb_w: int, rgb_h: int, th_w: int = 32, th_h: int = 24) -> np.ndarray:
    """정합 전 임시 변환: 두 카메라가 같은 범위를 본다고 가정하고 크기만 맞춤."""
    return np.array([[rgb_w / th_w, 0, 0], [0, rgb_h / th_h, 0], [0, 0, 1]], dtype=np.float64)


def hot_mask(temps: np.ndarray, abs_c: float = 60.0, delta_c: float = 20.0) -> np.ndarray:
    """고온부 = 60도 이상 또는 배경(중앙값)보다 20도 이상 높은 칸."""
    t = np.asarray(temps, dtype=np.float32)
    bg = float(np.median(t))
    return (t >= abs_c) | (t >= bg + delta_c)


def check_overlap(box, temps, H_ir2rgb, abs_c: float = 60.0, delta_c: float = 20.0, margin: float = 0.25) -> dict:
    """box=(x1,y1,x2,y2) RGB 박스 안(여유 margin 배)에 고온부가 있는지.

    돌려주는 값: {"hot": 겹침 여부, "max_c": 박스 안 최고 온도, "n_hot": 박스 안 고온 칸 수}
    """
    t = np.asarray(temps, dtype=np.float32)
    h, w = t.shape
    ys, xs = np.mgrid[0:h, 0:w]
    centers = np.stack([xs.ravel() + 0.5, ys.ravel() + 0.5], axis=1)
    rgb = apply_h(H_ir2rgb, centers)
    x1, y1, x2, y2 = box
    mx, my = (x2 - x1) * margin + 8, (y2 - y1) * margin + 8
    inside = (rgb[:, 0] >= x1 - mx) & (rgb[:, 0] <= x2 + mx) & (rgb[:, 1] >= y1 - my) & (rgb[:, 1] <= y2 + my)
    if not inside.any():
        return {"hot": False, "max_c": float("nan"), "n_hot": 0}
    hot = hot_mask(t, abs_c, delta_c).ravel() & inside
    return {"hot": bool(hot.any()), "max_c": float(t.ravel()[inside].max()), "n_hot": int(hot.sum())}


def hottest_point(temps, H_ir2rgb) -> tuple[float, float, float]:
    """열화상에서 가장 뜨거운 칸의 RGB 화면 좌표와 온도 (연기만 있을 때·디버깅용)."""
    t = np.asarray(temps, dtype=np.float32)
    iy, ix = np.unravel_index(int(np.argmax(t)), t.shape)
    u, v = apply_h(H_ir2rgb, [(ix + 0.5, iy + 0.5)])[0]
    return float(u), float(v), float(t[iy, ix])
