"""보정 회귀 (요구사항 FR-CT-009): 노즐마다 9위치 × 3회 시험 분사 기록으로
바닥 (X, Y) → (팬, 틸트) 2차 다항식을 맞춥니다.

기록 파일(csv) 한 줄 = 시험 분사 1회:  pan, tilt, q, land_x, land_y
  "팬·틸트 각도로 쐈더니 바닥 (land_x, land_y) 에 떨어졌다"
"""
import csv
from pathlib import Path

import numpy as np


def _features(X, Y) -> np.ndarray:
    X = np.asarray(X, dtype=np.float64)
    Y = np.asarray(Y, dtype=np.float64)
    return np.stack([np.ones_like(X), X, Y, X * X, X * Y, Y * Y], axis=-1)


class CalibModel:
    def __init__(self, coef: np.ndarray, rmse_deg: float = 0.0, n: int = 0):
        self.coef = np.asarray(coef, dtype=np.float64)   # (6, 2)
        self.rmse_deg = rmse_deg
        self.n = n

    def predict(self, X: float, Y: float) -> tuple[float, float]:
        p = _features([X], [Y]) @ self.coef
        return float(p[0, 0]), float(p[0, 1])


def fit_calib(rows: list[dict]) -> CalibModel:
    """rows: [{"pan":..,"tilt":..,"land_x":..,"land_y":..}, ...] 6줄 이상(권장 27줄)."""
    if len(rows) < 6:
        raise ValueError("보정 기록이 6줄 이상 필요합니다(권장: 9위치 × 3회 = 27줄).")
    A = _features([r["land_x"] for r in rows], [r["land_y"] for r in rows])
    B = np.array([[r["pan"], r["tilt"]] for r in rows], dtype=np.float64)
    coef, *_ = np.linalg.lstsq(A, B, rcond=None)
    rmse = float(np.sqrt(np.mean((A @ coef - B) ** 2)))
    return CalibModel(coef, rmse, len(rows))


def load_rows(path) -> list[dict]:
    p = Path(path)
    if not p.exists():
        return []
    with open(p, newline="", encoding="utf-8") as f:
        return [{k: float(v) for k, v in r.items() if k in ("pan", "tilt", "q", "land_x", "land_y")}
                for r in csv.DictReader(f)]


def append_row(path, pan, tilt, q, land_x, land_y) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    new = not p.exists()
    with open(p, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["pan", "tilt", "q", "land_x", "land_y"])
        w.writerow([round(pan, 2), round(tilt, 2), round(q, 3), round(land_x, 3), round(land_y, 3)])


def load_calib(path) -> CalibModel | None:
    rows = load_rows(path)
    return fit_calib(rows) if len(rows) >= 6 else None
