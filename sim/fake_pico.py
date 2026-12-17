"""가상 Pico 2: 실제 펌웨어의 두뇌(drive_core.py)를 PC 에서 그대로 돌리고,
핀 대신 가상 세계(World)를 움직입니다. 그래서 '구동 제한'은 실물과 같은 코드로 시험됩니다.
"""
import json
import sys
from pathlib import Path

_FW = str(Path(__file__).resolve().parents[1] / "firmware" / "pico2_drive")
if _FW not in sys.path:
    sys.path.insert(0, _FW)

import drive_config  # noqa: E402
from drive_core import DriveCore  # noqa: E402


class FakeHAL:
    def __init__(self, world):
        self.w = world
        self.c = drive_config
        self._sid = 0
        self.wdt_times = []
        self.ch = {}
        for i, n in drive_config.NOZZLES.items():
            self.ch[n["pan_ch"]] = (i, "pan", n["pan_zero_us"], n["pan_us_per_deg"], n["pan_dir"])
            self.ch[n["tilt_ch"]] = (i, "tilt", n["tilt_zero_us"], n["tilt_us_per_deg"], n["tilt_dir"])

    def hw_info(self):
        return {"i2c": ["0x40", "0x48"], "pca9685": True, "ads1115": True}

    def now(self):
        return int(round(self.w.t * 1000))

    def diff(self, a, b):
        return a - b

    def new_session(self):
        self._sid += 1
        return 1000 + self._sid

    def set_servo_us(self, ch, us):
        i, axis, zero, k, d = self.ch[ch]
        setattr(self.w.by_id[i], axis, (us - zero) / k / d)

    def servo_release(self, ch):
        pass

    def set_valve(self, name, on):
        self.w.valves[name] = bool(on) and self.w.k1

    def set_pump_a(self, on):
        self.w.pump_a = bool(on) and self.w.k1

    def set_pump_b(self, duty):
        self.w.pump_b = duty if self.w.k1 else 0.0

    def wdt_pulse(self):
        self.wdt_times.append(self.now())

    def flow_counts(self):
        return int(self.w.used_a * self.c.FLOW_K_A), int(self.w.used_b * self.c.FLOW_K_B)

    def pressures(self):
        return (0.25 if self.w.pump_a else 0.0, 0.1 + 0.3 * self.w.pump_b if self.w.pump_b > 0 else 0.0)

    def voltages(self):
        return (13.3 if self.w.ac else 12.9, 12.1 if self.w.k1 else 0.0)

    def level_ok(self):
        return self.w.level_l > 1.0

    def level_high(self):
        return self.w.level_l > 19.0

    def k1_on(self):
        return self.w.k1

    def ac_on(self):
        return self.w.ac


class SimPicoLink:
    """backend.rpi.pico_link.PicoLink 와 같은 사용법을 가진 가상 통신선."""

    is_sim = True

    def __init__(self, world):
        self.hal = FakeHAL(world)
        self.core = DriveCore(self.hal, drive_config)
        self.tel: dict = {}
        self._replies: list = []
        self.sid = 0
        self.seq = 0
        self.hello_info: dict = {}
        self.log: list = []          # (보낸 것, 받은 응답) 기록 — 시험에서 확인용

    def start(self) -> dict:
        r = self.core.handle_line('{"t":"hello"}')[0]
        self.sid, self.seq, self.hello_info = r["sid"], 0, r
        return r

    def submit(self, msg: dict) -> list:
        """세션·순번·시각을 붙여 보냅니다. 응답 목록을 돌려줍니다."""
        m = dict(msg)
        m["sid"] = self.sid
        self.seq += 1
        m["seq"] = self.seq
        if m["t"] == "cmd" and "pt" not in m:
            m["pt"] = self.tel.get("ms", self.hal.now())
        return self.send_raw(m)

    def send_raw(self, m: dict) -> list:
        """손대지 않고 그대로 보냅니다(잘못된 명령을 일부러 넣는 시험용)."""
        r = self.core.handle_line(json.dumps(m))
        self._replies.extend(r)
        self.log.append((m, r))
        return r

    def tick(self) -> None:
        for m in self.core.tick():
            if m["t"] == "tel":
                self.tel = m

    def poll_replies(self) -> list:
        r, self._replies = self._replies, []
        return r

    def close(self) -> None:
        pass
