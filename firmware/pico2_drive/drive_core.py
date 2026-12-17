# 구동 제한부의 두뇌. 하드웨어를 직접 만지지 않고 hal(하드웨어 창구)에게 시킵니다.
# 그래서 같은 파일이 Pico 2(MicroPython)와 PC 가상 시험(sim/fake_pico.py) 양쪽에서 그대로 돕니다.
#
# 하는 일
#  1) 판단부 명령을 검사해 수락(ack)하거나 거부(nak + 사유)
#  2) 수락한 명령대로 서보·밸브·펌프를 움직이되, 시간이 지나면 스스로 끔
#  3) 센서를 읽어 0.1초마다 보고(tel)
#  4) 이상이면 출력을 모두 끄고, 심하면 watchdog 펄스를 멈춰 하드웨어 차단을 일으킴
import json


def _num(x):
    return isinstance(x, (int, float)) and x == x and -1e6 < x < 1e6


class DriveCore:
    def __init__(self, hal, cfg):
        self.h = hal
        self.c = cfg
        self.sid = 0            # 세션 번호 (hello 때 새로 정함)
        self.seq = -1           # 마지막으로 받은 순번
        self.fault = ""         # 소프트 고장: hello 또는 clear 로 풀림
        self.hard = ""          # 하드 고장: watchdog 펄스 정지 → K1 차단. 전원을 껐다 켜야 풀림
        self.warn = ""
        self.dry = False
        self.service = False
        self.tel_on = False
        now = hal.now()
        self.t_frame = now      # 판단부 신호를 마지막으로 받은 시각
        self.t_tel = now
        self.t_wdt = now
        self.t_tick = now
        self.t_flow = now
        self.t_last_spray = now - cfg.RESET_EVENT_IDLE_MS
        self.nz = {}
        for i in cfg.NOZZLES:
            n = cfg.NOZZLES[i]
            self.nz[i] = {"pan": 0.0, "tilt": n["tilt_home"], "tp": 0.0, "tt": n["tilt_home"],
                          "jet_until": None, "spr_until": None, "q": 0.0, "active": False}
        self.out = {}           # 출력 이름 → {"want":bool, "t_on":ms, "t_off":ms}
        for name in cfg.PIN_VALVES:
            self.out[name] = {"want": False, "t_on": now, "t_off": now - 10000}
        self.raw_until = {}     # 점검 모드에서 켠 출력 → 꺼질 시각
        self.cnt = [0, 0]
        self.q = [0.0, 0.0]     # 유량 A, B (L/min)
        self.vol = 0.0          # 사건 누적 분사량 (L)
        self.duty_adj = 0.0
        self.duty_b = 0.0
        self.pump_a = 0

    # ------------------------------------------------------------------ 명령 처리
    def handle_line(self, line):
        """한 줄(JSON)을 받아 응답 목록을 돌려줍니다."""
        try:
            m = json.loads(line)
            t = m["t"]
        except Exception:
            return [{"t": "nak", "seq": -1, "why": "FORMAT"}]
        now = self.h.now()
        if t == "hello":
            return [self._hello(now)]
        seq = m.get("seq", -1)
        if m.get("sid") != self.sid or self.sid == 0:
            return [{"t": "nak", "seq": seq, "why": "SESSION"}]
        if not isinstance(seq, int) or seq <= self.seq:
            return [{"t": "nak", "seq": seq, "why": "SEQ"}]
        self.seq = seq
        self.t_frame = now
        if t == "ping":
            return []
        if t == "stop":
            self._spray_off_all(now)
            return [{"t": "ack", "seq": seq}]
        if t == "clear":
            self.fault = ""
            return [{"t": "ack", "seq": seq}]
        if self.hard or self.fault:
            return [{"t": "nak", "seq": seq, "why": "FAULT"}]
        if t == "cmd":
            why = self.check_cmd(m, now)
            if why:
                return [{"t": "nak", "seq": seq, "why": why}]
            self._apply_cmd(m, now)
            return [{"t": "ack", "seq": seq}]
        if t == "home":
            self._spray_off_all(now)
            for i in self.nz:
                self.nz[i]["tp"] = 0.0
                self.nz[i]["tt"] = self.c.NOZZLES[i]["tilt_home"]
                self.nz[i]["active"] = True
            return [{"t": "ack", "seq": seq}]
        if t == "reset_event":
            if self._any_spray(now) or self.h.diff(now, self.t_last_spray) < self.c.RESET_EVENT_IDLE_MS:
                return [{"t": "nak", "seq": seq, "why": "BUSY"}]
            self.vol = 0.0
            return [{"t": "ack", "seq": seq}]
        if t == "dry":
            self.dry = bool(m.get("on"))
            if self.dry:
                self._spray_off_all(now)
            return [{"t": "ack", "seq": seq}]
        if t == "service":
            self.service = bool(m.get("on"))
            self._spray_off_all(now)
            self.raw_until = {}
            return [{"t": "ack", "seq": seq}]
        if t == "trip":
            # 점검용: 일부러 하드 고장을 내서 watchdog 펄스를 멈춥니다(외부 watchdog 이 K1 을 끊는지 확인).
            if not self.service:
                return [{"t": "nak", "seq": seq, "why": "MODE"}]
            self.hard = "TEST_TRIP"
            return [{"t": "ack", "seq": seq}]
        if t == "raw":
            if not self.service:
                return [{"t": "nak", "seq": seq, "why": "MODE"}]
            name = m.get("out")
            ms = m.get("ms", 0)
            if name not in self.out and name not in ("pa", "pb"):
                return [{"t": "nak", "seq": seq, "why": "FORMAT"}]
            if not _num(ms) or ms < 0 or ms > self.c.SERVICE_MAX_MS:
                return [{"t": "nak", "seq": seq, "why": "DURATION"}]
            if name in ("pa", "pb") and m.get("on") and not self.h.level_ok():
                return [{"t": "nak", "seq": seq, "why": "LOW_LEVEL"}]
            if m.get("on"):
                self.raw_until[name] = [now + int(ms), float(m.get("duty", 1.0))]
            else:
                self.raw_until.pop(name, None)
            return [{"t": "ack", "seq": seq}]
        return [{"t": "nak", "seq": seq, "why": "FORMAT"}]

    def _hello(self, now):
        self.sid = self.h.new_session()
        self.seq = -1
        self.fault = ""
        self.t_frame = now
        self.tel_on = True
        self.dry = False
        self.service = False
        c = self.c
        r = {"t": "hello", "sid": self.sid, "fw": c.FW_VERSION,
             "limits": {"cmd_ttl_ms": c.CMD_TTL_MS, "spray_max_ms": c.SPRAY_MAX_MS,
                        "event_volume_l": c.EVENT_VOLUME_L, "link_lost_ms": c.LINK_LOST_MS,
                        "q_min": c.Q_MIN, "q_max": c.Q_MAX},
             "nozzles": len(c.NOZZLES), "hard": self.hard}
        if hasattr(self.h, "hw_info"):
            r["hw"] = self.h.hw_info()       # I2C 에서 찾은 부품(점검 도구가 보여 줌)
        return r

    def check_cmd(self, m, now):
        """명령 검사. 문제가 없으면 '' 를, 있으면 거부 사유를 돌려줍니다. (구동 제한의 핵심)"""
        c = self.c
        pt = m.get("pt")
        if not _num(pt):
            return "FORMAT"
        age = self.h.diff(now, int(pt))
        if age > c.CMD_TTL_MS or age < -50:
            return "EXPIRED"
        i = m.get("nz")
        if i not in self.nz:
            return "NOZZLE"
        n = c.NOZZLES[i]
        pan = m.get("pan")
        tilt = m.get("tilt")
        if not _num(pan) or not _num(tilt):
            return "FORMAT"
        if pan < n["pan_min"] or pan > n["pan_max"] or tilt < n["tilt_min"] or tilt > n["tilt_max"]:
            return "ANGLE"
        jet = m.get("jet", 0)
        spr = m.get("spr", 0)
        if jet or spr:
            if self.service:
                return "MODE"
            dur = m.get("dur", 0)
            if not _num(dur) or dur <= 0:
                return "FORMAT"
            if dur > c.SPRAY_MAX_MS:
                return "DURATION"
            if not self.dry:
                if not self.h.level_ok():
                    return "LOW_LEVEL"
                if not self.h.k1_on():
                    return "RAIL_OFF"
                if self.vol >= c.EVENT_VOLUME_L:
                    return "VOLUME"
            if jet:
                q = m.get("q")
                if not _num(q) or q < c.Q_MIN or q > c.Q_MAX:
                    return "FLOW"
        return ""

    def _apply_cmd(self, m, now):
        s = self.nz[m["nz"]]
        s["tp"] = float(m["pan"])
        s["tt"] = float(m["tilt"])
        s["active"] = True
        if self.dry:
            s["jet_until"] = None
            s["spr_until"] = None
            return
        dur = int(m.get("dur", 0))
        s["jet_until"] = now + dur if m.get("jet") else None
        s["spr_until"] = now + dur if m.get("spr") else None
        if m.get("jet"):
            s["q"] = float(m["q"])

    def _spray_off_all(self, now):
        for i in self.nz:
            self.nz[i]["jet_until"] = None
            self.nz[i]["spr_until"] = None

    def _any_spray(self, now):
        for i in self.nz:
            s = self.nz[i]
            if s["jet_until"] is not None or s["spr_until"] is not None:
                return True
        return False

    # ------------------------------------------------------------------ 주기 처리
    def tick(self):
        """주 반복문이 계속 부릅니다. 보낼 메시지(tel) 목록을 돌려줍니다."""
        h = self.h
        c = self.c
        now = h.now()
        dt = h.diff(now, self.t_tick) / 1000.0
        if dt <= 0:
            return []
        self.t_tick = now
        out = []

        # (1) 판단부 신호 감시
        gap = h.diff(now, self.t_frame)
        if self.sid and self._any_spray(now) and gap > c.CMD_TTL_MS:
            self._spray_off_all(now)
            self.warn = "TTL"
        if self.sid and gap > c.LINK_LOST_MS and not self.fault:
            self._spray_off_all(now)
            self.fault = "LINK_LOST"
            for i in self.nz:
                self.nz[i]["active"] = False
            if c.HARD_TRIP_ON_LINK_LOST:
                self.hard = "LINK_LOST"

        # (2) 분사 시간 만료
        for i in self.nz:
            s = self.nz[i]
            if s["jet_until"] is not None and h.diff(now, s["jet_until"]) >= 0:
                s["jet_until"] = None
            if s["spr_until"] is not None and h.diff(now, s["spr_until"]) >= 0:
                s["spr_until"] = None

        # (3) 센서로 본 안전 조건
        if not h.level_ok() and (self._any_spray(now) or self.raw_until):
            self._spray_off_all(now)
            self.raw_until = {}
            self.fault = "LOW_LEVEL"
        pr = h.pressures()
        if pr[0] > c.P_MAX_MPA or pr[1] > c.P_MAX_MPA:
            self._spray_off_all(now)
            self.hard = "OVERPRESSURE"
        if self.vol >= c.EVENT_VOLUME_L and self._any_spray(now):
            self._spray_off_all(now)
            self.warn = "VOLUME"
        if self.hard:
            self._spray_off_all(now)
            self.raw_until = {}

        # (4) 유량 계산 (0.2초 창)
        if h.diff(now, self.t_flow) >= 200:
            w = h.diff(now, self.t_flow) / 1000.0
            ca, cb = h.flow_counts()
            la = (ca - self.cnt[0]) / c.FLOW_K_A
            lb = (cb - self.cnt[1]) / c.FLOW_K_B
            self.cnt = [ca, cb]
            self.q = [la / w * 60.0, lb / w * 60.0]
            self.vol += la + lb
            self.t_flow = now

        # (5) 밸브·펌프 출력 정하기
        want = {}
        for name in self.out:
            want[name] = False
        q_total = 0.0
        for i in self.nz:
            s = self.nz[i]
            if s["jet_until"] is not None:
                want["vj" + str(i)] = True
                q_total += s["q"]
            if s["spr_until"] is not None:
                want["vs" + str(i)] = True
        raw_pa = False
        raw_pb = 0.0
        for name in list(self.raw_until):
            if h.diff(now, self.raw_until[name][0]) >= 0:
                self.raw_until.pop(name)
            elif name == "pa":
                raw_pa = True
            elif name == "pb":
                raw_pb = self.raw_until[name][1]
            else:
                want[name] = True
        pump_a = False
        pump_b = False
        for name in self.out:
            o = self.out[name]
            if want[name] and not o["want"]:
                o["t_on"] = now
            if not want[name] and o["want"]:
                o["t_off"] = now
            o["want"] = want[name]
            # 밸브는 '원함' 이거나, 끈 지 VALVE_LAG_MS 가 안 됐으면 열어 둠(펌프가 먼저 멈추게)
            opened = want[name] or h.diff(now, o["t_off"]) < c.VALVE_LAG_MS
            h.set_valve(name, opened)
            ready = want[name] and h.diff(now, o["t_on"]) >= c.VALVE_LEAD_MS
            if ready and name[1] == "s":
                pump_a = True
            if ready and name[1] == "j":
                pump_b = True
        if self._any_spray(now):
            self.t_last_spray = now
        self.pump_a = 1 if (pump_a or raw_pa) else 0
        h.set_pump_a(bool(self.pump_a))
        if pump_b:
            base = c.PUMP_B_DUTY_MIN + (1.0 - c.PUMP_B_DUTY_MIN) * min(1.0, q_total / (c.Q_MAX * len(self.nz)))
            self.duty_adj += c.PUMP_B_KI * (q_total - self.q[1]) * dt
            self.duty_adj = max(-0.4, min(0.4, self.duty_adj))
            self.duty_b = max(c.PUMP_B_DUTY_MIN, min(1.0, base + self.duty_adj))
        else:
            self.duty_b = max(0.0, min(1.0, raw_pb))
            if not raw_pb:
                self.duty_adj = 0.0
        h.set_pump_b(self.duty_b)

        # (6) 서보: 속도 제한을 두고 목표 각도로
        step = c.SERVO_SPEED_DPS * dt
        for i in self.nz:
            s = self.nz[i]
            n = c.NOZZLES[i]
            for cur, tgt, ch, zero, k, d in (("pan", "tp", "pan_ch", "pan_zero_us", "pan_us_per_deg", "pan_dir"),
                                             ("tilt", "tt", "tilt_ch", "tilt_zero_us", "tilt_us_per_deg", "tilt_dir")):
                e = s[tgt] - s[cur]
                if e > step:
                    e = step
                elif e < -step:
                    e = -step
                s[cur] += e
                if s["active"] and not self.hard:
                    us = n[zero] + n[d] * s[cur] * n[k]
                    us = max(c.SERVO_MIN_US, min(c.SERVO_MAX_US, us))
                    h.set_servo_us(n[ch], int(us))
                else:
                    h.servo_release(n[ch])

        # (7) 외부 watchdog 펄스 — 하드 고장이면 보내지 않아 K1 이 떨어지게 함
        if c.WDT_ENABLE and not self.hard and h.diff(now, self.t_wdt) >= c.WDT_PERIOD_MS:
            self.t_wdt = now
            h.wdt_pulse()

        # (8) 상태 보고
        if self.tel_on and h.diff(now, self.t_tel) >= c.TEL_PERIOD_MS:
            self.t_tel = now
            out.append(self.telemetry(now, pr))
            if self.warn:
                self.warn = ""
        return out

    def telemetry(self, now, pr):
        h = self.h
        ang = []
        vj = []
        vs = []
        for i in sorted(self.nz):
            s = self.nz[i]
            ang.append(round(s["pan"], 1))
            ang.append(round(s["tilt"], 1))
            vj.append(1 if self.out["vj" + str(i)]["want"] else 0)
            vs.append(1 if self.out["vs" + str(i)]["want"] else 0)
        v = h.voltages()
        return {"t": "tel", "ms": now, "sid": self.sid, "seq": self.seq, "flt": self.fault, "hard": self.hard,
                "warn": self.warn, "dry": 1 if self.dry else 0, "ang": ang, "vj": vj, "vs": vs,
                "pa": self.pump_a, "pb": int(self.duty_b * 100), "qa": round(self.q[0], 2), "qb": round(self.q[1], 2),
                "vol": round(self.vol, 3), "pra": round(pr[0], 3), "prb": round(pr[1], 3),
                "lvl": [1 if h.level_ok() else 0, 1 if h.level_high() else 0],
                "k1": 1 if h.k1_on() else 0, "ac": 1 if h.ac_on() else 0,
                "vbat": round(v[0], 2), "vrail": round(v[1], 2)}
