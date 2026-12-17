"""판단부 한 바퀴: 영상 받기 → 추론 → 판단 → Pico 명령 → 서버 보고.

부품(입력·추론·Pico 통신·서버 통신)을 밖에서 끼워 넣는 구조라, 가상 부품과 실물 부품을 같은 코드로 돌립니다.
"""
import time

import cv2

from sim.render import thermal_to_bgr


class Runner:
    def __init__(self, cfg, du, link, read_inputs, infer, uplink, clock=time.monotonic, pre_step=None,
                 sync_every: int = 2, frame_every: int = 2):
        self.cfg, self.du, self.link, self.read_inputs = cfg, du, link, read_inputs
        self.infer, self.uplink, self.clock, self.pre_step = infer, uplink, clock, pre_step
        self.sync_every, self.frame_every = sync_every, frame_every
        self.n = 0
        self.fps = 0.0
        self._t_prev = None
        self._ac = None
        self._low = False
        self.extra = {}
        du.on_event = self._on_event
        du.on_alert = lambda kind, msg, **kw: self.uplink.push("alert", {"kind": kind, "message": msg})
        du.on_test = lambda r: self.uplink.push("test", r)
        if hasattr(infer, "on_switch"):
            infer.on_switch = self._on_switch

    # 판단부 시계(초) → 실제 날짜·시각(epoch)
    def _wall(self, t):
        return None if t is None else time.time() - (self.clock() - t)

    def _on_event(self, e: dict) -> None:
        e = dict(e)
        for k in ("started_at", "confirmed_at", "spray_started_at", "ended_at"):
            e[k] = self._wall(e.get(k))
        if e.get("spray_started_at") and e.get("confirmed_at"):
            e["spray_delay_s"] = round(e["spray_started_at"] - e["confirmed_at"], 2)
        e["infer_mode"] = self.infer.info()["mode"]
        self.uplink.push("event", e)

    def _on_switch(self, mode: str, why: str) -> None:
        txt = "추론 위치 전환 → " + ("장치 안 Jetson(엣지)" if mode == "EDGE" else "클라우드") + f" ({why})"
        self.uplink.push("alert", {"kind": "INFER_SWITCH", "message": txt})
        self.uplink.push("log", {"kind": "INFER", "detail": txt})

    def _watch(self, tel: dict) -> None:
        """전원·수위 변화 감시 (FR-SN-001/002)."""
        if not tel:
            return
        ac = tel.get("ac")
        if self._ac is not None and ac != self._ac:
            txt = "상용 전원 복귀" if ac else "정전 — 배터리 전원으로 운전 중"
            self.uplink.push("alert", {"kind": "POWER", "message": txt})
            self.uplink.push("log", {"kind": "POWER", "detail": txt})
        self._ac = ac
        low = tel.get("lvl", [1, 0])[0] == 0
        if low and not self._low:
            self.uplink.push("alert", {"kind": "INFO", "message": "저수위 — 물을 채워야 분사할 수 있습니다."})
        self._low = low

    def step(self) -> None:
        if self.pre_step:
            self.pre_step()
        now = self.clock()
        if self._t_prev is not None and now > self._t_prev:
            self.fps = 0.9 * self.fps + 0.1 * (1.0 / (now - self._t_prev)) if self.fps else 1.0 / (now - self._t_prev)
        self._t_prev = now
        frames, thermals = self.read_inputs()
        dets = self.infer.detect_all(frames) if frames else {}
        self.link.tick()
        tel = self.link.tel
        for c in self.uplink.pull_commands():
            self.du.command(c)
        msgs = self.du.step(now, frames, thermals, dets, tel, self.link.poll_replies())
        for m in (msgs or [{"t": "ping"}]):
            self.link.submit(m)
        self._watch(tel)
        self.n += 1
        if self.n % self.sync_every == 0:
            st = self.du.status()
            st.update({"ts": time.time(), "tel": tel, "infer": self.infer.info(), "fps": round(self.fps, 1),
                       "cams": {c: {"video": c in frames, "thermal": thermals.get(c) is not None} for c in self.cfg["cameras"]},
                       "pico": {"sim": getattr(self.link, "is_sim", False), "sid": getattr(self.link, "sid", 0)},
                       "server_online": self.uplink.online})
            st.update(self.extra)
            self.uplink.sync(st)
        if self.n % self.frame_every == 0:
            for cam, f in frames.items():
                ok, jpg = cv2.imencode(".jpg", self.du.annotate(cam, f), [cv2.IMWRITE_JPEG_QUALITY, 75])
                if ok:
                    self.uplink.frame("frame", cam, jpg.tobytes())
                t = thermals.get(cam)
                if t is not None:
                    ok, jpg = cv2.imencode(".jpg", thermal_to_bgr(t))
                    if ok:
                        self.uplink.frame("thermal", cam, jpg.tobytes())
