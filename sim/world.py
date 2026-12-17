"""가상 세계: 시험 프레임 안의 불, 노즐, 물줄기, 수조.

실물과 일부러 '조금 다르게' 만듭니다. 노즐마다 숨은 각도 오차(bias)와 착수점 흔들림(noise)이 있어,
계산대로만 쏘면 빗나가고 착수점을 보고 고쳐야 맞습니다(재조준이 왜 필요한지 확인하는 용도).
"""
import math
import random

from vision.aiming import ballistic_reach, flow_to_speed

AMBIENT_C = 22.0


class SimFire:
    """kind: real(실제 불) | photo(사진 속 불) | video(영상 속 불) | heater(불꽃 없는 열원)"""

    def __init__(self, x, y, kind="real", size=0.14, need_hit_sec=1.2, temp_c=320.0):
        self.x, self.y, self.kind, self.size = float(x), float(y), kind, float(size)
        self.need = need_hit_sec
        self.hit = 0.0
        self.burning = kind == "real"
        self.visible = kind in ("real", "photo", "video")
        self.temp = temp_c if kind == "real" else (90.0 if kind == "heater" else AMBIENT_C)
        self.reignite_at = None        # 다시 불붙는 시각(재확인 시험용)

    @property
    def strength(self) -> float:
        """불꽃 크기 비율 0~1 (물을 맞을수록 작아짐)."""
        if self.kind != "real":
            return 1.0
        return max(0.0, 1.0 - self.hit / self.need) if self.burning else 0.0


class SimNozzle:
    def __init__(self, name, ncfg, bias_pan, bias_tilt):
        self.name = name
        self.id = int(ncfg["id"])
        self.x, self.y = float(ncfg["x"]), float(ncfg["y"])
        self.zero = float(ncfg["pan_zero_deg"])
        self.pan = 0.0          # 서보가 '가리킨다고 생각하는' 각도
        self.tilt = 0.0
        self.bias_pan = bias_pan    # 조립 오차(숨은 값)
        self.bias_tilt = bias_tilt
        self.q_jet = 0.0        # 실제 직분사 유량 L/min
        self.q_spr = 0.0
        self.landing = None     # 지금 물이 떨어지는 바닥 좌표 또는 None


class World:
    def __init__(self, cfg: dict, seed: int = 0, bias_deg: float = 2.5, noise_m: float = 0.015):
        self.cfg = cfg
        self.rng = random.Random(seed)
        self.t = 0.0
        self.h = float(cfg["site"]["nozzle_height"])
        self.d_mm = float(cfg["site"]["orifice_mm"])
        self.noise_m = noise_m
        self.fires: list[SimFire] = []
        self.nozzles: dict[str, SimNozzle] = {}
        for name, n in cfg["nozzles"].items():
            self.nozzles[name] = SimNozzle(name, n, self.rng.uniform(-bias_deg, bias_deg),
                                           self.rng.uniform(-bias_deg, bias_deg))
        self.by_id = {n.id: n for n in self.nozzles.values()}
        self.valves = {"vs1": False, "vj1": False, "vs2": False, "vj2": False}
        self.pump_a = False
        self.pump_b = 0.0
        self.level_l = 20.0
        self.used_a = 0.0       # 계통별 누적 사용량 L
        self.used_b = 0.0
        self.ac = True          # 상용 전원
        self.k1 = True          # 접촉기(구동 전원)
        self.pump_max_lpm = 2.6

    def add_fire(self, x, y, kind="real", **kw) -> SimFire:
        f = SimFire(x, y, kind, **kw)
        self.fires.append(f)
        return f

    def step(self, dt: float) -> None:
        self.t += dt
        if not self.k1:                                   # 구동 전원이 끊기면 밸브는 스프링으로 닫힘
            for k in self.valves:
                self.valves[k] = False
            self.pump_a, self.pump_b = False, 0.0
        jets = [n for n in self.nozzles.values() if self.valves.get("vj" + str(n.id))]
        sprs = [n for n in self.nozzles.values() if self.valves.get("vs" + str(n.id))]
        has_water = self.level_l > 0.05
        q_total = self.pump_max_lpm * max(0.0, min(1.0, (self.pump_b - 0.25) / 0.75)) if (jets and has_water) else 0.0
        for n in self.nozzles.values():
            n.q_jet = min(1.3, q_total / len(jets)) if n in jets else 0.0
            n.q_spr = float(self.cfg["flow"]["sprinkler_lpm"]) if (n in sprs and self.pump_a and has_water) else 0.0
            n.landing = None
            if n.q_jet > 0.15:
                v = flow_to_speed(n.q_jet, self.d_mm)
                d = ballistic_reach(max(0.0, n.tilt + n.bias_tilt), self.h, v)
                a = math.radians(n.pan + n.bias_pan + n.zero)
                n.landing = (n.x + d * math.cos(a) + self.rng.gauss(0, self.noise_m),
                             n.y + d * math.sin(a) + self.rng.gauss(0, self.noise_m))
            used_b = n.q_jet / 60.0 * dt
            used_a = n.q_spr / 60.0 * dt
            self.used_b += used_b
            self.used_a += used_a
            self.level_l = max(0.0, self.level_l - used_a - used_b)
        for f in self.fires:
            if f.kind != "real":
                continue
            if f.burning:
                for n in self.nozzles.values():
                    if n.landing and math.hypot(n.landing[0] - f.x, n.landing[1] - f.y) <= 0.15:
                        f.hit += dt
                if f.hit >= f.need:
                    f.burning = False
                f.temp = 320.0
            else:
                f.temp = AMBIENT_C + (f.temp - AMBIENT_C) * math.exp(-dt / 1.2)
                if f.reignite_at is not None and self.t >= f.reignite_at:
                    f.burning, f.hit, f.reignite_at = True, 0.0, None
