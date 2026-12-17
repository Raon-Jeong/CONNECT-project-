"""판단부의 두뇌: 규칙 기반 상태 기계 (요구사항 FR-CT-008, 담당: 정승건).

대기 → 후보 → 확정 → 조준 → 분사 ⇄ 재조준 → 소멸 확인 → 스프링클러 → 재확인 → 종료

이 클래스는 카메라·네트워크·직렬 포트를 직접 만지지 않습니다. step() 에 '이번 순간에 본 것'을 넣으면
'Pico 에 보낼 명령'이 나옵니다. 그래서 실물 없이도 그대로 시험할 수 있습니다.
"""
import math
from collections import deque

import cv2
import numpy as np

from common.protocol import make_cmd
from common.schemas import RESULT_KO, STATE_KO
from vision import thermal as th
from vision.aiming import NozzleModel, reaim_point
from vision.allocator import allocate
from vision.flame_verify import FlameVerifier, roi_signature
from vision.homography import floor_to_pixel, pixel_to_floor
from vision.landing import DiffLandingDetector, from_detections

VERDICT_KO = {"REAL": "실제 화염", "PHOTO": "사진 속 불(변화 없음)", "VIDEO": "영상 속 불(반복)",
              "NO_HEAT": "열화상 고온부 없음", "UNKNOWN": "판별 중"}


class DecisionUnit:
    def __init__(self, cfg: dict, H: dict, H_ir: dict, calib: dict | None = None,
                 on_event=None, on_alert=None, on_test=None):
        self.cfg = cfg
        self.p = dict(cfg["decision"])          # 판단 기준 값(설정 화면에서 바뀜)
        self.H = H                              # {"C1": 화면→바닥 변환, ...}
        self.H_ir = H_ir                        # {"C1": 열화상 칸→화면 변환, ...}
        site = cfg["site"]
        calib = calib or {}
        self.models = {n: NozzleModel(n, c, site["nozzle_height"], site["orifice_mm"], cfg["flow"], calib.get(n))
                       for n, c in cfg["nozzles"].items()}
        self.on_event = on_event or (lambda e: None)
        self.on_alert = on_alert or (lambda kind, msg, **kw: None)
        self.on_test = on_test or (lambda r: None)
        self.verifier = FlameVerifier(use_thermal=bool(self.p["use_thermal"]))
        self.landers = {c: DiffLandingDetector() for c in cfg["cameras"]}
        self.state = "STOPPED"
        self.t_state = 0.0
        self.now = 0.0
        self.obs = {"seen": False}
        self.per_cam: dict = {}
        self.window: deque = deque(maxlen=int(self.p["confirm_window"]))
        self.xy_hist: deque = deque(maxlen=12)
        self.verdict = "UNKNOWN"
        self.last_box: dict = {}
        self.rejected = None
        self.event = None
        self.test = None
        self.units: dict = {}                   # 쓰는 노즐: 이름 → 조준 상태
        self.target = None                      # 화점 바닥 좌표
        self.peak_c = 0.0
        self.t_last_fire = 0.0
        self.t_refresh = -1e9
        self.t_spray0 = 0.0
        self.spray_sec = 0.0
        self.cool_until = 0.0
        self.reason = ""
        self.cut_cause = ""
        self.smoke_alerted = False
        self._queue: list = []

    # ============================================================ 바깥에서 부르는 것
    def command(self, c: dict) -> None:
        """관제 Web 에서 온 명령 (FR-AD-002, FR-SF-001/004)."""
        a = c.get("action")
        if a == "start" and self.state == "STOPPED":
            self._go("IDLE")
            self._queue.append({"t": "clear"})
        elif a == "stop":
            self._abort("운전 정지")
            self._go("STOPPED")
        elif a == "reset":
            self._abort("초기화")
            self._queue.append({"t": "home"})
            self.rejected = None
            self._go("IDLE" if self.state not in ("ESTOP", "CUTOFF") else self.state)
        elif a == "estop":
            self._abort("Web 비상정지")
            self._queue.insert(0, {"t": "stop"})
            self.cut_cause = "Web 비상정지"
            self.on_alert("CUTOFF", "Web 비상정지 — 분사와 구동을 멈췄습니다.")
            self._go("ESTOP")
        elif a == "estop_release" and self.state == "ESTOP":
            self.on_alert("INFO", "관리자가 재가동을 확인했습니다.")
            self._go("STOPPED")
        elif a == "settings":
            for k, v in (c.get("values") or {}).items():
                if k in self.p:
                    self.p[k] = type(self.p[k])(v) if not isinstance(self.p[k], str) else str(v)
            self.window = deque(self.window, maxlen=int(self.p["confirm_window"]))
            self.verifier.use_thermal = bool(self.p["use_thermal"])
        elif a == "test" and self.state == "IDLE":
            self._start_test(c)
        elif a == "dry":
            self._queue.append({"t": "dry", "on": 1 if c.get("on") else 0})

    def step(self, now: float, frames: dict, thermals: dict, dets: dict, tel: dict, replies: list) -> list:
        """한 순간 처리. Pico 에 보낼 메시지 목록을 돌려줍니다."""
        self.now = now
        self.frames, self.thermals, self.dets, self.tel = frames, thermals, dets, tel or {}
        msgs, self._queue = self._queue, []
        self._observe()

        # 하드웨어 차단(비상정지 버튼·watchdog) 감지 — 판단부와 무관하게 구동 전원이 끊긴 상태
        cut = bool(self.tel) and (self.tel.get("k1") == 0 or bool(self.tel.get("hard")))
        if cut and self.state != "CUTOFF":
            self._abort("하드웨어 차단")
            self.cut_cause = "watchdog·고장: " + self.tel["hard"] if self.tel.get("hard") else "비상정지 버튼 또는 외부 watchdog (K1 개방)"
            self.on_alert("CUTOFF", "구동 전원이 끊겼습니다 — " + self.cut_cause)
            self._go("CUTOFF")
        elif not cut and self.state == "CUTOFF":
            self.on_alert("INFO", "구동 전원 복귀(RESET). 운전 시작을 눌러야 감시를 다시 합니다.")
            self._go("STOPPED")

        for r in replies:
            if r.get("t") == "nak" and self.state in ("AIM", "SPRAY", "REAIM", "EXT_CHECK", "SPRINKLER"):
                if r.get("why") in ("VOLUME", "LOW_LEVEL"):
                    self._finish("FAIL_VOLUME", "Pico 거부: " + r["why"], msgs)

        handler = getattr(self, "_s_" + self.state.lower(), None)
        if handler:
            handler(msgs)
        if self.state in ("AIM", "SPRAY", "REAIM", "EXT_CHECK") and self.event and \
                now - self.event["confirmed_at"] > float(self.p["event_timeout_sec"]):
            self._finish("FAIL_TIMEOUT", "시간 초과", msgs)
        return msgs

    def status(self) -> dict:
        o = self.obs
        units = {}
        for n, u in self.units.items():
            units[n] = {"pan": round(u["pan"], 1), "tilt": round(u["tilt"], 1), "q": round(u["q"], 2),
                        "aim": [round(u["aim"][0], 3), round(u["aim"][1], 3)], "reaim": u["reaim"],
                        "err": None if u["err"] is None else round(u["err"], 3)}
        return {"state": self.state, "state_ko": STATE_KO[self.state], "since": round(self.now - self.t_state, 1),
                "reason": self.reason, "verdict": self.verdict, "verdict_ko": VERDICT_KO[self.verdict],
                "hits": int(sum(self.window)), "window": int(self.p["confirm_window"]),
                "fire": {"seen": o["seen"], "hot": o.get("hot", False), "smoke": o.get("smoke", False),
                         "max_c": None if o.get("max_c") is None else round(o["max_c"], 1),
                         "xy": None if not self.target and not o.get("xy") else [round(v, 3) for v in (self.target or o["xy"])],
                         "cams": o.get("cams", [])},
                "units": units, "aim_mode": self.p["aim_mode"], "cut_cause": self.cut_cause,
                "event": None if not self.event else {k: self.event[k] for k in ("confirmed_at", "reaim_count", "nozzles")},
                "test": None if not self.test else {k: self.test[k] for k in ("mode", "x", "y")},
                "settings": self.p}

    def annotate(self, cam: str, frame: np.ndarray) -> np.ndarray:
        """관제 화면용: 검출 박스·화점·조준점·착수점을 그려 '왜 작동했는지' 보이게 합니다(FR-AD-001)."""
        img = frame.copy()
        pc = self.per_cam.get(cam, {})
        for d in self.dets.get(cam, []):
            col = (0, 0, 255) if d.cls == "fire" else ((180, 180, 180) if d.cls == "smoke" else (255, 200, 0))
            cv2.rectangle(img, (int(d.x1), int(d.y1)), (int(d.x2), int(d.y2)), col, 2)
            cv2.putText(img, f"{d.cls} {d.conf:.2f}", (int(d.x1), max(12, int(d.y1) - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.45, col, 1, cv2.LINE_AA)
        if pc.get("max_c") is not None and pc.get("box"):
            x1, y1, x2, y2 = pc["box"]
            tag = f"IR {pc['max_c']:.0f}C" + (" HOT" if pc.get("hot") else "")
            cv2.putText(img, tag, (int(x1), int(y2) + 14), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 220, 255) if pc.get("hot") else (200, 200, 200), 1, cv2.LINE_AA)
        if self.target and cam in self.H:
            u, v = floor_to_pixel(self.H[cam], *self.target)
            cv2.drawMarker(img, (int(u), int(v)), (0, 255, 0), cv2.MARKER_CROSS, 16, 2)
        for n, u_ in self.units.items():
            if u_.get("land") and cam in self.H:
                u, v = floor_to_pixel(self.H[cam], *u_["land"])
                cv2.circle(img, (int(u), int(v)), 6, (255, 200, 0), 2)
        cv2.putText(img, f"{cam}  {self.state}", (8, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 1, cv2.LINE_AA)
        return img

    # ============================================================ 관측 정리
    def _observe(self) -> None:
        """카메라별 검출·열화상을 모아 '불이 보이는가, 뜨거운가, 어디인가'로 정리합니다."""
        p = self.p
        cams, xys, hot, max_c, best = [], [], False, None, None
        smoke = False
        self.per_cam = {}
        for cam, ds in self.dets.items():
            smoke = smoke or any(d.cls == "smoke" and d.conf >= p["conf_fire"] for d in ds)
            fires = [d for d in ds if d.cls == "fire" and d.conf >= p["conf_fire"] and not self._is_rejected(cam, d)]
            d = max(fires, key=lambda d: d.conf * (1 + d.area / 5000.0)) if fires else None
            box = (d.x1, d.y1, d.x2, d.y2) if d else self.last_box.get(cam)
            info = {"det": d, "box": box, "hot": False, "max_c": None}
            t = self.thermals.get(cam)
            if t is not None and box is not None and cam in self.H_ir:
                r = th.check_overlap(box, t, self.H_ir[cam], p["thermal_abs_c"], p["thermal_delta_c"])
                info["hot"], info["max_c"] = r["hot"], (None if math.isnan(r["max_c"]) else r["max_c"])
                if info["max_c"] is not None:
                    max_c = info["max_c"] if max_c is None else max(max_c, info["max_c"])
                hot = hot or r["hot"]
            if d:
                self.last_box[cam] = box
                cams.append(cam)
                if cam in self.H:
                    xys.append(pixel_to_floor(self.H[cam], *d.bottom_center))
                if best is None or d.area > best[1].area:
                    best = (cam, d)
            self.per_cam[cam] = info
        xy = (float(np.mean([q[0] for q in xys])), float(np.mean([q[1] for q in xys]))) if xys else None
        self.obs = {"seen": bool(cams), "cams": cams, "xy": xy, "hot": hot, "max_c": max_c, "smoke": smoke, "best": best}

    def _is_rejected(self, cam, d) -> bool:
        r = self.rejected
        if not r or self.now > r["until"]:
            return False
        c = r["centers"].get(cam)
        return c is not None and math.hypot(d.center[0] - c[0], d.center[1] - c[1]) < 70

    def _go(self, s: str) -> None:
        self.state, self.t_state = s, self.now

    # ============================================================ 상태별 처리
    def _s_idle(self, msgs) -> None:
        o = self.obs
        self.reason = "감시 중"
        if o["smoke"] and not o["seen"] and not self.smoke_alerted:
            self.smoke_alerted = True
            self.on_alert("SMOKE", "연기만 검출되어 분사하지 않고 경보·대기합니다.")
        if o["seen"] and self.now >= self.cool_until:
            self.window.clear()
            self.xy_hist.clear()
            self.verifier.reset()
            self.verdict = "UNKNOWN"
            self.t_last_fire = self.now
            self._go("CANDIDATE")
            self._s_candidate(msgs)

    def _s_candidate(self, msgs) -> None:
        o, p = self.obs, self.p
        need_heat = bool(p["use_thermal"])
        self.window.append(bool(o["seen"] and (o["hot"] or not need_heat)))
        if o["seen"]:
            self.t_last_fire = self.now
            cam, d = o["best"]
            self.verdict = self.verifier.update(roi_signature(self.frames[cam], (d.x1, d.y1, d.x2, d.y2)), o["hot"])
            if o["xy"]:
                self.xy_hist.append(o["xy"])
        hits = int(sum(self.window))
        self.reason = (f"불꽃 후보: {p['confirm_window']}프레임 중 {hits} / 열화상 "
                       f"{'고온부 겹침' if o['hot'] else '고온부 없음'}"
                       f"{'' if o['max_c'] is None else ' ' + format(o['max_c'], '.0f') + '도'} / {VERDICT_KO[self.verdict]}")
        if hits >= int(p["confirm_hits"]) and self.verdict == "REAL" and self.xy_hist:
            self._confirm(msgs)
            return
        age = self.now - self.t_state
        if self.now - self.t_last_fire > float(p["candidate_timeout_sec"]):
            self._go("IDLE")
        elif age > 4.0 and self.verdict in ("PHOTO", "VIDEO", "NO_HEAT"):
            centers = {c: ((i["box"][0] + i["box"][2]) / 2, (i["box"][1] + i["box"][3]) / 2)
                       for c, i in self.per_cam.items() if i["det"]}
            self.rejected = {"until": self.now + 30.0, "centers": centers}
            self.on_alert("REJECTED", VERDICT_KO[self.verdict] + " — 분사하지 않음")
            self._go("IDLE")

    def _confirm(self, msgs) -> None:
        xs = sorted(q[0] for q in self.xy_hist)
        ys = sorted(q[1] for q in self.xy_hist)
        self.target = (xs[len(xs) // 2], ys[len(ys) // 2])
        aims = allocate(self.target, self.models)
        self.event = {"started_at": self.t_state, "confirmed_at": self.now, "fire_x": round(self.target[0], 3),
                      "fire_y": round(self.target[1], 3), "cams": ",".join(self.obs["cams"]),
                      "nozzles": ",".join(a["nozzle"] for a in aims), "reaim_count": 0, "aim_mode": self.p["aim_mode"],
                      "max_c": self.obs["max_c"], "spray_started_at": None}
        self.peak_c = self.obs["max_c"] or 0.0
        self.spray_sec = 0.0
        self.on_alert("CONFIRMED", f"바닥 ({self.target[0]:.2f}, {self.target[1]:.2f}) m, 열화상 {self.peak_c:.0f}도 "
                                    f"— 스프링클러를 켜고 조준합니다.")
        if not aims:
            self.units = {}
            self._finish("FAIL_REAIM", "도달 범위 밖(닿는 노즐 없음)", msgs)
            return
        self._setup_units(aims)
        msgs.append({"t": "reset_event"})
        self._send_units(msgs, jet=0, spr=1)       # 확정 즉시 스프링클러 ON (FR-CT-006)
        self._go("AIM")

    def _setup_units(self, aims) -> None:
        self.units = {a["nozzle"]: {"id": a["id"], "pan": a["pan"], "tilt": a["tilt"], "q": a["q"],
                                    "aim": self.target, "reaim": 0, "samples": [], "ready_at": 0.0,
                                    "err": None, "land": None, "done": False,
                                    "start_at": 0.0, "jet_on": False, "exp": None, "hidden": False} for a in aims}

    def _send_units(self, msgs, jet: int, spr: int) -> None:
        """노즐마다 명령을 보냅니다. 직분사는 '자기 차례가 된 노즐'만 엽니다(노즐을 1개씩 차례로 시작)."""
        for u in self.units.values():
            j = 1 if (jet and self.now >= u["start_at"]) else 0
            if j and not u["jet_on"]:
                u["ready_at"] = self.now + float(self.p["landing_settle_sec"])
                u["samples"] = []
            u["jet_on"] = bool(j)
            msgs.append(make_cmd(u["id"], u["pan"], u["tilt"], j, spr, u["q"], int(self.p["spray_cmd_ms"])))
        self.t_refresh = self.now

    def _s_aim(self, msgs) -> None:
        self.reason = "노즐 조준 중 (스프링클러 살수)"
        if self.now - self.t_state >= float(self.p["aim_settle_sec"]):
            for cam, f in self.frames.items():
                self.landers[cam].set_reference(f)     # 분사 직전 화면을 기준으로 저장
            # 노즐이 2개면 1개씩 차례로 분사를 시작합니다. 그래야 '어느 물줄기가 어느 노즐 것인지' 헷갈리지 않습니다.
            gap = float(self.p["landing_settle_sec"]) + float(self.p["identify_sec"])
            for i, u in enumerate(self.units.values()):
                u["start_at"] = self.now + i * gap
            self._send_units(msgs, jet=1, spr=0 if self.test else 1)
            self.t_spray0 = self.now
            self.t_last_fire = self.now
            if self.event and not self.event["spray_started_at"]:
                self.event["spray_started_at"] = self.now
            self._go("SPRAY")

    def _s_reaim(self, msgs) -> None:
        self._s_spray(msgs)

    def _s_ext_check(self, msgs) -> None:
        self._s_spray(msgs)

    def _s_spray(self, msgs) -> None:
        o, p = self.obs, self.p
        dt = max(0.0, self.now - getattr(self, "_t_prev", self.now))
        self._t_prev = self.now
        self.spray_sec += dt
        waiting = any(not u["jet_on"] and self.now >= u["start_at"] for u in self.units.values())
        if waiting or self.now - self.t_refresh >= float(p["spray_refresh_sec"]):
            self._send_units(msgs, jet=1, spr=0 if self.test else 1)   # 명령당 3초 한도 → 갱신으로 이어 감
        self._feedback(msgs, correct=(p["aim_mode"] == "feedback"))   # 고정 조준도 착수점은 '재기만' 함
        if self.test:
            self._test_progress(msgs)
            return
        # ---- 소멸 판정 (FR-AI-008): 불꽃 미검출 1.5초 + 열화상 온도 하강
        if o["seen"]:
            self.t_last_fire = self.now
            if o["max_c"] is not None:
                self.peak_c = max(self.peak_c, o["max_c"])
            if self.state == "EXT_CHECK":
                self._go("SPRAY")
            if self.state == "SPRAY":
                self.reason = "직분사 중" + self._err_text()
        else:
            if self.state != "EXT_CHECK":
                self._go("EXT_CHECK")
            cooled = self._cooled()
            self.reason = f"소멸 확인 중: 불꽃 미검출 {self.now - self.t_last_fire:.1f}초 / 온도 {'하강' if cooled else '아직 높음'}"
            if self.now - self.t_last_fire >= float(p["lost_sec"]) and cooled:
                for u in self.units.values():
                    msgs.append(make_cmd(u["id"], u["pan"], u["tilt"], 0, 1, u["q"], int(p["spray_cmd_ms"])))
                self.t_refresh = self.now
                self._go("SPRINKLER")
                return
        # ---- 재조준 한도를 다 쓰고도 못 맞히면 미진압 (유스케이스 예외 6a)
        if self.units and all(u["done"] and (u["err"] or 0) > float(p["target_radius_m"]) for u in self.units.values()) \
                and o["seen"] and self.now - self.t_spray0 > 2.0:
            self._finish("FAIL_REAIM", "재조준 한도 초과" if p["aim_mode"] == "feedback" else "고정 조준이 빗나감", msgs)

    def _cooled(self) -> bool:
        if not self.p["use_thermal"] or self.obs["max_c"] is None:
            return True
        return (not self.obs["hot"]) or self.obs["max_c"] <= self.peak_c - float(self.p["temp_drop_c"])

    def _err_text(self) -> str:
        e = [f"{n} 오차 {u['err'] * 100:.0f} cm(재조준 {u['reaim']}회)" for n, u in self.units.items() if u["err"] is not None]
        return " — " + ", ".join(e) if e else ""

    def _feedback(self, msgs, correct: bool = True) -> None:
        """착수점을 보고 벗어난 만큼 다시 조준 (FR-AI-007, FR-CT-005). correct=False 면 오차만 잽니다(고정 조준)."""
        p = self.p
        found = []
        for cam, f in self.frames.items():
            if cam not in self.H:
                continue
            pts = from_detections(self.dets.get(cam, []))
            if not pts:
                ex = [i["box"] for c, i in self.per_cam.items() if c == cam and i["det"] is not None]
                pts = self.landers[cam].detect(f, ex)
            found += [pixel_to_floor(self.H[cam], u, v) for u, v in pts]
        blobs = []                                           # 두 카메라가 본 같은 얼룩은 하나로 합침
        for q in found:
            for b in blobs:
                if math.hypot(q[0] - b[0], q[1] - b[1]) < 0.10:
                    break
            else:
                blobs.append(q)
        for n, u in sorted(self.units.items(), key=lambda kv: kv[1]["start_at"]):
            if not u["jet_on"] or u["hidden"] or self.now < u["ready_at"]:
                continue
            # 다른 노즐의 착수점으로 이미 알고 있는 얼룩은 빼고, 내가 예상한 자리(처음엔 조준점)에서 가장 가까운 것
            others = [v["exp"] for m, v in self.units.items() if m != n and v["exp"] is not None]
            cands = [b for b in blobs if all(math.hypot(b[0] - o[0], b[1] - o[1]) > 0.07 for o in others)]
            exp = u["exp"] or u["aim"]
            gate = 0.25 if u["exp"] else 0.60
            cands = [b for b in cands if math.hypot(b[0] - exp[0], b[1] - exp[1]) <= gate]
            if not cands:
                # 분사를 시작하고도 얼룩이 안 보이면: 불꽃 박스에 가려진 것(=화점 근처에 떨어짐)으로 보고 그대로 둠
                if u["exp"] is None and self.now > u["ready_at"] + float(p["identify_sec"]):
                    u["hidden"] = True
                continue
            u["samples"].append(min(cands, key=lambda b: math.hypot(b[0] - exp[0], b[1] - exp[1])))
            if len(u["samples"]) < int(p["landing_avg_frames"]):
                continue
            lx = float(np.median([s[0] for s in u["samples"]]))
            ly = float(np.median([s[1] for s in u["samples"]]))
            u["samples"] = []
            u["land"] = u["exp"] = (lx, ly)
            new_aim, err = reaim_point(u["aim"], self.target, (lx, ly), float(p["reaim_gain"]))
            u["err"] = err
            if err <= float(p["target_radius_m"]):
                continue                                   # 표적 반경 안 → 그대로 분사
            if not correct or u["reaim"] >= int(p["reaim_max"]):
                u["done"] = True
                continue
            a = self.models[n].aim(*new_aim)
            if not a["reachable"]:
                u["done"] = True
                continue
            u["exp"] = (lx + new_aim[0] - u["aim"][0], ly + new_aim[1] - u["aim"][1])   # 고친 뒤 떨어질 것으로 예상하는 자리
            u["aim"], u["pan"], u["tilt"], u["q"] = new_aim, a["pan"], a["tilt"], a["q"]
            u["reaim"] += 1
            u["ready_at"] = self.now + float(p["landing_settle_sec"])
            if self.event:
                self.event["reaim_count"] += 1
            msgs.append(make_cmd(u["id"], u["pan"], u["tilt"], 1, 0 if self.test else 1, u["q"], int(p["spray_cmd_ms"])))
            if self.state == "SPRAY":
                self._go("REAIM")
        if self.state == "REAIM" and self.now - self.t_state > 0.4:
            self._go("SPRAY")

    def _s_sprinkler(self, msgs) -> None:
        """직분사를 멈추고 스프링클러만 유지 (FR-CT-007)."""
        p = self.p
        self.reason = f"직분사 정지, 스프링클러만 살수 {self.now - self.t_state:.1f}/{p['sprinkler_after_sec']:.0f}초"
        if self.obs["seen"] and (self.obs["hot"] or not p["use_thermal"]):
            self._relight(msgs)
            return
        if self.now - self.t_state >= float(p["sprinkler_after_sec"]):
            msgs.append({"t": "stop"})
            self._go("RECHECK")
        elif self.now - self.t_refresh >= float(p["spray_refresh_sec"]):
            for u in self.units.values():
                msgs.append(make_cmd(u["id"], u["pan"], u["tilt"], 0, 1, u["q"], int(p["spray_cmd_ms"])))
            self.t_refresh = self.now

    def _s_recheck(self, msgs) -> None:
        p = self.p
        self.reason = f"재확인 중 {self.now - self.t_state:.1f}/{p['recheck_sec']:.0f}초"
        if self.obs["seen"] and (self.obs["hot"] or not p["use_thermal"]):
            self._relight(msgs)
        elif self.now - self.t_state >= float(p["recheck_sec"]):
            self._finish("SUCCESS", "소멸 확인", msgs)

    def _relight(self, msgs) -> None:
        """재확인에서 불꽃이 다시 보이면 조준·분사로 돌아갑니다(유스케이스 예외 8a)."""
        if self.obs["xy"]:
            self.target = self.obs["xy"]
        aims = allocate(self.target, self.models)
        if not aims:
            self._finish("FAIL_REAIM", "도달 범위 밖", msgs)
            return
        self._setup_units(aims)
        self._send_units(msgs, jet=0, spr=1)
        self.on_alert("INFO", "재확인에서 불꽃이 다시 보여 조준·분사로 돌아갑니다.")
        self._go("AIM")

    def _s_done(self, msgs) -> None:
        self._go("IDLE")

    # ============================================================ 끝내기
    def _finish(self, result: str, note: str, msgs) -> None:
        msgs.append({"t": "stop"})
        msgs.append({"t": "home"})
        e = self.event
        if e:
            e.update({"ended_at": self.now, "result": result, "note": note, "spray_sec": round(self.spray_sec, 1),
                      "volume_l": self.tel.get("vol", 0.0),
                      "error_m": max([u["err"] for u in self.units.values() if u["err"] is not None], default=None)})
            self.on_event(dict(e))
            if result == "SUCCESS":
                self.on_alert("SUPPRESSED", f"분사 {e['spray_sec']}초, {e['volume_l']:.2f} L, 재조준 {e['reaim_count']}회")
            else:
                self.on_alert("FAILED", f"{RESULT_KO[result]} — {note}. 사람이 확인해야 합니다.")
                self.cool_until = self.now + float(self.p["fail_cooldown_sec"])
        self.event, self.units, self.target = None, {}, None
        self.last_box = {}
        self.smoke_alerted = False
        self.verdict = "UNKNOWN"
        self.window.clear()
        self._go("DONE")

    def _abort(self, why: str) -> None:
        if self.event:
            e = self.event
            e.update({"ended_at": self.now, "result": "ABORT", "note": why, "spray_sec": round(self.spray_sec, 1),
                      "volume_l": self.tel.get("vol", 0.0), "error_m": None})
            self.on_event(dict(e))
        self.event, self.test, self.units, self.target = None, None, {}, None
        self.last_box = {}

    # ============================================================ 조준 방식 비교 시험 (FR-CT-011)
    def _start_test(self, c: dict) -> None:
        """화점 대신 '지정한 바닥 좌표'를 표적으로 조준·분사하고 도달 여부·오차·시간을 잽니다."""
        self.target = (float(c["x"]), float(c["y"]))
        only = c.get("nozzle")
        models = {n: m for n, m in self.models.items() if not only or n == only}
        aims = allocate(self.target, models, max_units=1)
        if not aims:
            self.on_test({"aim_mode": c.get("mode", "feedback"), "target_x": self.target[0], "target_y": self.target[1],
                          "reached": 0, "error_m": None, "elapsed_s": 0.0, "reaim_count": 0, "note": "도달 범위 밖"})
            self.target = None
            return
        self.test = {"mode": c.get("mode", "feedback"), "x": self.target[0], "y": self.target[1], "t0": self.now,
                     "hold": None, "sec": float(c.get("sec", 6.0)), "prev_mode": self.p["aim_mode"], "note": c.get("note", "")}
        self.p["aim_mode"] = self.test["mode"]
        self._setup_units(aims)
        self._queue.append({"t": "reset_event"})
        self._send_units(self._queue, jet=0, spr=0)
        self._go("AIM")

    def _test_progress(self, msgs) -> None:
        t, p = self.test, self.p
        u = next(iter(self.units.values()))
        self.reason = f"조준 방식 시험({t['mode']})" + self._err_text()
        on_target = u["err"] is not None and u["err"] <= float(p["target_radius_m"])
        if on_target and t["hold"] is None:
            t["hold"] = self.now
        ended = (t["hold"] is not None and self.now - t["hold"] >= 0.5) or (self.now - self.t_spray0 >= t["sec"]) or u["done"]
        if ended:
            self.p["aim_mode"] = t["prev_mode"]
            self.on_test({"aim_mode": t["mode"], "target_x": t["x"], "target_y": t["y"], "nozzle": next(iter(self.units)),
                          "dist": round(math.hypot(t["x"] - self.models[next(iter(self.units))].x,
                                                   t["y"] - self.models[next(iter(self.units))].y), 3),
                          "reached": int(on_target), "error_m": None if u["err"] is None else round(u["err"], 3),
                          "elapsed_s": round((t["hold"] or self.now) - t["t0"], 2), "reaim_count": u["reaim"], "note": t["note"]})
            msgs.append({"t": "stop"})
            msgs.append({"t": "home"})
            self.test, self.units, self.target = None, {}, None
            self._go("IDLE")
