"""바닥 좌표 → 노즐 팬·틸트 각도와 유량 (요구사항 FR-AI-006, FR-CT-003/005).

각도 약속
  팬(pan)  : 위에서 봤을 때 좌우 회전. 0도 = 설정의 pan_zero_deg 방향(방 가운데 쪽). 반시계가 +
  틸트(tilt): 0도 = 똑바로 아래. 값이 클수록 멀리(옆으로) 향함. 한계 55도

물줄기는 직선이 아니라 중력 때문에 휘어 떨어집니다. 그래서
  ① 거리에 맞는 유량(=분사 속도)을 정하고  ② 그 속도에서 물이 목표에 떨어지는 틸트 각을 계산합니다.
"""
import math

G = 9.80665


def orifice_area(d_mm: float) -> float:
    return math.pi * (d_mm / 1000.0) ** 2 / 4.0


def flow_to_speed(q_lpm: float, d_mm: float) -> float:
    """유량(L/min) → 분사 속도(m/s). v = Q ÷ A"""
    return (q_lpm / 60000.0) / orifice_area(d_mm)


def speed_to_flow(v: float, d_mm: float) -> float:
    return v * orifice_area(d_mm) * 60000.0


def straight_range(v: float, e: float = 0.15) -> float:
    """직사 거리 L = v × √(2e ÷ g): 물줄기가 직선에서 e(m) 이하로만 처지는 거리."""
    return v * math.sqrt(2.0 * e / G)


def required_flow(L: float, d_mm: float, e: float = 0.15, q_min: float = 0.4, q_max: float = 1.1) -> float:
    """직선 거리 L(m)의 목표를 직사하는 데 필요한 유량. 허용 범위로 자릅니다."""
    v = L / math.sqrt(2.0 * e / G)
    return max(q_min, min(q_max, speed_to_flow(v, d_mm)))


def ballistic_reach(tilt_deg: float, h: float, v: float) -> float:
    """틸트 각으로 쏜 물이 바닥에 떨어지는 수평 거리(m)."""
    th = math.radians(tilt_deg)
    vx = v * math.sin(th)
    vz = v * math.cos(th)                      # 아래 방향 속도
    t = (-vz + math.sqrt(vz * vz + 2.0 * G * h)) / G
    return vx * t


def solve_tilt(d: float, h: float, v: float, lo: float = 0.0, hi: float = 89.0) -> float:
    """수평 거리 d(m)에 물이 떨어지는 틸트 각(도). 이분법으로 풉니다."""
    if d <= 0:
        return 0.0
    if ballistic_reach(hi, h, v) < d:
        return hi
    for _ in range(40):
        mid = (lo + hi) / 2.0
        if ballistic_reach(mid, h, v) < d:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def wrap_deg(a: float) -> float:
    return (a + 180.0) % 360.0 - 180.0


class NozzleModel:
    """노즐 유닛 1개의 조준 계산. 보정 회귀(calib)가 있으면 그것을, 없으면 기하 계산을 씁니다."""

    def __init__(self, name: str, ncfg: dict, h: float, d_mm: float, flow_cfg: dict, calib=None):
        self.name = name
        self.id = int(ncfg["id"])
        self.x = float(ncfg["x"])
        self.y = float(ncfg["y"])
        self.zero = float(ncfg["pan_zero_deg"])
        self.lim = (float(ncfg["pan_min"]), float(ncfg["pan_max"]), float(ncfg["tilt_min"]), float(ncfg["tilt_max"]))
        self.h = float(h)
        self.d_mm = float(d_mm)
        self.flow = flow_cfg
        self.calib = calib          # vision.calib.CalibModel 또는 None

    def aim(self, X: float, Y: float) -> dict:
        """바닥 (X, Y) 를 맞히기 위한 팬·틸트·유량."""
        dx, dy = X - self.x, Y - self.y
        d = math.hypot(dx, dy)
        L = math.hypot(d, self.h)
        q = required_flow(L, self.d_mm, self.flow["allow_drop_m"], self.flow["q_min"], self.flow["q_max"])
        v = flow_to_speed(q, self.d_mm)
        pan = wrap_deg(math.degrees(math.atan2(dy, dx)) - self.zero) if d > 1e-6 else 0.0
        tilt = solve_tilt(d, self.h, v)
        if self.calib is not None:
            pan, tilt = self.calib.predict(X, Y)
        pmin, pmax, tmin, tmax = self.lim
        reachable = (pmin <= pan <= pmax) and (tmin <= tilt <= tmax)
        margin = min(pan - pmin, pmax - pan, tilt - tmin, tmax - tilt)
        return {"nozzle": self.name, "id": self.id, "pan": pan, "tilt": tilt, "q": q, "dist": d, "L": L,
                "reachable": reachable, "margin": margin}

    def landing(self, pan: float, tilt: float, q: float) -> tuple[float, float]:
        """(기하 모델로) 이 각도·유량이면 물이 떨어질 바닥 좌표."""
        v = flow_to_speed(q, self.d_mm)
        d = ballistic_reach(tilt, self.h, v)
        a = math.radians(pan + self.zero)
        return self.x + d * math.cos(a), self.y + d * math.sin(a)


def reaim_point(aim_xy, target_xy, landing_xy, gain: float = 0.6):
    """착수점 재조준 (FR-CT-005).
    지금 겨눈 점(aim)에 '목표 − 착수점' 오차의 gain 배를 더해 새 조준점을 만듭니다.
    각도로 보면 Δθ = K·J⁻¹·e 와 같은 비례 보정입니다(위치 기반 시각 서보)."""
    ex = target_xy[0] - landing_xy[0]
    ey = target_xy[1] - landing_xy[1]
    return (aim_xy[0] + gain * ex, aim_xy[1] + gain * ey), math.hypot(ex, ey)
